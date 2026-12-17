"""Read-only verification of R3 final authoritative post-processing."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common
from common import CACHE_ROOT

REQ = ["summary.json", "comparisons.csv", "exbest_year.csv", "annual_metrics.csv",
       "dd_buffer.csv", "unified_worst5.csv", "risk_by_module.csv", "ohlc_coverage.csv"]
EXPECT_BT = {"exit": 8087.0, "ex5": -1972.5, "qty": 8039.35, "exbest": 10257.35}


def verify(run_id="round1_20261213_r2", post="postprocess_final"):
    run = CACHE_ROOT / run_id; d = run / post; err = []; c = {}
    miss = [f for f in REQ if not (d / f).exists()]
    c["required"] = not miss
    if miss: return {"ok": False, "errors": [f"missing {miss}"], "checks": c}
    s = json.loads((d / "summary.json").read_text())
    c["comparisons_36"] = len(pd.read_csv(d / "comparisons.csv")) == 36
    cmp = pd.read_csv(d / "comparisons.csv")
    bt = cmp[(cmp.arm == "B_T") & (cmp.cost == "base")].iloc[0]
    c["bt_exit"] = abs(bt["exit_effect"] - EXPECT_BT["exit"]) <= 0.01
    c["bt_ex5_static"] = abs(bt["ex_best5_exit"] - EXPECT_BT["ex5"]) <= 0.01
    c["bt_ex5_not_direct"] = abs(bt["ex_best5_exit"] - bt["exit_effect"]) > 1
    c["bt_qty"] = abs(bt["qty_effect"] - EXPECT_BT["qty"]) <= 0.01
    c["bt_residual"] = abs(bt["residual"]) <= 0.01
    ex = pd.read_csv(d / "exbest_year.csv")
    exbt = ex[(ex.arm == "B_T") & (ex.cost == "base")].iloc[0]
    c["exbest_correct"] = abs(exbt["ex_best_year_sum"] - EXPECT_BT["exbest"]) <= 0.01
    c["exbest_36"] = len(ex) == 36
    c["exbest_not_old"] = abs(exbt["ex_best_year_sum"] - 23681.21) > 1
    am = pd.read_csv(d / "annual_metrics.csv")
    sample = am[am.account == "baseline__base"].iloc[0]
    c["arith_vs_cagr"] = abs(float(sample["arithmetic_ann_pct"]) - float(sample["cagr_pct"])) > 1e-6
    # dd buffer: same-cost baselines, self 0, ORB_C3 7312, interval definitions
    bf = pd.read_csv(d / "dd_buffer.csv")
    c["buffer_38"] = len(bf) == 38
    selfbad = [t for t in ("base", "double")
               if abs(float(bf[bf.account == f"baseline__{t}"]["buffer_usd"].iloc[0])) > 0.01
               or abs(float(bf[bf.account == f"baseline__{t}"]["buffer_pct"].iloc[0])) > 1e-9]
    c["buffer_self_zero"] = not selfbad
    o3 = bf[bf.account == "ORB_C3__base"].iloc[0]
    c["orb_c3_buffer_7312"] = abs(float(o3["buffer_usd"]) - 7312.0) <= 0.01
    c["buffer_residual"] = bool(np.max(np.abs(bf["residual"])) <= 0.01)
    c["buffer_pct_present"] = "buffer_pct" in bf.columns and bf["buffer_pct"].notna().all()
    bdd = bf[(bf.cost == "base") & (bf.account == "baseline__base")].iloc[0]
    c["interval_peak_trough"] = (pd.Timestamp(bdd["base_peak"]) == pd.Timestamp("2022-01-13")
                                 and pd.Timestamp(bdd["base_trough"]) == pd.Timestamp("2023-03-06"))
    # unified worst5 same days
    w = pd.read_csv(d / "unified_worst5.csv")
    c["worst5_unified"] = len(w) == 38 and w["worst_days"].nunique() == 1
    # risk full vs ORB module
    rk = pd.read_csv(d / "risk_by_module.csv")
    orb3 = rk[(rk.account == "ORB_C3__base")]
    r_orb = float(orb3[orb3.module == "ORB"]["max_planned_risk_pct"].iloc[0])
    r_all = float(orb3[orb3.module == "ALL"]["max_planned_risk_pct"].iloc[0])
    c["risk_module_separate"] = bool(r_orb <= 0.03 + 1e-12 and r_all > 0.03)
    # OHLC exhaustive coverage: expected target FWT trades count equals checked rows
    import r3_run
    acc = pd.read_csv(run / "accounts_all.csv"); trades = {k: pd.read_csv(run / f"trades_{k}.csv") for k in acc["account"]}
    exp = 0
    for r in acc.itertuples():
        modes = {m: v.get("exit") for m, v in r3_run.ARMS.get(r.arm, {}).items() if v.get("exit") in ("F", "W", "T")}
        if modes: exp += int(trades[r.account]["sleeve"].isin(modes).sum())
    o = pd.read_csv(d / "ohlc_coverage.csv")
    c["ohlc_coverage"] = len(o) == exp and exp > 0
    c["ohlc_reason"] = bool((o["ok_reason"]).all())
    c["ohlc_time"] = bool((o["ok_time"]).all())
    c["ohlc_price"] = bool((o["ok_price"]).all())
    c["ohlc_summary"] = (s["ohlc_reason_fail"] == 0 and s["ohlc_time_fail"] == 0 and s["ohlc_price_fail"] == 0)
    # native root untouched
    lines = (run / "checksums.sha256").read_text().splitlines()
    bad = [f for h, f in (ln.split("  ", 1) for ln in lines) if not f.startswith(post + "/")
           and (not (run / f).exists() or common.sha256_file(run / f) != h)]
    c["native_untouched"] = not bad
    checks = {k: bool(v) for k, v in c.items()}; checks["all"] = all(checks.values())
    return {"ok": (not err) and checks["all"], "errors": err, "checks": checks}


def main(run_id="round1_20261213_r2"):
    rep = verify(run_id); common.json_write(CACHE_ROOT / run_id / "postprocess_final" / "verify_final.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)[:7000]); sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261213_r2")
