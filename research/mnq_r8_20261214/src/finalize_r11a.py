"""R1.1a finalisation: risk checkpoint, R1.1->R1.1a diffs, report metrics, checksums.

    python src/finalize_r11a.py <run_id>

The comparison baseline for trade/daily invariance is the read-only R1.1 run
`.research_cache/incremental_r11/round1_r11`.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import attrib
import common
import matrix
from common import CACHE_ROOT, CASH, FROZEN, spec

R11 = common.CACHE_ROOT.parent / "incremental_r11/round1_r11"
POINT_VALUE = {"MNQ": 2.0, "MGC": 10.0, "MCL": 100.0, "M6E": 12500.0, "MES": 5.0}
TICK_DOLLAR = {"MNQ": 0.5, "MGC": 1.0, "MCL": 1.0, "M6E": 1.25, "MES": 1.25}


def _read(path: Path) -> pd.DataFrame:
    return pd.read_csv(path) if path.exists() else pd.DataFrame()


# --------------------------------------------------------------------------- #
# risk checkpoint (REVIEW "重点核算" table)
# --------------------------------------------------------------------------- #
def risk_audit(d: Path) -> dict:
    t = pd.read_csv(d / "trades.csv")
    leg = t[t["kind"] == "LEG"].copy()
    leg["post_over"] = leg["post_entry_risk_pct"] > 0.005 + 1e-12
    leg["realized_over"] = leg["realized_loss_pct"] > 0.005 + 1e-12
    rows = leg.groupby("case").agg(
        n=("net", "size"), plan=("planned_risk_pct", lambda s: int((s > 0.005 + 1e-12).sum())),
        post=("post_over", "sum"), realized=("realized_over", "sum"),
        max_post=("post_entry_risk_pct", "max"),
        max_realized=("realized_loss_pct", "max"),
        max_planned=("planned_risk_pct", "max"),
    ).reset_index()
    rows.to_csv(d / "risks.csv", index=False)
    exc = leg[(leg["post_over"] | leg["realized_over"]) & (~leg["case"].str.contains("no1545"))]
    exc = exc[["case", "instrument", "entry_dt", "signal_equity", "planned_risk_pct",
               "post_entry_risk_pct", "realized_loss_pct", "net", "reason", "entry_ref",
               "exit_ref", "protect_ref"]]
    exc.to_csv(d / "exceptions.csv", index=False)
    base = {"A1": "A1_shared_base", "A2": "A2_shared_base", "A3": "A3_shared_base",
            "A4": "A4_shared_base", "B1": "B1_shared_base", "C1": "C1_shared_base"}
    acceptance = {"expected": {"A1": (3, 0), "A2": (7, 1), "A3": (17, 2), "A4": (3, 1),
                               "B1": (37, 12), "C1": (0, 0)},
                  "actual": {}, "checks": {}}
    for arm, case in base.items():
        r = rows[rows["case"] == case]
        if len(r) == 0:
            continue
        r = r.iloc[0]
        acceptance["actual"][arm] = {"n": int(r["n"]), "post_over": int(r["post"]),
                                     "realized_over": int(r["realized"]),
                                     "max_realized": float(r["max_realized"]),
                                     "max_post": float(r["max_post"])}
        exp = acceptance["expected"][arm]
        acceptance["checks"][f"{arm}_post_realized"] = (int(r["post"]), int(r["realized"])) == exp
    b1c = rows[rows["case"] == "B1_shared_comm2_slip2"]
    if len(b1c):
        r = b1c.iloc[0]
        acceptance["actual"]["B1_comm2_slip2"] = {"n": int(r["n"]), "post_over": int(r["post"]),
                                                  "realized_over": int(r["realized"]),
                                                  "max_realized": float(r["max_realized"])}
        acceptance["checks"]["B1_comm2_slip2_36_10"] = (int(r["post"]), int(r["realized"])) == (36, 10)
    a4 = acceptance["actual"].get("A4", {})
    acceptance["checks"]["A4_max_realized_0.50231pct"] = (
        abs(float(a4.get("max_realized", -1)) - 0.005023051651360022) < 1e-12)
    acceptance["checks"]["planned_over_zero"] = int(rows["plan"].sum()) == 0
    common.json_write(d / "risk_acceptance.json", acceptance)
    return acceptance


# --------------------------------------------------------------------------- #
# R1.1 -> R1.1a invariance
# --------------------------------------------------------------------------- #
def diff_vs_r11(d: Path) -> dict:
    new_t = pd.read_csv(d / "trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    old_t = pd.read_csv(R11 / "trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    cols = ["kind", "instrument", "signal_dt", "entry_dt", "exit_dt", "size", "entry", "exit",
            "stop", "reason", "net", "entry_fee", "exit_fee"]
    rows = []
    cases = sorted(set(new_t["case"]) | set(old_t["case"]))
    for case in cases:
        o = old_t[old_t["case"] == case].sort_values(["kind", "signal_dt", "entry_dt"]).reset_index(drop=True)
        n = new_t[new_t["case"] == case].sort_values(["kind", "signal_dt", "entry_dt"]).reset_index(drop=True)
        if len(o) != len(n):
            rows.append({"case": case, "status": "COUNT_DIFF", "old_n": len(o), "new_n": len(n)})
            continue
        same = True
        for c in cols:
            if c in ("signal_dt", "entry_dt", "exit_dt"):
                same &= bool((pd.to_datetime(o[c]) == pd.to_datetime(n[c])).all())
            elif c in ("kind", "instrument", "reason"):
                same &= bool((o[c].astype(str) == n[c].astype(str)).all())
            elif c == "size":
                same &= bool((o[c].astype(int) == n[c].astype(int)).all())
            else:
                same &= bool(np.allclose(o[c].astype(float), n[c].astype(float), atol=1e-9, rtol=0))
        if not same:
            rows.append({"case": case, "status": "VALUE_DIFF", "old_n": len(o), "new_n": len(n)})
    diff = pd.DataFrame(rows)
    diff.to_csv(d / "diff_trades_vs_r11.csv", index=False)
    new_d = pd.read_csv(d / "daily.csv", parse_dates=["dt"])
    old_d = pd.read_csv(R11 / "daily.csv", parse_dates=["dt"])
    drows = []
    for case in sorted(set(new_d["case"]) | set(old_d["case"])):
        o = old_d[old_d["case"] == case].set_index("dt")["equity"]
        n = new_d[new_d["case"] == case].set_index("dt")["equity"]
        if len(o) == 0 or len(n) == 0:
            drows.append({"case": case, "status": "MISSING", "max_abs_diff": np.nan})
            continue
        idx = o.index.intersection(n.index)
        mx = float((n.reindex(idx) - o.reindex(idx)).abs().max())
        drows.append({"case": case, "status": "OK" if len(idx) == len(o) == len(n) else "INDEX_DIFF",
                      "days_old": len(o), "days_new": len(n), "max_abs_diff": mx})
    dd = pd.DataFrame(drows)
    dd.to_csv(d / "diff_daily_vs_r11.csv", index=False)
    out = {"cases_trades": int(len(cases)),
           "trade_value_diffs": int((diff["status"] != "OK").sum()) if len(diff) else 0,
           "daily_cases": int(len(dd)),
           "daily_max_abs_diff": float(dd["max_abs_diff"].max()) if len(dd) else float("nan"),
           "daily_over_cent": int((dd["max_abs_diff"] > 0.01).sum()) if len(dd) else 0}
    common.json_write(d / "invariance_vs_r11.json", out)
    return out


# --------------------------------------------------------------------------- #
# report metrics
# --------------------------------------------------------------------------- #
def report_metrics(d: Path, ctx: "matrix.Ctx", verdicts: list[dict]) -> dict:
    recon = json.loads((d / "reconciliation.json").read_text())
    freq = pd.read_csv(d / "freq.csv")
    instart = pd.read_csv(d / "instart.csv")
    mount = pd.read_csv(d / "mount_control.csv")
    control = _read(d / "control_1545.csv")
    stress = pd.read_csv(d / "stress.csv")
    alt = _read(d / "stress_alt_b0.csv")
    anomalies = json.loads((d / "data_anomalies.json").read_text())
    ra = json.loads((d / "risk_acceptance.json").read_text())
    inv = json.loads((d / "invariance_vs_r11.json").read_text())
    out: dict = {"arms": {}, "coverage": {}, "risk_acceptance": ra, "invariance_vs_r11": inv,
                 "warnings": []}
    fr = {r["arm"]: r for r in freq.to_dict("records")}
    ins = {r["arm"]: r for r in instart.to_dict("records")}
    for v in verdicts:
        arm = v["arm"]; br = recon[arm]; delta = br["delta_equity"]; resize = br["b0_realized_change"]
        out["arms"][arm] = {
            "role": v["role"], "verdict": v["verdict"], "exec_status": v["exec_status"],
            "window": v["window"], "start": v.get("start"),
            "new_leg_trades_shared": v["shared_leg_trades"],
            "new_leg_net_shared": v["shared_leg_net"],
            "new_leg_trades_diag": v["diagnostic_leg_trades"],
            "new_leg_net_diag": v["diagnostic_leg_net"],
            "increment_per_year": fr.get(arm, {}).get("increment_per_year"),
            "total_per_year": fr.get(arm, {}).get("total_per_year"),
            "prereq_days": fr.get(arm, {}).get("prereq_days"),
            "calendar_ceiling_per_year": fr.get(arm, {}).get("calendar_ceiling_per_year"),
            "prereq_ceiling_per_year": fr.get(arm, {}).get("prereq_ceiling_per_year"),
            "gap_to_150_per_year": fr.get(arm, {}).get("gap_to_150_per_year"),
            "zero_increment_weeks": fr.get(arm, {}).get("zero_increment_weeks"),
            "longest_wait_eligible_days": fr.get(arm, {}).get("longest_wait_eligible_days"),
            "b0_cagr_pct": v["b0_cagr_pct"], "shared_cagr_pct": v["shared_cagr_pct"],
            "cagr_delta_pp": v["shared_cagr_pct"] - v["b0_cagr_pct"],
            "b0_sharpe": v["b0_sharpe"], "shared_sharpe": v["shared_sharpe"],
            "b0_dd_pct": v["b0_dd_pct"], "shared_dd_pct": v["shared_dd_pct"],
            "mtm_dd_shared_pct": v.get("mtm_dd_shared_pct"),
            "mtm_dd_b0_pct": v.get("mtm_dd_b0_pct"),
            "delta_equity": delta, "new_leg_net": br["new_leg_net"], "b0_resize_effect": resize,
            "resize_share_of_delta": (resize / delta) if delta else float("nan"),
            "bridge_residual": br["residual"],
            "daily_recon_max_error": br.get("daily_reconstruction", {}).get("max_daily_error"),
            "risk_planned_over_pct": v.get("risk_planned_over_pct"),
            "risk_post_over_count": v.get("risk_post_over_count"),
            "risk_realized_over_count": v.get("risk_realized_over_count"),
            "risk_post_max_pct": v.get("risk_post_max_pct"),
            "risk_realized_max_pct": v.get("risk_realized_max_pct"),
            "data_issues": v.get("data_issues"),
            "instart": ins.get(arm),
            "vision_gap": {
                "increment_per_year": fr.get(arm, {}).get("increment_per_year"),
                "total_per_year": fr.get(arm, {}).get("total_per_year"),
                "prereq_ceiling_per_year": fr.get(arm, {}).get("prereq_ceiling_per_year"),
                "cagr_vs_45pp": v["shared_cagr_pct"] - 45.0,
                "dd_abs_vs_22pp": abs(v["shared_dd_pct"]) - 22.0,
                "sharpe_vs_1_90": v["shared_sharpe"] - 1.90,
            },
        }
    out["mount_control"] = mount.to_dict("records")
    out["control_1545"] = control.to_dict("records") if len(control) else []
    out["stress_cagr_delta"] = {}
    for _, r in stress[stress["account"] == "shared"].iterrows():
        out["stress_cagr_delta"].setdefault(r["arm"], {})[r["scenario"]] = float(r["cagr_delta_vs_base_b0_pp"])
    out["coverage"] = {r["instrument"]: {k: r[k] for k in (
        "sessions_in_window", "sessions_complete_26", "sessions_missing_entirely",
        "sessions_incomplete", "eligible_sessions", "eligible_after_roll_gate",
        "roll_excluded_sessions", "invalid_ohlc_rows")} for r in anomalies["instruments"]}
    out["coverage"]["MNQ"] = {"source": "frozen L inputs", "note": "P0 exact reproduction"}
    try:
        out["bootstrap"] = pd.read_csv(d / "bootstrap.csv").to_dict("records")
    except Exception:  # noqa: BLE001
        pass
    common.json_write(d / "report_metrics.json", out)
    return out


# --------------------------------------------------------------------------- #
def _close_series(ctx: "matrix.Ctx", arm: str) -> dict[str, pd.Series]:
    out = {}
    mnq = ctx.mnq_for(arm); t = spec("MNQ")["tick"]
    out["MNQ"] = (mnq["close"] * t)[mnq.index.strftime("%H:%M") == "16:00"]
    cfg = FROZEN["arms"][arm]
    if cfg["group"] != "C":
        leg = ctx.leg[arm]; tl = spec(cfg["instrument"])["tick"]
        out[cfg["instrument"]] = (leg["close"] * tl)[leg.index.strftime("%H:%M") == "16:00"]
    return out


def augment_recon(d: Path, ctx: "matrix.Ctx") -> None:
    recon = json.loads((d / "reconciliation.json").read_text())
    trades = pd.read_csv(d / "trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    daily = pd.read_csv(d / "daily.csv", parse_dates=["dt"])
    for arm, br in recon.items():
        t = trades[trades["case"] == f"{arm}_shared_base"]
        dl = daily[daily["case"] == f"{arm}_shared_base"].set_index("dt")["equity"]
        if len(t) == 0 or len(dl) == 0:
            continue
        br["daily_reconstruction"] = attrib.daily_reconstruction(t, dl, _close_series(ctx, arm), [])
        br["horizon"] = "full_window"
    common.json_write(d / "reconciliation.json", recon)


def audit_r2(d: Path, ctx: "matrix.Ctx") -> dict:
    """R1.1a-rework acceptance: gap decomposition, C1 raw notional, pending, C1 calendar."""
    import verify_r11

    trades = pd.read_csv(d / "trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    orders = pd.read_csv(d / "orders.csv")
    tick = spec("MNQ")["tick"]
    adj = ctx.mnq_full["close"] * tick
    raw = ctx.mnq_full["rawclose"]
    ga = verify_r11.check_gap_alignment(trades, orders, adj_close=adj, raw_close=raw)
    leg = trades[(trades["kind"] == "LEG") & (~trades["case"].str.contains("no1545"))]
    stop = leg[leg["reason"] == "STOP"]
    sched = leg[leg["reason"] != "STOP"]
    gap_rows = []
    for arm, g in leg.groupby("arm"):
        s = g[g["reason"] == "STOP"]; x = g[g["reason"] != "STOP"]
        gap_rows.append({"arm": arm, "stop_n": len(s),
                         "stop_gap_zero": int((s["exit_gap_points"].abs() < 1e-9).sum()),
                         "stop_gap_negative": int((s["exit_gap_points"] < -1e-9).sum()),
                         "stop_gap_positive": int((s["exit_gap_points"] > 1e-9).sum()),
                         "scheduled_n": len(x),
                         "scheduled_gap_nonzero": int((x["exit_gap_points"].abs() > 1e-9).sum()),
                         "entry_gap_max_abs": float(g["entry_gap_points"].abs().max())})
    pd.DataFrame(gap_rows).to_csv(d / "gap_checks.csv", index=False)
    m_c1 = pd.read_csv(d / "risk_15m_C1.csv", parse_dates=["dt"]).set_index("dt")
    c1_row = m_c1.loc[pd.Timestamp("2020-08-18 14:00:00")]
    c1 = {"leg_notional": float(c1_row["leg_notional"]),
          "leg_price_raw": float(c1_row["leg_price_raw"]),
          "leg_stop_risk": float(c1_row["leg_stop_risk"]),
          "expected_notional_22753": abs(float(c1_row["leg_notional"]) - 22753.0) < 1e-6,
          "stop_risk_198": abs(float(c1_row["leg_stop_risk"]) - 198.0) < 1e-6}
    m4 = pd.read_csv(d / "risk_15m_A4.csv", parse_dates=["dt"]).set_index("dt")
    pend = m4[m4["pending_new_entries"] > 0]
    after = m4.loc[pd.Timestamp("2020-04-29 12:30:00")]
    pending = {"bars_with_pending": int(len(pend)),
               "first_pending_bar": str(pend.index[0]) if len(pend) else None,
               "first_pending_notional": float(pend.iloc[0]["pending_entry_notional"]) if len(pend) else 0.0,
               "first_pending_margin": float(pend.iloc[0]["pending_entry_margin"]) if len(pend) else 0.0,
               "after_fill_available": float(after["available_notional"]),
               "after_fill_ok_103586_50": abs(float(after["available_notional"]) - 103586.50) < 0.01}
    freq = pd.read_csv(d / "freq.csv")
    fc1 = freq[freq["arm"] == "C1"].iloc[0]
    elig_c1 = ctx.eligible["C1"]
    cal = {"eligible_days": int(fc1["eligible_days"]), "prereq_days": int(fc1["prereq_days"]),
           "ceiling": float(fc1["prereq_ceiling_per_year"]),
           "mnq_eligible_len": int(len(elig_c1)),
           "mnq_eligible_max": str(pd.Timestamp(elig_c1.max()).date()),
           "uses_mnq_not_mgc": int(fc1["eligible_days"]) == int(len(elig_c1)),
           "ends_2026_12_10": pd.Timestamp(elig_c1.max()) == pd.Timestamp("2026-12-10")}
    checks = {
        "gap_alignment_all": bool(ga["ok"]),
        "no_positive_stop_gap": bool((stop["exit_gap_points"] <= 1e-9).all()),
        "stop_gap_equals_trigger_minus_stop": bool(
            ((stop["exit_gap_points"] - (stop["exit_trigger_price"] - stop["stop"])).abs() < 1e-9).all()),
        "scheduled_gap_zero": bool((sched["exit_gap_points"].abs() < 1e-9).all()),
        "c1_notional_raw_22753": c1["expected_notional_22753"],
        "c1_stop_risk_adjusted_198": c1["stop_risk_198"],
        "a4_pending_reserved": pending["bars_with_pending"] > 0 and pending["first_pending_notional"] > 0,
        "a4_after_fill_103586_50": pending["after_fill_ok_103586_50"],
        "c1_calendar_mnq": cal["uses_mnq_not_mgc"] and cal["ends_2026_12_10"],
    }
    out = {"checks": checks, "gap_alignment_errors": ga["errors"][:20],
           "gap_by_arm": gap_rows, "c1_notional": c1, "a4_pending": pending,
           "c1_calendar": cal}
    common.json_write(d / "audit_acceptance.json", out)
    bad = [k for k, v in checks.items() if not v]
    if bad:
        raise SystemExit(f"R1.1a-rework acceptance failed: {bad}")
    return out


def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    ctx = matrix.Ctx(d / "finalize_ctx")
    import finalize_r11 as base  # reuse benchmark implementation
    pd.DataFrame(base.benchmarks(ctx)).to_csv(d / "benchmarks.csv", index=False)
    verdicts = json.loads((d / "verdicts.json").read_text()) if (d / "verdicts.json").exists() else []
    if not verdicts:
        v = pd.read_csv(d / "verdicts.csv")
        verdicts = [{k: (ast.literal_eval(val) if isinstance(val, str) and val[:1] in "[{(" else val)
                     for k, val in r.items()} for _, r in v.iterrows()]
    common.json_write(d / "verdicts.json", verdicts)
    augment_recon(d, ctx)
    ra = risk_audit(d)
    inv = diff_vs_r11(d)
    rm = report_metrics(d, ctx, verdicts)
    au = audit_r2(d, ctx)
    lines = []
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json") \
                and "logs" not in p.parts and "failures" not in p.parts:
            lines.append(f"{common.sha256_file(p)}  {p.relative_to(d)}")
    (d / "checksums.sha256").write_text("\n".join(lines) + "\n")
    print(json.dumps({"risk_acceptance": ra["checks"], "invariance": inv,
                      "audit_r2": au["checks"], "c1_calendar": au["c1_calendar"],
                      "a4_pending": au["a4_pending"], "arms": list(rm["arms"])},
                     indent=2, ensure_ascii=False)[:4500])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_r11a")
