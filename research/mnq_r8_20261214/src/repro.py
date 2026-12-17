"""P0: verify the frozen v1.2 baseline reproduction (read-only) and single-leg engine parity.

Writes nothing outside the run cache.  Fails loudly (non-zero exit) if the frozen
ledger does not reproduce exactly.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pandas as pd

import attrib
import common
import feeds
import lab_engine
import metrics
import mnq_baseline as B
from common import CASH, L_CACHE, REPO, sha256_file
from lab_engine import RunCfg, run_case


def run(run_dir: Path) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    t_start = time.time()
    report: dict = {"checks": {}, "errors": []}

    # ---- 0) input hashes -----------------------------------------------------
    hashes = common.verify_input_hashes()
    report["checks"]["input_hashes_verified"] = len(hashes)
    report["source_head"] = common.source_head()
    report["git_status"] = common.git_status_porcelain().splitlines()

    # ---- 1) import side-effect guard ----------------------------------------
    watch = [L_CACHE, REPO / "research/v11_replay", REPO / "research/mirror_short_20261211",
             REPO / "research/trend_direction_20261211"]
    before = B.directory_snapshot(watch)
    B.write_snapshot(before, run_dir / "l_snapshot_before.sha256")

    # ---- 2) frozen baseline through L's own run_one --------------------------
    t0 = time.time()
    row, trades, daily = B.run_l_baseline()
    report["baseline_run_seconds"] = round(time.time() - t0, 2)
    cmp = B.compare_baseline(trades, daily, row)
    report["baseline_reproduction"] = cmp
    report["baseline_row"] = row
    trades.to_csv(run_dir / "repro_trades.csv", index=False)
    daily.rename("equity").to_csv(run_dir / "repro_daily.csv", index_label="dt")
    if not cmp.get("ok"):
        report["errors"].append("frozen baseline reproduction failed")

    after = B.directory_snapshot(watch)
    side_effects = sorted(set(after.items()) ^ set(before.items()))
    report["checks"]["l_directory_unchanged"] = len(side_effects) == 0
    if side_effects:
        report["errors"].append(f"read-only import wrote files: {side_effects[:5]}")
    B.write_snapshot(after, run_dir / "l_snapshot_after.sha256")

    # ---- 3) engine parity: tick-unit native engine, B0 only ------------------
    reg = B.regime_series()
    raw = B.raw_bars()
    mnq = feeds.build_mnq_feed(reg, None, raw.close)
    down = frozenset(pd.Timestamp(d).date() for d, v in reg.items() if v < 0)
    up = frozenset(pd.Timestamp(d).date() for d, v in reg.items() if v > 0)
    cfg = RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A", leg_exit_label="16:00",
                 down_days=down, up_days=up, allow_b0=True)
    t0 = time.time()
    eng = run_case(mnq, None, cfg, arm="B0", with_leg=False, name="engine_b0")
    report["engine_run_seconds"] = round(time.time() - t0, 2)
    compare = _compare_ledgers(eng["trades"], eng["daily"], trades, daily)
    report["engine_parity"] = compare
    eng["trades"].to_csv(run_dir / "engine_b0_trades.csv", index=False)
    eng["daily"].rename("equity").to_csv(run_dir / "engine_b0_daily.csv", index_label="dt")
    if not compare["ok"]:
        report["errors"].append("tick-unit engine parity failed")

    # ---- 4) gate series fingerprint -----------------------------------------
    report["regime_fingerprint"] = B.regime_fingerprint()
    reg.to_csv(run_dir / "regime.csv", index_label="session")

    report["ok"] = not report["errors"]
    report["seconds"] = round(time.time() - t_start, 1)
    (run_dir / "repro.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    return report


def _compare_ledgers(mine_t: pd.DataFrame, mine_d: pd.Series, ref_t: pd.DataFrame,
                     ref_d: pd.Series) -> dict:
    out: dict = {"ok": False, "errors": []}

    def err(msg: str) -> None:
        out["errors"].append(msg)

    out["trade_count_mine"] = int(len(mine_t))
    out["trade_count_ref"] = int(len(ref_t))
    if len(mine_t) != len(ref_t):
        err(f"trade count {len(mine_t)} != {len(ref_t)}")
    else:
        out["size_mismatch"] = int((mine_t["size"].to_numpy().astype(int)
                                    != ref_t["size"].to_numpy().astype(int)).sum())
        if out["size_mismatch"]:
            err(f"size mismatch {out['size_mismatch']}")
        max_price = float(max((mine_t["entry"] - ref_t["entry"]).abs().max(),
                              (mine_t["exit"] - ref_t["exit"]).abs().max(),
                              (mine_t["stop"] - ref_t["stop"]).abs().max()))
        out["max_price_diff"] = max_price
        if max_price > 1e-6:
            err(f"price diff {max_price}")
        max_net = float((mine_t["net"] - ref_t["net"]).abs().max())
        out["max_net_diff"] = max_net
        if max_net > 0.01:
            err(f"net diff {max_net}")
        for col in ("signal_dt", "entry_dt", "exit_dt"):
            a = pd.to_datetime(mine_t[col]).to_numpy()
            b = pd.to_datetime(ref_t[col]).to_numpy()
            n = int((a != b).sum())
            out[f"{col}_mismatch"] = n
            if n:
                err(f"{col} mismatch {n}")
        for col in ("side", "sleeve", "reason"):
            n = int((mine_t[col].astype(str).to_numpy() != ref_t[col].astype(str).to_numpy()).sum())
            out[f"{col}_mismatch"] = n
            if n:
                err(f"{col} mismatch {n}")
    common_idx = mine_d.index.intersection(ref_d.index)
    out["daily_days_common"] = int(len(common_idx))
    out["daily_days_mine"] = int(len(mine_d))
    out["daily_days_ref"] = int(len(ref_d))
    if len(common_idx) != len(ref_d):
        err(f"daily index mismatch {len(common_idx)} != {len(ref_d)}")
    max_daily = float((mine_d.reindex(ref_d.index) - ref_d).abs().max())
    out["max_daily_diff"] = max_daily
    if max_daily > 0.01:
        err(f"daily diff {max_daily}")
    out["ending_mine"] = float(mine_d.iloc[-1])
    out["ending_ref"] = float(ref_d.iloc[-1])
    out["ok"] = not out["errors"]
    return out


if __name__ == "__main__":
    run_id = sys.argv[1] if len(sys.argv) > 1 else common.run_id_now("repro")
    out = common.CACHE_ROOT / run_id
    rep = run(out)
    print(json.dumps({k: rep[k] for k in ("ok", "errors", "baseline_reproduction", "engine_parity")},
                     indent=2, ensure_ascii=False, default=str)[:6000])
    print("run dir:", out)
    sys.exit(0 if rep["ok"] else 1)
