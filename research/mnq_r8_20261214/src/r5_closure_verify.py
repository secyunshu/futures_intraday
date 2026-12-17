"""Read-only verification of R5 corrected closure statistics."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common
from common import CACHE_ROOT

REQ = ["closure_summary.json", "b0_state_groups.json", "comparisons35.csv", "buffers.csv",
       "exbest_year_usd.csv", "ledger_checks.csv", "checksums.sha256"]


def _resolve(arg):
    p = Path(arg)
    return p if p.is_absolute() else CACHE_ROOT / arg / "postprocess_corrected"


def verify(run="round1_20261214_r2"):
    d = _resolve(run); err = []; c = {}
    miss = [f for f in REQ if not (d / f).exists()]
    c["required"] = not miss
    if miss: return {"ok": False, "errors": [f"missing {miss}"], "checks": c}
    lines = (d / "checksums.sha256").read_text().splitlines()
    bad = [f for h, f in (ln.split("  ", 1) for ln in lines)
           if not (d / f).exists() or common.sha256_file(d / f) != h]
    c["checksums"] = not bad
    s = json.loads((d / "closure_summary.json").read_text())
    g = json.loads((d / "b0_state_groups.json").read_text())
    vd = g["VD"]["selected"]; vu = g["VD"]["unselected"]
    c["vd_groups"] = (vd["n"] == 137 and vu["n"] == 463
                      and abs(vd["planned_risk_mean_pct"] - 2.8801) < 0.01
                      and abs(vu["planned_risk_mean_pct"] - 2.2984) < 0.01
                      and abs(vd["per_lot_mean"] - 74.8029) < 0.01
                      and abs(vu["per_lot_mean"] - 40.7023) < 0.01
                      and abs(vd["net_equity_mean_pct"] - 0.5959) < 0.01
                      and abs(vu["net_equity_mean_pct"] - 0.3365) < 0.01
                      and abs(vd["gt3_loss_rate_pct"] - 2.9197) < 0.01
                      and abs(vu["gt3_loss_rate_pct"] - 1.2959) < 0.01)
    c["vd_b_coverage"] = s["vd_b_coverage"] == "27/157"
    c["intervention_separate"] = all("intervention" in g[k] and "selected" in g[k] for k in g)
    comp = pd.read_csv(d / "comparisons35.csv")
    c["comparisons_35"] = len(comp) == 35 and "ORB_C3__base" in set(comp.account)
    c["comparisons_resid"] = bool(np.max(np.abs(comp["residual"])) <= 0.01)
    buf = pd.read_csv(d / "buffers.csv")
    c["buffers_40"] = len(buf) == 40 and buf["buffer_pct"].notna().all() and buf["own_dd_pct"].notna().all()
    c["buffer_self"] = bool(np.allclose(buf[buf.account.isin(["B0__base", "B0__double"])]["buffer_pct"], 0.0, atol=1e-12))
    ex = pd.read_csv(d / "exbest_year_usd.csv")
    c["exbest_40"] = len(ex) == 35 and "ex_best_year_sum_usd" in ex.columns and "delta_by_year_usd" in ex.columns
    led = pd.read_csv(d / "ledger_checks.csv")
    c["ledger_all"] = (len(led) == 40 and float(led["net_max_abs"].max()) <= 0.01
                       and int(led["entry_time_mismatch"].sum()) == 0
                       and int(led["fee_gt_expected"].sum()) == 0)
    # independent B0 group recompute from native B0 ledger
    runp = CACHE_ROOT / (run if isinstance(run, str) else "round1_20261214_r2")
    b0 = pd.read_csv(runp / "B0__base_trades.csv")
    b0 = b0[b0["sleeve"].isin(["B", "ORB"])]
    st = pd.read_csv(runp / "states.csv", parse_dates=["day"]).set_index("day")
    on = b0["signal_dt"].map(lambda x: bool(st.loc[pd.Timestamp(x).normalize(), "VD"]))
    sel = b0[on.astype(bool)]; uns = b0[~on.astype(bool)]
    ind = (len(sel) == 137 and len(uns) == 463
           and abs(sel["planned_risk_pct"].mean() * 100 - 2.8801) < 0.01
           and abs(uns["planned_risk_pct"].mean() * 100 - 2.2984) < 0.01
           and abs((sel["net"] / sel["size"]).mean() - 74.8029) < 0.01)
    c["independent_vd"] = bool(ind)
    checks = {k: bool(v) for k, v in c.items()}; checks["all"] = all(checks.values())
    return {"ok": (not err) and checks["all"], "errors": err, "checks": checks}


def main(run="round1_20261214_r2"):
    d = _resolve(run); rep = verify(run); common.json_write(d / "verify_closure.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)); sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214_r2")
