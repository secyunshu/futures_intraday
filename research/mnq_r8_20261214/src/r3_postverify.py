"""Independent verification of authoritative R3 post-processing outputs."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common
from common import CACHE_ROOT

EXPECT7 = [116.0, -285.0, 1704.0, -1687.5, 816.5, 2730.0, 4693.0]
REQ = ["postprocess_summary.json", "bridges_corrected.csv", "bt_seven_direct.csv",
       "bt_seven_summary.json", "annual_detail.csv", "exbest_year.csv",
       "drawdown_intervals.csv", "baseline_dd_buffer.csv", "roll_summary.csv",
       "module_summary.csv", "bootstrap_corrected.csv", "ohlc_trigger_checks.csv",
       "orb_budget.csv", "extreme_day_dd.csv"]


def verify(run_id="round1_20261213_r2", post="postprocess"):
    run = CACHE_ROOT / run_id; d = run / post; err = []; chk = {}
    miss = [f for f in REQ if not (d / f).exists()]
    chk["required"] = not miss
    if miss: return {"ok": False, "errors": [f"missing {miss}"], "checks": chk}
    s = json.loads((d / "postprocess_summary.json").read_text())
    chk["summary_counts"] = (s.get("n_comparisons") == 36 and s.get("bootstrap_rows") == 36
                             and s.get("roll_rows") == 38 and s.get("dd_rows") == 38)
    t7 = pd.read_csv(d / "bt_seven_direct.csv"); ts = json.loads((d / "bt_seven_summary.json").read_text())
    chk["bt7_n"] = len(t7) == 7
    chk["bt7_direct"] = np.allclose(np.sort(t7["direct_exit_effect"].to_numpy()), np.sort(EXPECT7), atol=1e-9)
    chk["bt7_sum"] = abs(ts["direct_sum"] - 8087.0) <= 1e-9
    chk["bt7_share"] = abs(ts["max_share"] - 4693.0 / 8087.0) <= 1e-9
    chk["bt7_ex5"] = abs(ts["ex_best5_direct"] + 1972.5) <= 1e-9
    # independent B_T direct recompute from native ledgers
    base = pd.read_csv(run / "trades_baseline__base.csv"); arm = pd.read_csv(run / "trades_B_T__base.csv")
    for x in (base, arm):
        x["key"] = pd.to_datetime(x["signal_dt"]).astype(str) + "|" + x["sleeve"].astype(str)
    am = arm[arm["reason"] == "T_EXIT"].set_index("key")
    bm = base.set_index("key"); direct = []
    for k, ar in am.iterrows():
        br = bm.loc[k]; direct.append(int(br["size"]) * (ar["net"] / ar["size"] - br["net"] / br["size"]))
    chk["bt7_independent"] = np.allclose(np.sort(direct), np.sort(EXPECT7), atol=1e-9)
    ex = pd.read_csv(d / "exbest_year.csv")
    bt = ex[(ex.arm == "B_T") & (ex.cost == "base")].iloc[0]
    chk["exbest_not_old"] = abs(float(bt["ex_best_year_sum"]) - 23681.21) > 1.0
    # corrected bridges reconcile to native end delta
    br = pd.read_csv(d / "bridges_corrected.csv")
    chk["bridges_36"] = len(br) == 36
    chk["bridges_residual"] = bool(np.max(np.abs(br["residual"])) <= 0.01)
    chk["bridges_reconcile"] = bool(np.allclose(br["end_delta"], br["exit_effect"] + br["qty_effect"] + br["skipped"] + br["extra"], atol=0.01))
    # bootstrap point/CI and 1666
    b = pd.read_csv(d / "bootstrap_corrected.csv")
    chk["bootstrap_36"] = len(b) == 36
    chk["bootstrap_1666"] = bool((b["n_returns"] == 1666).all() and (b["n_boot"] == 10000).all())
    chk["bootstrap_point_ci"] = bool(b[["point_mean_ann_diff_pp", "mean_ann_diff_pp", "dd_improve_pp"]].notna().all().all()
                                     and b[["mean_ci", "dd_ci"]].notna().all().all())
    # ohlc independent checks
    o = pd.read_csv(d / "ohlc_trigger_checks.csv")
    chk["ohlc_rows"] = len(o) >= 1900
    chk["ohlc_fail"] = bool((~o["ok"]).sum() == 0)
    # dd intervals recompute
    ddi = pd.read_csv(d / "drawdown_intervals.csv")
    eq = pd.read_csv(run / "daily_baseline__base.csv", index_col=0, parse_dates=True)["equity"]
    peak = eq.cummax(); dd = eq / peak - 1; trough = dd.idxmin(); pk = eq.loc[:trough].idxmax()
    row = ddi[ddi.account == "baseline__base"].iloc[0]
    chk["dd_peak_trough"] = (pd.Timestamp(row["peak"]) == pd.Timestamp(pk) and pd.Timestamp(row["trough"]) == pd.Timestamp(trough))
    chk["dd_not_global_high"] = bool(pd.Timestamp(pk) != eq.idxmax())
    # ORB budget: 3% only ORB, B module not capped; independent window blocked
    ob = pd.read_csv(d / "orb_budget.csv"); r3 = ob[ob.account == "ORB_C3__base"].iloc[0]
    chk["orb3_module_only"] = int(r3["b_module_capped"]) == 0 and int(r3["capped_trades"]) > 0
    chk["orb3_not_account_cap"] = float(r3["max_planned_risk_pct"]) > 0.03
    chk["orb_cut_share"] = 0.0 < float(r3["cut_share"]) < 0.2
    # old run root outputs not modified by postprocess
    lines = (run / "checksums.sha256").read_text().splitlines()
    bad = [f for h, f in (ln.split("  ", 1) for ln in lines) if not f.startswith("postprocess/")
           and (not (run / f).exists() or common.sha256_file(run / f) != h)]
    chk["native_untouched"] = not bad
    checks = {k: bool(v) for k, v in chk.items()}; checks["all"] = all(checks.values())
    return {"ok": (not err) and checks["all"], "errors": err, "checks": checks}


def main(run_id="round1_20261213_r2", post="postprocess"):
    rep = verify(run_id, post)
    common.json_write(CACHE_ROOT / run_id / post / "verify_post.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)[:7000])
    sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261213_r2")
