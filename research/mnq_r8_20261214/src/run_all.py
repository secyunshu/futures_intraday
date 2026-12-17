"""R2 reproducible CLI: items 1-5, manifest, checksums.

    python src/run_all.py round1_20261213 [--skip-p0] [--only item3]
"""
from __future__ import annotations

import argparse
import json
import platform
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

import common
import decompose
import item3_late
import item4_supplement
import item5_mes
import feeds
import lab_engine
import mnq_baseline as B
import r2_metrics
import repro


def _env() -> dict:
    env = {"python": sys.version, "executable": sys.executable,
           "platform": platform.platform(), "source_head": common.source_head(),
           "git_status": common.git_status_porcelain().splitlines()}
    for mod in ("backtrader", "pandas", "numpy", "exchange_calendars"):
        try:
            env[mod] = __import__(mod).__version__
        except Exception:  # noqa: BLE001
            env[mod] = "NA"
    return env


def _hash_dir(run_dir: Path) -> dict:
    out = {}
    for p in sorted(run_dir.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256",):
            out[str(p.relative_to(run_dir))] = common.sha256_file(p)
    return out


def main(run_id: str = "round1_20261213", skip_p0: bool = False, only: str | None = None) -> None:
    run_dir = common.CACHE_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict = {"run_id": run_id, "started": datetime.now().astimezone().isoformat(timespec="seconds"), "env": _env(),
                      "items": {}, "inputs": common.INPUTS}
    t0 = time.time()

    # ---- item 1: P0 baseline reproduction -----------------------------------
    if only in (None, "item1"):
        p0 = run_dir / "p0"
        if skip_p0 and (p0 / "repro.json").exists():
            rep = json.loads((p0 / "repro.json").read_text())
        else:
            rep = repro.run(p0)
        manifest["items"]["item1_p0"] = {"ok": bool(rep["ok"]),
                                         "measured": rep["baseline_reproduction"].get("measured"),
                                         "max_daily_diff": rep["baseline_reproduction"].get("max_daily_diff"),
                                         "max_trade_net_diff": rep["baseline_reproduction"].get("max_trade_net_diff"),
                                         "engine_parity": rep["engine_parity"]["ok"]}
        if not rep["ok"]:
            raise SystemExit("item1 P0 reproduction failed")
        # export native B0 order ledger for item 1 (same frozen rules)
        reg0 = B.regime_series()
        feed0 = feeds.build_mnq_feed(reg0, None, B.raw_bars().close)
        cfg0 = lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                                 leg_exit_label="16:00", allow_b0=True)
        b0r = lab_engine.run_case(feed0, None, cfg0, arm="B0", with_leg=False, name="p0_orders")
        b0r["orders"].to_csv(p0 / "engine_b0_orders.csv", index=False)

    p0 = run_dir / "p0"
    trades = pd.read_csv(p0 / "repro_trades.csv")
    if only in (None, "item1") and (p0 / "traces").exists() is False:
        pass
    daily = pd.read_csv(p0 / "repro_daily.csv", index_col=0, parse_dates=True)["equity"]
    regime = B.regime_series()
    raw = B.raw_bars()
    df = feeds.build_mnq_feed(regime, None, raw.close)  # native engine feed (has rawclose)

    # ---- item 2: financial decomposition ------------------------------------
    if only in (None, "item2"):
        nyse = pd.DatetimeIndex(common.xnys().sessions_in_range("2020-04-24", "2026-12-10")).normalize()
        dec = decompose.decompose(trades, bars=B.adjusted(), sessions=nyse)
        dec["trades"].to_csv(run_dir / "decomposition_trades.csv", index=False)
        s = dec["summary"]
        s["annual"].to_csv(run_dir / "decomposition_annual.csv", index=False)
        s["sleeve"].to_csv(run_dir / "decomposition_sleeve.csv", index=False)
        common.json_write(run_dir / "decomposition_summary.json", s)
        manifest["items"]["item2_decomposition"] = s["summary"]
        if abs(s["summary"]["total_residual"]) > 0.01:
            raise SystemExit("item2 decomposition residual > 0.01")

    # ---- item 3: late-session selection test --------------------------------
    late_cls = None
    if only in (None, "item3"):
        late = item3_late.run(df, regime, run_dir)
        late_cls = item3_late.build_groups(df, regime)
        manifest["items"]["item3_late"] = {
            "bootstrap": late["bootstrap"], "doubled": late["doubled_cost"]["bootstrap"],
            "classification": late["classification"],
            "stats": {k: late["groups"][k]["stats"] for k in late["groups"]},
            "ablation": late["ablation"]}
    elif only is None:
        late_cls = item3_late.build_groups(df, regime)

    # ---- item 4: supplements ------------------------------------------------
    if only in (None, "item4"):
        if late_cls is None:
            late_cls = item3_late.build_groups(df, regime)
        sup = item4_supplement.run(df, regime, run_dir, trades, daily, late_cls)
        manifest["items"]["item4_supplement"] = sup

    # ---- item 5: MES attribution --------------------------------------------
    if only in (None, "item5"):
        import matrix
        ctx = matrix.Ctx(run_dir / "mes_ctx")
        mes = item5_mes.run(ctx, run_dir)
        manifest["items"]["item5_mes"] = {
            "reproduction": mes["reproduction"], "accounts": mes["accounts"],
            "drawdown_buffer": mes["drawdown_buffer"], "main_drawdowns": mes["main_drawdowns"],
            "ex_best_section": mes["ex_best_section"], "resize": mes["resize"],
            "sections": mes["down_sections"], "independent_data": mes["independent_data"]}
        if not (mes["reproduction"]["target_legs_127"]
                and mes["reproduction"]["target_net_9222_50"]
                and mes["reproduction"]["target_b0_512"]):
            raise SystemExit("item5 A4 reproduction failed")

    manifest["finished"] = datetime.now().astimezone().isoformat(timespec="seconds")
    manifest["seconds"] = round(time.time() - t0, 1)
    summary = {"run_id": run_id, "items": manifest["items"], "seconds": manifest["seconds"]}
    common.json_write(run_dir / "summary.json", summary)
    manifest["hashes"] = _hash_dir(run_dir)
    common.json_write(run_dir / "manifest.json", manifest)
    # checksums after manifest (manifest hashes exclude checksums itself)
    lines = [f"{common.sha256_file(p)}  {p.relative_to(run_dir)}"
             for p in sorted(run_dir.rglob("*"))
             if p.is_file() and p.name != "checksums.sha256" and "logs" not in p.parts]
    (run_dir / "checksums.sha256").write_text("\n".join(lines) + "\n")
    print(json.dumps({"run_id": run_id, "seconds": manifest["seconds"],
                      "item1": manifest["items"].get("item1_p0", {}).get("ok"),
                      "item2_residual": manifest["items"].get("item2_decomposition", {}).get("total_residual"),
                      "item3_bootstrap": manifest["items"].get("item3_late", {}).get("bootstrap"),
                      "item4_short": manifest["items"].get("item4_supplement", {}).get("short_orb60", {}).get("metrics"),
                      "item5_repro": manifest["items"].get("item5_mes", {}).get("reproduction"),
                      "item5_blocked": manifest["items"].get("item5_mes", {}).get("independent_data", {}).get("data_blocked")},
                     indent=2, ensure_ascii=False, default=str)[:4000])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id", nargs="?", default="round1_20261213")
    ap.add_argument("--skip-p0", action="store_true")
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    main(a.run_id, a.skip_p0, a.only)
