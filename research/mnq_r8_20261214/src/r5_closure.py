"""R5 closure statistics: B0-original state groups, 35 comparisons, buffers, USD ex-best year."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, mnq_baseline as B, r5_states
from common import CACHE_ROOT

RUN = "round1_20261214_r2"; OUT = "postprocess_corrected"
TICK = 0.25; PV = 2.0; COMM = 1.25


def _resolve(arg):
    p = Path(arg)
    return p if p.is_absolute() else CACHE_ROOT / arg


def comparison(base, acc, b0_end, acc_end):
    b = base.copy(); a = acc.copy()
    b["key"] = pd.to_datetime(b["signal_dt"]).astype(str)
    a["key"] = pd.to_datetime(a["signal_dt"]).astype(str)
    bm = {r.key: r for r in b.itertuples()}; am = {r.key: r for r in a.itertuples()}
    direct = feedback = skip = 0.0
    for k, br in bm.items():
        ar = am.get(k)
        if ar is None: skip += -float(br.net); continue
        orig = int(ar.orig_qty); apl = float(ar.net) / int(ar.size); bpl = float(br.net) / int(br.size)
        direct += (int(ar.size) - orig) * apl
        feedback += (orig - int(br.size)) * apl
    extra = sum(float(ar.net) for k, ar in am.items() if k not in bm)
    delta = float(acc_end - b0_end)
    return {"end_diff": delta, "direct_reduction": direct, "net_feedback": feedback,
            "skipped": skip, "extra": extra, "residual": delta - (direct + feedback + skip + extra)}


def group_metrics(df):
    if not len(df):
        return {"n": 0}
    per_lot = df["net"] / df["size"]
    realized = np.maximum(0.0, -df["net"]) / df["signal_equity"]
    post = ((df["entry"] - df["stop"] + TICK * 1.0) * PV + 2 * COMM) * df["size"] / df["signal_equity"]
    return {"n": int(len(df)), "per_lot_mean": float(per_lot.mean()),
            "net_equity_mean_pct": float((df["net"] / df["signal_equity"]).mean() * 100),
            "planned_risk_mean_pct": float(df["planned_risk_pct"].mean() * 100),
            "post_fill_stop_risk_mean_pct": float(post.mean() * 100),
            "realized_loss_mean_pct": float(realized.mean() * 100),
            "gt3_loss_rate_pct": float((df["net"] / df["signal_equity"] < -0.03).mean() * 100),
            "stop_rate_pct": float((df["reason"] == "STOP").mean() * 100)}


def annual_net(trades):
    y = pd.to_datetime(trades["exit_dt"]).dt.year
    return {int(k): float(v) for k, v in trades.groupby(y)["net"].sum().items()}


def episodes(eq):
    d = eq.dropna(); pv = -np.inf; pd_ = None; e = None; out = []
    for dt, v in d.items():
        if v > pv:
            if e is not None: e["recovery"] = dt; out.append(e); e = None
            pv = float(v); pd_ = dt
        else:
            if e is None: e = {"peak": pd_, "trough": dt, "pv": pv, "tv": float(v)}
            elif v < e["tv"]: e["trough"] = dt; e["tv"] = float(v)
    if e is not None: e["recovery"] = None; out.append(e)
    for x in out: x["dd_pct"] = float((x["tv"] / x["pv"] - 1) * 100)
    return out


def interval(eq, peak, trough):
    if peak in eq.index and trough in eq.index:
        return float((eq.loc[trough] / eq.loc[peak] - 1) * 100)
    return np.nan


def main(run_id=RUN):
    run = _resolve(run_id); out = run / OUT; out.mkdir(parents=True, exist_ok=True)
    s = json.loads((run / "summary.json").read_text())
    acc = pd.read_csv(run / "accounts_all.csv")
    states = pd.read_csv(run / "states.csv", parse_dates=["day"]).set_index("day")
    raw = B.raw_bars()
    b0 = pd.read_csv(run / "B0__base_trades.csv")
    b0["key"] = pd.to_datetime(b0["signal_dt"]).astype(str)
    # -------- B0-original state grouping (not post-reduction risk) --------
    def flags_for(name):
        if name in ("V", "D"): return states[name]
        if name.startswith("VD"): return states["VD"]
        return None
    groups = {}
    for name in ("V", "D", "VD", "I", "VD_ORB", "VD_B"):
        mods = ("ORB",) if name == "VD_ORB" else ("B",) if name == "VD_B" else ("B", "ORB")
        sub = b0[b0["sleeve"].isin(mods)].copy()
        if name == "I":
            on = sub["signal_dt"].map(lambda x: (lambda e: e is not None and e <= 1/3)(r5_states.path_efficiency(raw, pd.Timestamp(x))))
        else:
            f = flags_for(name)
            on = sub["signal_dt"].map(lambda x: bool(f.loc[pd.Timestamp(x).normalize()]))
        rows = {}
        for lab, mask in (("selected", on.astype(bool)), ("unselected", ~on.astype(bool))):
            g = sub[mask]; rows[lab] = group_metrics(g)
            rows[lab]["by_module"] = {m: group_metrics(g[g["sleeve"] == m]) for m in mods}
        # intervention-side metrics separately (from arm base trades)
        arm = pd.read_csv(run / f"{name}__base_trades.csv")
        arm = arm[arm["sleeve"].isin(mods)]
        rows["intervention"] = {"trades": int(len(arm)),
                                "per_lot_mean": float((arm["net"] / arm["size"]).mean()) if len(arm) else np.nan,
                                "planned_risk_mean_pct": float(arm["planned_risk_pct"].mean() * 100) if len(arm) else np.nan,
                                "post_fill_stop_risk_mean_pct": float((((arm["entry"] - arm["stop"] + TICK) * PV + 2 * COMM) * arm["size"] / arm["signal_equity"]).mean() * 100) if len(arm) else np.nan,
                                "gt3_loss_rate_pct": float((arm["net"] / arm["signal_equity"] < -0.03).mean() * 100) if len(arm) else np.nan}
        groups[name] = rows
    common.json_write(out / "b0_state_groups.json", groups)
    # -------- 35 comparisons incl ORB_C3 --------
    comps = []
    for name in ("ORB_C3", "V", "D", "VD", "I", "VD_ORB", "VD_B"):
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            b = pd.read_csv(run / f"B0__{scen}_trades.csv"); a = pd.read_csv(run / f"{name}__{scen}_trades.csv")
            bd = pd.read_csv(run / f"B0__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            ad = pd.read_csv(run / f"{name}__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            r = comparison(b, a, float(bd.iloc[-1]), float(ad.iloc[-1]))
            r.update({"account": f"{name}__{scen}", "strategy": name, "scenario": scen}); comps.append(r)
    comp = pd.DataFrame(comps); comp.to_csv(out / "comparisons35.csv", index=False)
    # -------- buffers same-scenario B0 peak/trough --------
    brows = []
    for r in acc.itertuples():
        b = pd.read_csv(run / f"B0__{r.scenario}_daily.csv", index_col=0, parse_dates=True)["equity"]
        a = pd.read_csv(run / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        eps = episodes(b); e = min(eps, key=lambda x: x["dd_pct"])
        p, t = e["peak"], e["trough"]
        br = interval(b, p, t); ar = interval(a, p, t)
        own = min(episodes(a), key=lambda x: x["dd_pct"])
        brows.append({"account": r.account, "scenario": r.scenario, "b0_peak": str(p.date()), "b0_trough": str(t.date()),
                      "b0_return_pct": br, "account_return_pct": ar, "buffer_pct": ar - br,
                      "own_peak": str(own["peak"].date()), "own_trough": str(own["trough"].date()),
                      "own_dd_pct": own["dd_pct"]})
    buf = pd.DataFrame(brows); buf.to_csv(out / "buffers.csv", index=False)
    # -------- ex-best year in USD net-P&L difference --------
    ex = []
    for r in acc.itertuples():
        if r.strategy == "B0": continue
        b = annual_net(pd.read_csv(run / f"B0__{r.scenario}_trades.csv"))
        a = annual_net(pd.read_csv(run / f"{r.account}_trades.csv"))
        delta = {y: a.get(y, 0.0) - b.get(y, 0.0) for y in sorted(set(a) | set(b))}
        best = max(delta, key=lambda y: delta[y]) if delta else None
        ex.append({"account": r.account, "best_year": best,
                   "ex_best_year_sum_usd": float(sum(v for y, v in delta.items() if y != best)),
                   "delta_by_year_usd": json.dumps({str(k): v for k, v in delta.items()})})
    pd.DataFrame(ex).to_csv(out / "exbest_year_usd.csv", index=False)
    # -------- independent all-trade ledger checks --------
    checks = []
    b0map = b0.set_index("key")
    for r in acc.itertuples():
        tr = pd.read_csv(run / f"{r.account}_trades.csv")
        if not len(tr): continue
        tr["key"] = pd.to_datetime(tr["signal_dt"]).astype(str)
        rec = (tr["exit"] - tr["entry"]) * PV * tr["size"] - tr["entry_fee"] - tr["exit_fee"]
        max_net = float(np.max(np.abs(rec - tr["net"]))) if len(tr) else np.nan
        common_keys = set(tr["key"]) & set(b0map.index)
        tbad = sum(pd.Timestamp(tr.set_index("key").loc[k, "entry_dt"]) != pd.Timestamp(b0map.loc[k, "entry_dt"])
                   for k in common_keys)
        checks.append({"account": r.account, "trades": len(tr), "net_max_abs": max_net,
                       "entry_time_mismatch": int(tbad),
                       "fee_min": float((tr["entry_fee"] + tr["exit_fee"]).min()),
                       "fee_gt_expected": int((tr["entry_fee"] + tr["exit_fee"] >
                                               tr["size"] * (5.0 if r.scenario == "double" else 2.5) + 0.01).sum())})
    chk = pd.DataFrame(checks); chk.to_csv(out / "ledger_checks.csv", index=False)
    summary = {"run_id": run_id, "state_groups": groups, "comparisons": int(len(comp)),
               "buffers": int(len(buf)), "exbest": int(len(ex)), "ledger_rows": int(len(chk)),
               "max_net_error": float(chk["net_max_abs"].max()), "time_mismatch": int(chk["entry_time_mismatch"].sum()),
               "fee_gt_expected": int(chk["fee_gt_expected"].sum()),
               "vd_selected": groups["VD"]["selected"], "vd_unselected": groups["VD"]["unselected"],
               "vd_b_coverage": f"{groups['VD_B']['selected']['n']}/{groups['VD_B']['selected']['n']+groups['VD_B']['unselected']['n']}"}
    common.json_write(out / "closure_summary.json", summary)
    files = {}
    for p in sorted(out.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify_closure.json"):
            files[str(p.relative_to(out))] = common.sha256_file(p)
    (out / "checksums.sha256").write_text("\n".join(f"{h}  {f}" for f, h in files.items()) + "\n")
    print(json.dumps({"vd_sel": groups["VD"]["selected"], "vd_unsel": groups["VD"]["unselected"],
                      "vd_b": summary["vd_b_coverage"], "comparisons": len(comp),
                      "ledger_max": summary["max_net_error"]}, indent=2, ensure_ascii=False)[:5000])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else RUN)
