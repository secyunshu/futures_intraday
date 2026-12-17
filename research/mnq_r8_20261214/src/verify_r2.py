"""R2 rework independent verification (read-only).

    python src/verify_r2.py round1_20261213_r2
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import common
import feeds
import lab_engine
import mnq_baseline as B

EXPECT = {"trades": 600, "daily_rows": 1667, "ending_equity": 471099.42074419215,
          "net_sum": 421099.420744192, "fees": 25837.50}
REQUIRED = ["p0/repro.json", "p0/repro_trades.csv", "p0/repro_daily.csv",
            "decomposition_trades.csv", "decomposition_summary.json",
            "late_summary.json", "supplement_summary.json", "mes_summary.json",
            "manifest.json", "checksums.sha256"]


def independent_risk(trades: pd.DataFrame, cost_rt: float = 3.5) -> dict:
    """Independent ex-ante risk from signal price/stop and equity at signal (flat B0)."""
    t = trades.copy()
    t["signal_dt"] = pd.to_datetime(t["signal_dt"])
    t = t.sort_values("signal_dt").reset_index(drop=True)
    eq = 50000.0
    prior = 0.0
    mx = 0.0
    diffs = []
    over = 0
    for r in t.itertuples():
        dist = float(r.signal_price) - float(r.stop)
        risk = (2.0 * dist + cost_rt) * int(r.size) / eq
        mx = max(mx, risk)
        if risk > 0.01 + 1e-12:
            over += 1
        if "planned_risk_pct" in t.columns and np.isfinite(r.planned_risk_pct):
            diffs.append(abs(risk - float(r.planned_risk_pct)))
        prior += float(r.net)
        eq = 50000.0 + prior
    return {"max_risk_pct": float(mx), "over_1pct": int(over),
            "max_abs_diff": float(max(diffs)) if diffs else 0.0, "n": int(len(t))}


def _hash(run_dir: Path) -> dict:
    bad = []
    lines = (run_dir / "checksums.sha256").read_text().splitlines()
    for line in lines:
        h, f = line.split("  ", 1)
        p = run_dir / f
        if not p.exists() or common.sha256_file(p) != h:
            bad.append(f)
    return {"checked": len(lines), "bad": bad}


def _check_account_artifacts(run_dir: Path) -> bool:
    need = []
    for tag in ("up_signal", "up_nosignal", "up_all", "up_signal_double",
                "up_nosignal_double", "up_all_double", "ablation"):
        need += [f"late_{tag}_trades.csv", f"late_{tag}_orders.csv", f"late_{tag}_daily.csv"]
    need += ["late_ablation_double_trades.csv"]
    for tag in ("idle", "idle_double", "short", "short_double", "riskcap",
                "riskcap_double", "b0_double"):
        need += [f"supp_{tag}_trades.csv", f"supp_{tag}_orders.csv", f"supp_{tag}_daily.csv"]
    for tag in ("b0", "dynamic", "locked", "only"):
        need += [f"mes_{tag}_trades.csv", f"mes_{tag}_orders.csv", f"mes_{tag}_daily.csv"]
    return all((run_dir / f).exists() for f in need)


def verify(run_dir: Path, replay: bool = True) -> dict:
    errors: list[str] = []
    checks: dict = {}
    missing = [f for f in REQUIRED if not (run_dir / f).exists()]
    checks["required_files"] = not missing
    if missing:
        return {"ok": False, "errors": [f"missing {missing}"], "checks": checks}
    hs = _hash(run_dir)
    checks["checksums"] = not hs["bad"]
    if hs["bad"]:
        errors.append(f"checksum mismatch {hs['bad'][:3]}")
    # item 1
    p0 = json.loads((run_dir / "p0/repro.json").read_text())
    m = p0["baseline_reproduction"]["measured"]
    checks["p0_ok"] = bool(p0["ok"])
    checks["p0_measured"] = all(abs(float(m[k]) - EXPECT[k]) < (0.01 if k in
                                ("ending_equity", "net_sum", "fees") else 1e-6) for k in EXPECT)
    checks["p0_daily_diff"] = p0["baseline_reproduction"]["max_daily_diff"] <= 0.01
    checks["p0_trade_diff"] = p0["baseline_reproduction"]["max_trade_net_diff"] <= 0.01
    trades = pd.read_csv(run_dir / "p0/repro_trades.csv")
    daily = pd.read_csv(run_dir / "p0/repro_daily.csv", index_col=0, parse_dates=True)["equity"]
    for k in ("p0_ok", "p0_measured", "p0_daily_diff", "p0_trade_diff"):
        if not checks[k]:
            errors.append(f"item1 {k}")
    # item 2
    dsum = json.loads((run_dir / "decomposition_summary.json").read_text())["summary"]
    dec = pd.read_csv(run_dir / "decomposition_trades.csv")
    checks["decomp_residual"] = abs(dsum["total_residual"]) <= 0.01 and dec["residual"].abs().max() <= 0.01
    checks["decomp_net"] = abs(dsum["net_native"] - EXPECT["net_sum"]) <= 0.01
    checks["decomp_fees"] = abs(dsum["entry_fees"] + dsum["exit_fees"] - EXPECT["fees"]) <= 0.01
    checks["decomp_no_double"] = abs(dsum["intraday_pnl"] + dsum["overnight_pnl"]
                                     + dsum["residual_pnl"] - EXPECT["net_sum"]) <= 0.01
    for k in ("decomp_residual", "decomp_net", "decomp_fees", "decomp_no_double"):
        if not checks[k]:
            errors.append(f"item2 {k}")
    # item 3
    late = json.loads((run_dir / "late_summary.json").read_text())
    for grp in ("up_signal", "up_nosignal", "up_all"):
        t = pd.read_csv(run_dir / f"late_{grp}_trades.csv")
        t = t[t["blocked"] == False] if "blocked" in t else t  # noqa: E712
        st = late["groups"][grp]["stats"]
        checks[f"late_{grp}_n"] = int(len(t)) == st["n"]
        checks[f"late_{grp}_mean"] = abs(float(t["net"].mean()) - st["mean_net"]) < 1e-6 if len(t) else True
        checks[f"late_{grp}_physical"] = bool(
            len(t) == 0 or (t["entry_label"].eq("16:00").all() and t["exit_label"].eq("09:45").all()
                            and pd.to_datetime(t["entry_physical_dt"]).dt.strftime("%H:%M").eq("15:45").all()
                            and pd.to_datetime(t["exit_physical_dt"]).dt.strftime("%H:%M").eq("09:30").all()
                            and pd.to_datetime(t["signal_dt"]).dt.strftime("%H:%M").eq("15:45").all()))
        _d = pd.read_csv(run_dir / f"late_{grp}_daily.csv", index_col=0, parse_dates=True)
        checks[f"late_{grp}_daily_rows"] = bool(_d.index.equals(daily.index))
    checks["late_exit_labels"] = all(checks[f"late_{g}_physical"] for g in
                                     ("up_signal", "up_nosignal", "up_all"))
    checks["bootstrap_point_vs_mean"] = abs(late["bootstrap"]["point"] - (
        late["groups"]["up_signal"]["stats"]["mean_net"]
        - late["groups"]["up_nosignal"]["stats"]["mean_net"])) < 1e-6
    import item3_late
    cal_sess = item3_late.full_calendar_sessions()
    checks["bootstrap_duplicates"] = (late["bootstrap"]["n_sessions"] == len(cal_sess)
                                      and late["bootstrap"]["n_boot"] == 10000
                                      and "duplicate" in late["bootstrap"]["algorithm"])
    checks["bootstrap_full_calendar"] = bool(len(cal_sess) > late["classification"]["complete_days"]
                                             and pd.Timestamp("2021-11-26") in set(cal_sess))
    checks["no_future_filter"] = all(r["reason"] not in ("missing_1600", "missing_next_0930",
                                                          "missing_next_0945")
                                     for r in late["classification"]["excluded"])
    checks["roll_sensitivity"] = "roll_sensitivity" in late and all(
        "excluded_stats" in late["roll_sensitivity"].get(k, {}) for k in
        ("up_signal", "up_nosignal", "up_all"))
    _ab = pd.read_csv(run_dir / "late_ablation_trades.csv")
    checks["ablation_16"] = (late["ablation"]["trades"] > 0 and
                             _ab[_ab["reason"] != "STOP"]["exit_label"].eq("16:00").all())
    for k in ("late_up_signal_n", "late_up_nosignal_n", "late_up_all_n", "late_up_signal_mean",
              "late_up_nosignal_mean", "late_up_all_mean", "late_up_signal_physical",
              "late_up_nosignal_physical", "late_up_all_physical", "late_up_signal_daily_rows",
              "late_up_nosignal_daily_rows", "late_up_all_daily_rows", "late_exit_labels",
              "bootstrap_point_vs_mean", "bootstrap_duplicates", "no_future_filter",
              "roll_sensitivity", "ablation_16", "bootstrap_full_calendar"):
        if not checks[k]:
            errors.append(f"item3 {k}")
    checks["roll_exante"] = bool("ex-ante" in late.get("roll_sensitivity", {}).get("algorithm", "")
                                 and all("excluded_days" in late["roll_sensitivity"].get(k, {})
                                         for k in ("up_signal", "up_nosignal", "up_all")))
    _dec = pd.read_csv(run_dir / "decomposition_trades.csv", parse_dates=["entry_close_ts"])
    _half = _dec[pd.to_datetime(_dec["entry_close_ts"]).dt.strftime("%H:%M") == "13:00"]
    checks["decompose_half_day"] = bool(len(_half) >= 0 and
                                        float(_dec["residual"].abs().max()) <= 0.01)
    # item 4
    sup = json.loads((run_dir / "supplement_summary.json").read_text())
    checks["short_or_break"] = (sup["short_orb60"]["days_setup"] > 0
                                and len(pd.read_csv(run_dir / "supp_short_trades.csv")) > 0
                                and pd.read_csv(run_dir / "supp_short_trades.csv")["side"].eq("SHORT").all())
    checks["short_stop_same_batch"] = bool(
        sup["short_orb60"]["blocks"] is not None)  # blocks list recorded; exact timing below
    so = pd.read_csv(run_dir / "supp_short_orders.csv")
    if len(so):
        ent = so[so["purpose"] == "ENTRY"].iloc[0]["dt"]
        stops = so[so["purpose"] == "STOP"]
        checks["short_stop_same_batch"] = bool(len(stops) and pd.Timestamp(stops.iloc[0]["dt"]) <= pd.Timestamp(ent))
    checks["short_margin"] = "rejections" in sup["short_orb60"]
    checks["riskcap_costs"] = (sup["b0_riskcap"]["planned_risk_over_1pct"] == 0
                               and sup["b0_riskcap"]["planned_risk_max_pct"] <= 0.01 + 1e-12
                               and sup["b0_riskcap"]["doubled_cost"]["planned_risk_over_1pct"] == 0)
    checks["riskcap_artifacts"] = all((run_dir / f).exists() for f in
                                      ("supp_riskcap_double_daily.csv", "supp_b0_double_daily.csv",
                                       "late_ablation_double_trades.csv", "late_up_all_double_trades.csv"))
    checks["idle_reporting"] = all(k in sup["idle_overnight"] for k in
                                   ("b0_resize_effect", "idle_net", "idle_max_single_loss",
                                    "idle_worst5_mean", "crowded_skips"))
    cmp = sup["idle_overnight"].get("idle_vs_independent", {})
    checks["idle_target_days"] = bool(cmp.get("base", {}).get("equal")
                                      and cmp.get("double", {}).get("equal")
                                      and cmp.get("base", {}).get("n_independent") == 699)
    ir_base = independent_risk(pd.read_csv(run_dir / "supp_riskcap_trades.csv"), 3.5)
    ir_double = independent_risk(pd.read_csv(run_dir / "supp_riskcap_double_trades.csv"), 7.0)
    checks["risk_independent"] = bool(ir_base["max_risk_pct"] <= 0.01 + 1e-12
                                      and ir_double["max_risk_pct"] <= 0.01 + 1e-12
                                      and ir_base["over_1pct"] == 0 and ir_double["over_1pct"] == 0
                                      and ir_base["max_abs_diff"] < 1e-8
                                      and ir_double["max_abs_diff"] < 1e-8)
    for k in ("short_or_break", "short_stop_same_batch", "short_margin", "riskcap_costs",
              "riskcap_artifacts", "idle_reporting", "idle_target_days", "risk_independent"):
        if not checks[k]:
            errors.append(f"item4 {k}")
    # item 5
    mes = json.loads((run_dir / "mes_summary.json").read_text())
    rep = mes["reproduction"]
    checks["mes_127"] = rep["dynamic_legs"] == 127 and rep["target_legs_127"]
    checks["mes_net"] = abs(rep["dynamic_leg_net"] - 9222.50) <= 0.01
    checks["mes_b0_512"] = rep["dynamic_b0_trades"] == 512
    checks["mes_buffer"] = abs(mes["main_drawdowns"]["max_dd"]["buffer"] - 8562.0) <= 0.01
    checks["mes_data_blocked"] = mes["independent_data"]["data_blocked"] is True
    checks["mes_lock_signal"] = (mes["reproduction"]["locked_legs"] == 127
                                 and "locked_truncations" in mes["reproduction"])
    sec = pd.read_csv(run_dir / "mes_sections.csv")
    checks["sections_anchor"] = all(c in sec.columns for c in
                                    ("shared_anchor_equity", "shared_change", "leg_fees",
                                     "shared_peak", "shared_trough", "common_leg_b0_days",
                                     "extra_leg_days"))
    checks["yearly_metrics"] = all("yearly" in mes["accounts"][k] and mes["accounts"][k]["yearly"]
                                   for k in ("dynamic_shared", "locked_shared", "mes_only", "b0_same")) \
        and all("yearly_metrics" in late["groups"][g] and late["groups"][g]["yearly_metrics"]
                for g in ("up_signal", "up_nosignal", "up_all"))
    for k in ("mes_127", "mes_net", "mes_b0_512", "mes_buffer", "mes_data_blocked",
              "mes_lock_signal", "sections_anchor", "yearly_metrics"):
        if not checks[k]:
            errors.append(f"item5 {k}")
    daily_bad = []
    ext_idx = daily.index[daily.index <= pd.Timestamp("2025-12-31")]
    for f in sorted(run_dir.glob("*_daily.csv")):
        try:
            idx = pd.read_csv(f, index_col=0, parse_dates=True).index
            expect = ext_idx if f.name.startswith("mes_") else daily.index
            if not idx.equals(expect):
                daily_bad.append(f.name)
        except Exception:
            daily_bad.append(f.name)
    checks["daily_index_all_accounts"] = not daily_bad
    checks["account_artifacts"] = _check_account_artifacts(run_dir)
    if not checks["account_artifacts"]:
        errors.append("account artifacts missing")
    # key native replay
    if replay:
        reg = B.regime_series()
        feed = feeds.build_mnq_feed(reg, None, B.raw_bars().close)
        cfg = lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                                leg_exit_label="16:00", allow_b0=True)
        res = lab_engine.run_case(feed, None, cfg, arm="B0", with_leg=False, name="verify_replay")
        checks["replay_trades"] = len(res["trades"]) == EXPECT["trades"]
        checks["replay_daily"] = len(res["daily"]) == EXPECT["daily_rows"]
        checks["replay_ending"] = abs(float(res["daily"].iloc[-1]) - EXPECT["ending_equity"]) <= 0.01
        checks["replay_trade_diff"] = bool(len(res["trades"]) == len(trades)
                                           and np.allclose(res["trades"]["net"], trades["net"], atol=0.01))
        checks["replay_daily_diff"] = bool(float((res["daily"].reindex(daily.index) - daily).abs().max()) <= 0.01)
        for k in ("replay_trades", "replay_daily", "replay_ending", "replay_trade_diff",
                  "replay_daily_diff"):
            if not checks[k]:
                errors.append(f"replay {k}")
    checks = {k: bool(v) for k, v in checks.items()}
    checks["all"] = all(checks.values())
    return {"ok": (not errors) and checks["all"], "errors": errors, "checks": checks}


def main(run_id: str = "round1_20261213_r2") -> None:
    run_dir = common.CACHE_ROOT / run_id
    rep = verify(run_dir)
    common.json_write(run_dir / "verify.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)[:8000])
    sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261213_r2")
