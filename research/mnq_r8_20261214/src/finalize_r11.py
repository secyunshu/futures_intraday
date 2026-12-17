"""R1.1 finalisation: benchmarks, report metrics, old->new diffs, checksums.

    python src/finalize_r11.py <run_id>

Compares the revised ledger against the read-only R1 run
(`.research_cache/incremental_20261212/round1_20261212`) and writes
diff_trades.csv / diff_daily.csv / diff_metrics.csv / diff_verdicts.csv,
report_metrics.json, benchmarks.csv, frequency/eligible-ceiling tables.
"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pandas as pd

import attrib
import common
import datagate
import matrix
from common import CACHE_ROOT, CASH, FROZEN, spec

OLD = common.CACHE_ROOT.parent / "incremental_20261212/round1_20261212"
INSTR_ARM = {"MGC": "A1", "MCL": "A2", "M6E": "A3", "MES": "A4"}


def case_map(arms: list[str]) -> dict[str, str]:
    """R1.1 case name -> R1 case name (for identical-comparison pairs)."""
    m = {"B0_external_base": "B0_external_base", "B0_full_base": "B0_full_base"}
    for arm in arms:
        m[f"{arm}_paired_b0"] = f"{arm}_paired_b0"
        m[f"{arm}_diag_leg_base"] = f"{arm}_diag_leg"
        m[f"{arm}_shared_base"] = f"{arm}_shared"
        for scen in ("comm2", "slip2", "comm2_slip2", "margin1.5", "margin2",
                     "rollpad2", "miss10_s1", "miss10_s2", "miss10_s3"):
            m[f"{arm}_shared_{scen}"] = f"{arm}_shared_{scen}"
    return m


def benchmarks(ctx: matrix.Ctx) -> list[dict]:
    rows = []
    for name in ("MNQ", "MGC", "MCL", "M6E", "MES"):
        df = ctx.mnq_ext if name == "MNQ" else ctx.leg[INSTR_ARM[name]]
        tick = spec(name)["tick"]
        px = (df["close"] * tick)[df.index.strftime("%H:%M") == "16:00"]
        px = px.resample("1D").last().dropna()
        if len(px) < 3:
            continue
        entry = float(px.iloc[0])
        path = (px - entry) * spec(name)["point_value"] + CASH
        rows.append({"instrument": name, "start": str(px.index[0].date()), "end": str(px.index[-1].date()),
                     "entry": entry, "exit": float(px.iloc[-1]),
                     "pnl_1lot": float((px.iloc[-1] - entry) * spec(name)["point_value"]),
                     "return_pct_1lot_on_50k": float(100.0 * (px.iloc[-1] - entry) * spec(name)["point_value"] / CASH),
                     "max_dd_pct_1lot_on_50k": float(100.0 * (path / path.cummax() - 1.0).min())})
    return rows


# --------------------------------------------------------------------------- #
# old -> new diffs
# --------------------------------------------------------------------------- #
def diff_trades(d: Path, arms: list[str]) -> pd.DataFrame:
    old = pd.read_csv(OLD / "trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    new = pd.read_csv(d / "trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    cmap = case_map(arms)
    rev = {v: k for k, v in cmap.items()}
    rows = []
    for new_case, old_case in cmap.items():
        o = old[old["case"] == old_case].copy()
        n = new[new["case"] == new_case].copy()
        if len(o) == 0 and len(n) == 0:
            continue
        key = lambda df: df.apply(lambda r: f"{r['kind']}|{r['signal_dt']}|{r['entry_dt']}", axis=1) \
            if len(df) else pd.Series(dtype=str)
        o["k"] = key(o)
        n["k"] = key(n)
        om = o.set_index("k", drop=False)
        nm = n.set_index("k", drop=False)
        for k in sorted(set(om.index) | set(nm.index)):
            ro = om.loc[k] if k in om.index else None
            rn = nm.loc[k] if k in nm.index else None
            if ro is not None and rn is not None:
                changed = (abs(float(ro["net"]) - float(rn["net"])) > 0.01
                           or str(ro["reason"]) != str(rn["reason"])
                           or str(ro["exit_dt"]) != str(rn["exit_dt"]))
                cat = "CHANGED" if changed else "UNCHANGED"
            elif ro is not None:
                cat = "REMOVED"
            else:
                cat = "ADDED"
            rows.append({
                "arm": new_case.split("_")[0], "case_new": new_case, "case_old": old_case,
                "kind": (rn if rn is not None else ro)["kind"], "key": k, "change": cat,
                "old_exit_dt": None if ro is None else ro["exit_dt"],
                "new_exit_dt": None if rn is None else rn["exit_dt"],
                "old_reason": None if ro is None else ro["reason"],
                "new_reason": None if rn is None else rn["reason"],
                "old_size": None if ro is None else int(ro["size"]),
                "new_size": None if rn is None else int(rn["size"]),
                "old_net": None if ro is None else float(ro["net"]),
                "new_net": None if rn is None else float(rn["net"]),
                "net_delta": (None if (ro is None or rn is None) else float(rn["net"]) - float(ro["net"])),
            })
    return pd.DataFrame(rows)


def diff_daily(d: Path, arms: list[str]) -> pd.DataFrame:
    old = pd.read_csv(OLD / "daily.csv", parse_dates=["dt"])
    new = pd.read_csv(d / "daily.csv", parse_dates=["dt"])
    cmap = case_map(arms)
    rows = []
    for new_case, old_case in cmap.items():
        o = old[old["case"] == old_case].set_index("dt")["equity"]
        n = new[new["case"] == new_case].set_index("dt")["equity"]
        if len(o) == 0 and len(n) == 0:
            continue
        idx = o.index.intersection(n.index)
        diff = (n.reindex(idx) - o.reindex(idx)).abs()
        rows.append({
            "arm": new_case.split("_")[0], "case_new": new_case, "case_old": old_case,
            "days_old": int(len(o)), "days_new": int(len(n)),
            "max_abs_diff": float(diff.max()) if len(diff) else float("nan"),
            "n_days_gt_0.01": int((diff > 0.01).sum()),
            "first_diff_date": str(diff[diff > 0.01].index[0].date()) if (diff > 0.01).any() else None,
            "last_diff_date": str(diff[diff > 0.01].index[-1].date()) if (diff > 0.01).any() else None,
            "ending_old": float(o.iloc[-1]) if len(o) else None,
            "ending_new": float(n.iloc[-1]) if len(n) else None,
        })
    return pd.DataFrame(rows)


def diff_metrics(d: Path, arms: list[str]) -> pd.DataFrame:
    old = pd.read_csv(OLD / "summary.csv")
    new = pd.read_csv(d / "summary.csv")
    cmap = {f"{a}_paired_b0": f"{a}_paired_b0" for a in arms}
    cmap.update({f"{a}_diag_leg_base": f"{a}_diag_leg" for a in arms})
    cmap.update({f"{a}_shared_base": f"{a}_shared" for a in arms})
    rows = []
    for new_case, old_case in cmap.items():
        arm = new_case.split("_")[0]
        o = old[(old["arm"] == arm) & (old["account"] == old_case.split("_", 1)[1])]
        n = new[(new["arm"] == arm) & (new["account"] == new_case.split("_", 1)[1])]
        if len(o) == 0 or len(n) == 0:
            continue
        o = o.iloc[0]; n = n.iloc[0]
        rows.append({
            "arm": arm, "account": old_case.split("_", 1)[1],
            "cagr_old": float(o["cagr_pct"]), "cagr_new": float(n["cagr_pct"]),
            "cagr_delta_pp": float(n["cagr_pct"]) - float(o["cagr_pct"]),
            "dd_old": float(o["max_dd_pct"]), "dd_new": float(n["max_dd_pct"]),
            "dd_delta_pp": float(n["max_dd_pct"]) - float(o["max_dd_pct"]),
            "sharpe_old": float(o["sharpe"]), "sharpe_new": float(n["sharpe"]),
            "sharpe_delta": float(n["sharpe"]) - float(o["sharpe"]),
            "ending_old": float(o["ending_equity"]), "ending_new": float(n["ending_equity"]),
            "ending_delta": float(n["ending_equity"]) - float(o["ending_equity"]),
            "mtm_dd_old": float(o.get("mtm_max_dd_pct", float("nan"))),
            "mtm_dd_new": float(n.get("mtm_max_dd_pct", float("nan"))),
            "leg_net_old": float(o.get("leg_net", 0.0)), "leg_net_new": float(n.get("leg_net", 0.0)),
            "leg_trades_old": int(o.get("leg_trades", 0)), "leg_trades_new": int(n.get("leg_trades", 0)),
        })
    return pd.DataFrame(rows)


def diff_verdicts(d: Path) -> pd.DataFrame:
    rows = []
    old_path = OLD / "verdicts.json"
    new_path = d / "verdicts.json"
    old = {r["arm"]: r for r in json.loads(old_path.read_text())} if old_path.exists() else {}
    new = {r["arm"]: r for r in json.loads(new_path.read_text())} if new_path.exists() else {}
    for arm in sorted(set(old) | set(new)):
        o, n = old.get(arm, {}), new.get(arm, {})
        rows.append({
            "arm": arm,
            "exec_old": o.get("exec_status"), "exec_new": n.get("exec_status"),
            "verdict_old": o.get("verdict"), "verdict_new": n.get("verdict"),
            "changed": bool(o.get("verdict") != n.get("verdict") or o.get("exec_status") != n.get("exec_status")),
            "leg_net_old": o.get("shared_leg_net"), "leg_net_new": n.get("shared_leg_net"),
            "cagr_delta_old": o.get("cagr_delta_pp"), "cagr_delta_new": n.get("cagr_delta_pp"),
            "reasons_new": n.get("reasons"),
        })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# report metrics
# --------------------------------------------------------------------------- #
def augment_recon(d: Path, ctx: "matrix.Ctx") -> dict:
    """Add the independent daily reconstruction error to reconciliation.json."""
    recon = json.loads((d / "reconciliation.json").read_text())
    trades = pd.read_csv(d / "trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    daily = pd.read_csv(d / "daily.csv", parse_dates=["dt"])
    for arm, br in recon.items():
        t = trades[trades["case"] == f"{arm}_shared_base"]
        dl = daily[daily["case"] == f"{arm}_shared_base"].set_index("dt")["equity"]
        if len(t) == 0 or len(dl) == 0:
            continue
        closes = _close_series(ctx, arm)
        br["daily_reconstruction"] = attrib.daily_reconstruction(t, dl, closes, [])
        br["horizon"] = "full_window"
    common.json_write(d / "reconciliation.json", recon)
    return recon


def _close_series(ctx: "matrix.Ctx", arm: str) -> dict[str, pd.Series]:
    out: dict[str, pd.Series] = {}
    mnq = ctx.mnq_for(arm)
    t = spec("MNQ")["tick"]
    out["MNQ"] = (mnq["close"] * t)[mnq.index.strftime("%H:%M") == "16:00"]
    cfg = FROZEN["arms"][arm]
    if cfg["group"] != "C":
        leg = ctx.leg[arm]
        tl = spec(cfg["instrument"])["tick"]
        out[cfg["instrument"]] = (leg["close"] * tl)[leg.index.strftime("%H:%M") == "16:00"]
    return out


def report_metrics(d: Path, ctx: matrix.Ctx, verdicts: list[dict]) -> dict:
    recon = json.loads((d / "reconciliation.json").read_text())
    freq = pd.read_csv(d / "freq.csv")
    instart = pd.read_csv(d / "instart.csv")
    mount = pd.read_csv(d / "mount_control.csv")
    control = pd.read_csv(d / "control_1545.csv") if (d / "control_1545.csv").exists() else pd.DataFrame()
    stress = pd.read_csv(d / "stress.csv")
    alt = pd.read_csv(d / "stress_alt_b0.csv") if (d / "stress_alt_b0.csv").exists() else pd.DataFrame()
    anomalies = json.loads((d / "data_anomalies.json").read_text())
    out: dict = {"arms": {}, "coverage": {}, "warnings": []}

    window_start = pd.Timestamp("2020-04-27")
    window_end = pd.Timestamp("2025-12-31")
    down = ctx.regime[(ctx.regime < 0)]
    down_win = down[(down.index >= window_start) & (down.index <= window_end)]
    out["down_days_by_year"] = {int(y): int(n) for y, n in down_win.groupby(down_win.index.year).size().items()}
    out["down_days_total_window"] = int(len(down_win))
    out["down_days_note"] = "restricted to the actual 2020-04-27..2025-12-31 window; pre-window warmup excluded"
    for arm in ("A1", "A2", "A3", "A4", "B1"):
        elig = datagate.eligible_sessions(FROZEN["arms"][arm]["instrument"])
        elig = elig[(elig >= window_start) & (elig <= window_end)]
        down_e = down_win.index.intersection(elig)
        out.setdefault("arm_opportunity_ceiling", {})[arm] = {
            "eligible_days": int(len(elig)),
            "eligible_down_days": int(len(down_e)),
            "down_days_2022": int((down_e.year == 2022).sum()),
            "eligible_after_roll_gate_2022": int((elig.year == 2022).sum()),
        }

    fr = {r["arm"]: r for r in freq.to_dict("records")}
    ins = {r["arm"]: r for r in instart.to_dict("records")}
    for v in verdicts:
        arm = v["arm"]
        br = recon[arm]
        delta = br["delta_equity"]
        resize = br["b0_realized_change"]
        out["arms"][arm] = {
            "role": v["role"], "verdict": v["verdict"], "exec_status": v["exec_status"],
            "window": v["window"], "start": v.get("start"),
            "new_leg_trades_shared": v["shared_leg_trades"], "new_leg_net_shared": v["shared_leg_net"],
            "new_leg_trades_diag": v["diagnostic_leg_trades"], "new_leg_net_diag": v["diagnostic_leg_net"],
            "increment_per_year": fr.get(arm, {}).get("increment_per_year"),
            "total_per_year": fr.get(arm, {}).get("total_per_year"),
            "total_closed": fr.get(arm, {}).get("total_closed"),
            "eligible_ceiling_per_year": fr.get(arm, {}).get("eligible_ceiling_per_year"),
            "gap_to_150_per_year": fr.get(arm, {}).get("gap_to_150_per_year"),
            "zero_increment_weeks": fr.get(arm, {}).get("zero_increment_weeks"),
            "longest_wait_eligible_days": fr.get(arm, {}).get("longest_wait_eligible_days"),
            "b0_cagr_pct": v["b0_cagr_pct"], "shared_cagr_pct": v["shared_cagr_pct"],
            "cagr_delta_pp": v["shared_cagr_pct"] - v["b0_cagr_pct"],
            "b0_sharpe": v["b0_sharpe"], "shared_sharpe": v["shared_sharpe"],
            "b0_dd_pct": v["b0_dd_pct"], "shared_dd_pct": v["shared_dd_pct"],
            "mtm_dd_shared_pct": v.get("mtm_dd_shared_pct"), "mtm_dd_b0_pct": v.get("mtm_dd_b0_pct"),
            "delta_equity": delta, "new_leg_net": br["new_leg_net"], "b0_resize_effect": resize,
            "resize_share_of_delta": (resize / delta) if delta else float("nan"),
            "bridge_residual": br["residual"],
            "daily_recon_max_error": br["daily_reconstruction"]["max_daily_error"],
            "risk_planned_over_pct": v.get("risk_planned_over_pct"),
            "risk_actual_over_pct": v.get("risk_actual_over_pct"),
            "risk_actual_max_pct": v.get("risk_actual_max_pct"),
            "data_issues": v.get("data_issues"),
            "instart": ins.get(arm),
            "vision_gap": {
                "increment_per_year_vs_150_250": fr.get(arm, {}).get("increment_per_year"),
                "total_per_year": fr.get(arm, {}).get("total_per_year"),
                "cagr_vs_45pp": v["shared_cagr_pct"] - 45.0,
                "dd_abs_vs_22pp": abs(v["shared_dd_pct"]) - 22.0,
                "sharpe_vs_1_90": v["shared_sharpe"] - 1.90,
            },
        }
    out["mount_control"] = mount.to_dict("records")
    out["control_1545"] = control.to_dict("records") if len(control) else []
    out["stress_alt_b0"] = alt.to_dict("records") if len(alt) else []
    out["stress_cagr_delta"] = {}
    for _, r in stress[stress["account"] == "shared"].iterrows():
        out["stress_cagr_delta"].setdefault(r["arm"], {})[r["scenario"]] = float(r["cagr_delta_vs_base_b0_pp"])
    out["coverage"] = {r["instrument"]: {k: r[k] for k in (
        "sessions_in_window", "sessions_complete_26", "sessions_missing_entirely",
        "sessions_incomplete", "eligible_sessions", "eligible_after_roll_gate",
        "roll_excluded_sessions", "invalid_ohlc_rows")} for r in anomalies["instruments"]}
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
    pd.DataFrame(benchmarks(ctx)).to_csv(d / "benchmarks.csv", index=False)
    arms = [a for a in ("A1", "A2", "A3", "A4", "B1", "C1") if (d / "trades.csv").exists()]
    verdicts = json.loads((d / "verdicts.json").read_text()) if (d / "verdicts.json").exists() else []
    if not verdicts:
        v = pd.read_csv(d / "verdicts.csv")
        verdicts = [{k: (ast.literal_eval(val) if isinstance(val, str) and val[:1] in "[{(" else val)
                     for k, val in r.items()} for _, r in v.iterrows()]
    common.json_write(d / "verdicts.json", verdicts)
    augment_recon(d, ctx)
    dt = diff_trades(d, arms); dt.to_csv(d / "diff_trades.csv", index=False)
    dd = diff_daily(d, arms); dd.to_csv(d / "diff_daily.csv", index=False)
    dm = diff_metrics(d, arms); dm.to_csv(d / "diff_metrics.csv", index=False)
    dv = diff_verdicts(d); dv.to_csv(d / "diff_verdicts.csv", index=False)
    rm = report_metrics(d, ctx, verdicts)
    lines = []
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json") \
                and "logs" not in p.parts and "failures" not in p.parts:
            lines.append(f"{common.sha256_file(p)}  {p.relative_to(d)}")
    (d / "checksums.sha256").write_text("\n".join(lines) + "\n")
    print(json.dumps({"diff_trades_changed": int((dt["change"] != "UNCHANGED").sum()),
                      "diff_daily_max": float(dd["max_abs_diff"].max()) if len(dd) else None,
                      "verdict_changes": int(dv["changed"].sum()) if len(dv) else 0,
                      "arms": list(rm["arms"])}, indent=2, ensure_ascii=False)[:3000])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_r11")
