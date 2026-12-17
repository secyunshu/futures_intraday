"""Print a structured digest of a finished matrix run for REPORT/HANDOFF authoring."""
from __future__ import annotations

import json
import sys

import pandas as pd

from common import CACHE_ROOT


def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    summary = pd.read_csv(d / "summary.csv")
    verdicts = pd.read_csv(d / "verdicts.csv")
    annual = pd.read_csv(d / "annual.csv")
    stress = pd.read_csv(d / "stress.csv")
    boot = pd.read_csv(d / "bootstrap.csv")
    diff = pd.read_csv(d / "mnq_diff.csv")
    recon = json.loads((d / "reconciliation.json").read_text())
    ann = json.loads((d / "data_anomalies.json").read_text())
    cov = pd.read_csv(d / "coverage.csv")
    bench = pd.read_csv(d / "benchmarks.csv")
    opp = pd.read_csv(d / "opportunity.csv")
    trades = pd.read_csv(d / "trades.csv")

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 60)
    print("=== VERDICTS ===")
    cols = ["arm", "role", "exec_status", "verdict", "window", "shared_leg_trades", "shared_leg_net",
            "diagnostic_leg_trades", "diagnostic_leg_net", "b0_cagr_pct", "shared_cagr_pct",
            "b0_sharpe", "shared_sharpe", "b0_dd_pct", "shared_dd_pct", "trades_per_year"]
    print(verdicts[cols].to_string(index=False))
    print("\n--- reasons/checks ---")
    for _, v in verdicts.iterrows():
        print(f"{v['arm']}: verdict={v['verdict']} reasons={v.get('reasons')}")
        if isinstance(v.get("checks"), str):
            pass
    print("\n=== SUMMARY (base accounts) ===")
    base = summary[~summary["account"].astype(str).str.startswith("shared_")]
    show = ["arm", "account", "ending_equity", "cagr_pct", "max_dd_pct", "sharpe", "mtm_max_dd_pct",
            "worst_day_pct", "worst_week_pct", "worst5pct_mean_pct", "leg_trades", "leg_net",
            "mnq_trades", "margin_peak", "longest_underwater_days"]
    print(base[show].to_string(index=False))
    print("\n=== RECONCILIATION ===")
    print(json.dumps(recon, indent=2, ensure_ascii=False)[:4000])
    print("\n=== MNQ DIFF COUNTS ===")
    print(diff["category"].value_counts().to_string())
    print("\n=== ANNUAL ===")
    print(annual.to_string(index=False))
    print("\n=== STRESS ===")
    print(stress.to_string(index=False))
    print("\n=== BOOTSTRAP ===")
    print(boot.to_string(index=False))
    print("\n=== COVERAGE (per instrument) ===")
    for r in ann["instruments"]:
        print({k: r[k] for k in ("instrument", "sessions_in_window", "sessions_complete_26",
                                 "eligible_sessions", "roll_excluded_sessions", "invalid_ohlc_rows",
                                 "duplicate_timestamps")})
    print("\n=== YEARLY COMPLETE RATE ===")
    print(cov.to_string(index=False))
    print("\n=== BENCHMARKS (1 lot buy&hold, attribution only) ===")
    print(bench.to_string(index=False))
    print("\n=== OPPORTUNITY OUTCOMES ===")
    if "outcome" in opp.columns:
        print(opp.groupby(["arm", "outcome"]).size().to_string())
    print("\n=== LEG TRADES PER ARM (shared) ===")
    if len(trades):
        leg = trades[(trades["case"].astype(str).str.endswith("_shared")) & (trades["kind"] == "LEG")]
        if len(leg):
            g = leg.groupby("case").agg(n=("net", "size"), net=("net", "sum"), win=("net", lambda x: (x > 0).mean()),
                                        stops=("reason", lambda x: (x == "STOP").mean()))
            print(g.to_string())


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261212")
