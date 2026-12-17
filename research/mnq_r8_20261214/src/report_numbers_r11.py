"""Print a structured digest of a finished R1.1 run for REPORT_R11/HANDOFF_R11."""
from __future__ import annotations

import json
import sys

import pandas as pd

from common import CACHE_ROOT


def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    pd.set_option("display.width", 260)
    pd.set_option("display.max_columns", 80)
    v = pd.read_csv(d / "verdicts.csv")
    print("=== VERDICTS (R1.1) ===")
    cols = ["arm", "role", "exec_status", "verdict", "window", "start", "shared_leg_trades",
            "shared_leg_net", "diagnostic_leg_net", "b0_cagr_pct", "shared_cagr_pct",
            "b0_sharpe", "shared_sharpe", "b0_dd_pct", "shared_dd_pct", "trades_per_year",
            "risk_planned_over_pct", "risk_actual_over_pct", "risk_actual_max_pct", "data_issues"]
    print(v[[c for c in cols if c in v.columns]].to_string(index=False))
    print("\n--- reasons/checks ---")
    for _, r in v.iterrows():
        print(r["arm"], r["verdict"], r["exec_status"], r.get("reasons"))
        for c in ("checks", "subperiods"):
            val = r.get(c)
            if isinstance(val, str) and val.startswith("{"):
                import ast
                try:
                    print("   ", c, ast.literal_eval(val))
                except Exception:
                    pass
    print("\n=== OLD -> NEW METRIC DIFFS (paired B0 / diag / shared) ===")
    dm = pd.read_csv(d / "diff_metrics.csv")
    print(dm.to_string(index=False))
    print("\n=== OLD -> NEW DAILY DIFFS (max abs USD) ===")
    dd = pd.read_csv(d / "diff_daily.csv")
    print(dd.to_string(index=False))
    print("\n=== TRADE-LEVEL CHANGES ===")
    dt = pd.read_csv(d / "diff_trades.csv")
    print(dt.groupby(["case_new", "change"]).size().to_string())
    changed = dt[dt["change"] != "UNCHANGED"]
    print("\nchanged rows (first 40):")
    print(changed.head(40).to_string(index=False))
    print("\n=== VERDICT DIFFS ===")
    print(pd.read_csv(d / "diff_verdicts.csv").to_string(index=False))
    print("\n=== FREQUENCY ===")
    print(pd.read_csv(d / "freq.csv").to_string(index=False))
    print("\n=== INSTART ===")
    print(pd.read_csv(d / "instart.csv").to_string(index=False))
    print("\n=== MOUNT CONTROL ===")
    print(pd.read_csv(d / "mount_control.csv").to_string(index=False))
    print("\n=== 15:45 SINGLE-ITEM CONTROL ===")
    print(pd.read_csv(d / "control_1545.csv").to_string(index=False))
    print("\n=== DATA ISSUES ===")
    di = pd.read_csv(d / "data_issues.csv")
    print(di.to_string(index=False) if len(di) else "(none)")
    print("\n=== STRESS (shared vs paired B0) ===")
    st = pd.read_csv(d / "stress.csv")
    print(st[["arm", "scenario", "account", "cagr_pct", "max_dd_pct", "sharpe", "leg_net",
              "risk_planned_over_pct", "risk_actual_over_pct", "margin_peak",
              "cagr_delta_vs_base_b0_pp"]].to_string(index=False))
    print("\n=== STRESS ALT B0 (scenario-sized) ===")
    try:
        print(pd.read_csv(d / "stress_alt_b0.csv").to_string(index=False))
    except Exception:
        print("(missing)")
    print("\n=== BOOTSTRAP ===")
    print(pd.read_csv(d / "bootstrap.csv").to_string(index=False))
    print("\n=== COVERAGE / CEILING ===")
    rm = json.loads((d / "report_metrics.json").read_text())
    print("down_days_by_year", rm.get("down_days_by_year"), "total", rm.get("down_days_total_window"))
    print(json.dumps(rm.get("arm_opportunity_ceiling"), indent=1))
    print(json.dumps(rm.get("coverage"), indent=1)[:2500])
    print("\n=== PER-ARM DETAIL ===")
    print(json.dumps({k: {kk: vv for kk, vv in x.items() if kk in (
        "verdict", "exec_status", "new_leg_trades_shared", "new_leg_net_shared",
        "new_leg_net_diag", "increment_per_year", "total_per_year", "gap_to_150_per_year",
        "resize_share_of_delta", "delta_equity", "b0_resize_effect", "bridge_residual",
        "risk_planned_over_pct", "risk_actual_over_pct", "data_issues", "instart", "vision_gap")}
        for k, x in rm["arms"].items()}, indent=1, ensure_ascii=False)[:6000])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_r11")
