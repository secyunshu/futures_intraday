"""Final artifact fixes + consolidated report metrics.

- rebuild benchmarks.csv with the correct instrument->arm mapping
- de-duplicate opportunity.csv (one row per arm/session; runtime leg outcome only)
- compute report_metrics.json (vision gaps, resizing share, funnel counts)
- rewrite checksums
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

import common
import feeds
import matrix
from common import CACHE_ROOT, CASH, FROZEN, spec

INSTR_ARM = {"MGC": "A1", "MCL": "A2", "M6E": "A3", "MES": "A4"}


def benchmarks(ctx: matrix.Ctx) -> list[dict]:
    rows = []
    for name in ("MNQ", "MGC", "MCL", "M6E", "MES"):
        if name == "MNQ":
            df = ctx.mnq_ext
        else:
            df = ctx.leg[INSTR_ARM[name]]
        tick = spec(name)["tick"]
        px = (df["close"] * tick)[df.index.strftime("%H:%M") == "16:00"]
        px = px.resample("1D").last().dropna()
        if len(px) < 3:
            continue
        entry = float(px.iloc[0])
        path = (px - entry) * spec(name)["point_value"] + CASH
        rows.append({
            "instrument": name, "start": str(px.index[0].date()), "end": str(px.index[-1].date()),
            "entry": entry, "exit": float(px.iloc[-1]),
            "pnl_1lot": float((px.iloc[-1] - entry) * spec(name)["point_value"]),
            "return_pct_1lot_on_50k": float(100.0 * (px.iloc[-1] - entry) * spec(name)["point_value"] / CASH),
            "max_dd_pct_1lot_on_50k": float(100.0 * (path / path.cummax() - 1.0).min()),
        })
    return rows


def rebuild_opportunity(d: Path, ctx: matrix.Ctx) -> pd.DataFrame:
    sig = pd.read_csv(d / "signals.csv")
    frames = []
    for arm in ("A1", "A2", "A3", "A4", "B1"):
        opp = ctx.opp[arm].copy()
        opp["session"] = opp["session"].astype(str)
        rt = sig[(sig["arm"] == arm) & (sig["case"] == f"{arm}_shared")].copy()
        if len(rt):
            rt = rt.sort_values("signal_dt").drop_duplicates("session", keep="first")
            rt["session"] = rt["session"].astype(str)
            rt = rt.rename(columns={"outcome": "runtime_outcome", "eligibility": "runtime_eligibility",
                                    "signal_dt": "runtime_signal_dt", "qty": "runtime_qty"})
            opp = opp.merge(rt[["session", "runtime_outcome", "runtime_eligibility",
                                "runtime_signal_dt", "runtime_qty"]], on="session", how="left")
        opp["arm"] = arm
        frames.append(opp)
    c1 = sig[(sig["arm"] == "C1") & (sig["case"] == "C1_shared")].copy()
    if len(c1):
        c1 = c1.rename(columns={"outcome": "runtime_outcome", "eligibility": "runtime_eligibility"})
        c1["arm"] = "C1"
        frames.append(c1[["arm", "session", "runtime_outcome", "runtime_eligibility",
                          "signal_dt", "price_orig", "stop_orig", "qty"]])
    out = pd.concat(frames, ignore_index=True)
    out.to_csv(d / "opportunity.csv", index=False)
    return out


def report_metrics(d: Path, ctx: matrix.Ctx, opp: pd.DataFrame) -> dict:
    from metrics import stats
    v = json.loads((d / "verdicts.json").read_text())
    recon = json.loads((d / "reconciliation.json").read_text())
    out: dict = {"arms": {}, "coverage": {}, "warnings": []}
    for r in v:
        arm = r["arm"]
        br = recon[arm]
        delta = br["delta_equity"]
        resize = br["b0_realized_change"]
        out["arms"][arm] = {
            "role": r["role"], "verdict": r["verdict"], "window": r["window"],
            "new_leg_trades_shared": r["shared_leg_trades"], "new_leg_net_shared": r["shared_leg_net"],
            "new_leg_trades_diag": r["diagnostic_leg_trades"], "new_leg_net_diag": r["diagnostic_leg_net"],
            "trades_per_year": r["trades_per_year"],
            "b0_cagr_pct": r["b0_cagr_pct"], "shared_cagr_pct": r["shared_cagr_pct"],
            "cagr_delta_pp": r["shared_cagr_pct"] - r["b0_cagr_pct"],
            "b0_sharpe": r["b0_sharpe"], "shared_sharpe": r["shared_sharpe"],
            "b0_dd_pct": r["b0_dd_pct"], "shared_dd_pct": r["shared_dd_pct"],
            "delta_equity": delta, "new_leg_net": br["new_leg_net"], "b0_resize_effect": resize,
            "resize_share_of_delta": (resize / delta) if delta else float("nan"),
            "bridge_residual": br["residual"],
            "daily_recon_max_error": br["daily_reconstruction"]["max_daily_error"],
            "vision_gap": {
                "trades_per_year_vs_150_250": r["trades_per_year"],
                "cagr_vs_45pp": r["shared_cagr_pct"] - 45.0,
                "dd_abs_vs_22pp": abs(r["shared_dd_pct"]) - 22.0,
                "sharpe_vs_1_90": r["shared_sharpe"] - 1.90,
            },
        }
    # opportunity funnel
    out["funnel"] = {}
    for arm, g in opp.groupby("arm"):
        cols = [c for c in ("outcome", "runtime_outcome") if c in g.columns]
        rec = {}
        for c in cols:
            rec[c] = {str(k): int(x) for k, x in g[c].fillna("NA").value_counts().items()}
        out["funnel"][arm] = rec
    ann = json.loads((d / "data_anomalies.json").read_text())
    out["coverage"] = {r["instrument"]: {k: r[k] for k in (
        "sessions_in_window", "sessions_complete_26", "sessions_missing_entirely", "sessions_incomplete",
        "eligible_sessions", "roll_excluded_sessions", "invalid_ohlc_rows", "zero_volume_flat_dropped")}
        for r in ann["instruments"]}
    out["coverage"]["MNQ"] = {"source": "frozen L inputs", "note": "verified by exact P0 reproduction"}
    try:
        boot = pd.read_csv(d / "bootstrap.csv")
        out["bootstrap"] = boot.to_dict("records")
    except Exception:  # noqa: BLE001
        pass
    common.json_write(d / "report_metrics.json", out)
    return out


def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    ctx = matrix.Ctx(d / "finalize_ctx")
    b = benchmarks(ctx)
    pd.DataFrame(b).to_csv(d / "benchmarks.csv", index=False)
    opp = rebuild_opportunity(d, ctx)
    gm = report_metrics(d, ctx, opp)
    # checksums last
    lines = []
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json") and "logs" not in p.parts and "failures" not in p.parts:
            lines.append(f"{common.sha256_file(p)}  {p.relative_to(d)}")
    (d / "checksums.sha256").write_text("\n".join(lines) + "\n")
    print(json.dumps({"benchmarks": b, "funnel": gm["funnel"]}, indent=2, ensure_ascii=False)[:3000])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261212")
