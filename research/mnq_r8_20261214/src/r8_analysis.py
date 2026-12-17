"""R8 fixed analysis: corrected DD sign, CAGR-based defense, restarts, rolling, delay."""
from __future__ import annotations
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
import common
from common import CACHE_ROOT
import r7_run

BOOT_SEED = 20261214


def dd_pct(e):
    e = np.asarray(e, float); return float((e / np.maximum.accumulate(e) - 1).min() * 100)


def dd_improve_pp(strategy_dd, base_dd):
    """Negative drawdowns: improvement = abs(base) - abs(strategy) = strategy_dd - base_dd."""
    return float(strategy_dd - base_dd)


def defense_ok(cagr_diff_pp, dd_improve_pp, arith_diff_pp=None):
    """R3 defense gate: CAGR diff >= -2pp AND DD improvement >= 3pp. Arithmetic annualized
    difference is diagnostic only and must not substitute for CAGR."""
    return bool(cagr_diff_pp >= -2.0 and dd_improve_pp >= 3.0)


def metrics_from_eq(e):
    r = e.pct_change().dropna()
    return {"return_pct": float((e.iloc[-1] / e.iloc[0] - 1) * 100),
            "dd_pct": float((e / e.cummax() - 1).min() * 100),
            "sharpe": float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else np.nan}


def rolling_stats(e, w, base):
    rows = []
    for i in range(w, len(e)):
        sub = e.iloc[i - w:i + 1]; bsub = base.iloc[i - w:i + 1]
        a = metrics_from_eq(sub); b = metrics_from_eq(bsub)
        rows.append({"end": e.index[i], "start_anchor": e.index[i - w],
                     "ret": a["return_pct"], "b0_ret": b["return_pct"],
                     "dd": a["dd_pct"], "b0_dd": b["dd_pct"],
                     "sharpe": a["sharpe"], "b0_sharpe": b["sharpe"]})
    df = pd.DataFrame(rows)
    df["dd_improve"] = df["dd"] - df["b0_dd"]          # abs(B0)-abs(strategy)
    df["ret_diff"] = df["ret"] - df["b0_ret"]
    df["sharpe_diff"] = df["sharpe"] - df["b0_sharpe"]
    df["both_improve"] = (df["ret_diff"] > 0) & (df["dd_improve"] > 0)
    return df


def restart_starts():
    """First real XNYS session of each year + original R0 start."""
    from datagate import full_sessions
    cal = pd.DatetimeIndex(full_sessions())
    out = [pd.Timestamp("2020-04-27")]
    for y in range(2021, 2027):
        c = cal[(cal.year == y) & (cal >= pd.Timestamp("2020-04-27"))]
        out.append(pd.Timestamp(c[0]))
    return out, cal


def prev_session(cal, s):
    p = cal[cal < s]
    return p[-1]


def main(run_id="round1_20261214_r4"):
    d = CACHE_ROOT / run_id; acc = pd.read_csv(d / "accounts_all.csv")
    eq = {a: pd.read_csv(d / f"{a}_daily.csv", index_col=0, parse_dates=True)["equity"] for a in ("B0", "HALF_FAIL", "ORB_C3")}
    # ---- rolling 252/504 ----
    rolls = []
    for a in ("HALF_FAIL", "ORB_C3"):
        for w in (252, 504):
            r = rolling_stats(eq[a], w, eq["B0"]); r["account"] = a; r["window"] = w
            rolls.append(r)
    R = pd.concat(rolls, ignore_index=True); R.to_csv(d / "rolling_windows.csv", index=False)
    rollsum = {}
    for (a, w), g in R.groupby(["account", "window"]):
        worst = g.loc[g["dd_improve"].idxmin()]
        rollsum[f"{a}__{w}"] = {
            "n_windows": len(g),
            "dd_reduce_rate": float((g["dd_improve"] > 0).mean()),
            "dd_zero_rate": float((g["dd_improve"] == 0).mean()),
            "both_improve_rate": float(g["both_improve"].mean()),
            "dd_improve_median": float(g["dd_improve"].median()),
            "dd_improve_q10": float(g["dd_improve"].quantile(0.1)),
            "dd_improve_q90": float(g["dd_improve"].quantile(0.9)),
            "ret_diff_median": float(g["ret_diff"].median()),
            "ret_diff_q10": float(g["ret_diff"].quantile(0.1)),
            "ret_diff_q90": float(g["ret_diff"].quantile(0.9)),
            "ret_diff_positive_rate": float((g["ret_diff"] > 0).mean()),
            "sharpe_diff_median": float(g["sharpe_diff"].median()),
            "sharpe_diff_q10": float(g["sharpe_diff"].quantile(0.1)),
            "sharpe_diff_q90": float(g["sharpe_diff"].quantile(0.9)),
            "sharpe_diff_positive_rate": float((g["sharpe_diff"] > 0).mean()),
            "worst_end": str(worst["end"].date()), "worst_start": str(worst["start_anchor"].date()),
            "worst_dd_improve_pp": float(worst["dd_improve"])}
    common.json_write(d / "rolling_summary.json", rollsum)
    # ---- restarts: real XNYS starts, previous-session 50k anchor ----
    starts, cal = restart_starts()
    rr = []
    for s in starts:
        prev = prev_session(cal, s)
        for name in ("B0", "HALF_FAIL", "ORB_C3"):
            fn = d / f"restart_{s.date()}_{name}_daily.csv"
            if not fn.exists(): continue
            d0 = pd.read_csv(fn, index_col=0, parse_dates=True)["equity"]
            d0 = d0[d0.index >= s]
            anchor = pd.concat([pd.Series([50000.0], index=[prev]), d0])
            m = metrics_from_eq(anchor)
            tr = pd.read_csv(d / f"restart_{s.date()}_{name}_trades.csv")
            tr = tr[pd.to_datetime(tr["entry_dt"]) >= s] if len(tr) else tr
            trig = int(tr["reason"].isin(["HALF_FAIL_PARTIAL"]).sum()) if name == "HALF_FAIL" else 0
            rr.append({"start": str(s.date()), "anchor": str(prev.date()), "account": name,
                       "return_pct": m["return_pct"], "dd_pct": m["dd_pct"], "sharpe": m["sharpe"],
                       "cagr_pct": float((anchor.iloc[-1] / 50000.0) ** (365.25 / (anchor.index[-1] - anchor.index[0]).days) - 1) * 100,
                       "days": len(anchor) - 1, "triggers": trig})
    RR = pd.DataFrame(rr)
    ev = []
    for s, g in RR.groupby("start"):
        b = g.set_index("account")
        h = b.loc["HALF_FAIL"]; b0 = b.loc["B0"]; o = b.loc["ORB_C3"]
        ev.append({"start": s, "anchor": h.anchor, "B0_cagr": b0.cagr_pct, "HALF_cagr": h.cagr_pct, "ORB_C3_cagr": o.cagr_pct,
                   "B0_dd": b0.dd_pct, "HALF_dd": h.dd_pct, "ORB_C3_dd": o.dd_pct,
                   "HALF_dd_improve_pp": dd_improve_pp(h.dd_pct, b0.dd_pct),
                   "HALF_cagr_diff_pp": h.cagr_pct - b0.cagr_pct,
                   "HALF_triggers": int(h.triggers), "HALF_return_pct": h.return_pct,
                   "B0_return_pct": b0.return_pct, "ORB_C3_return_pct": o.return_pct})
    EV = pd.DataFrame(ev); EV.to_csv(d / "restarts_eval.csv", index=False); RR.to_csv(d / "restarts.csv", index=False)
    enough = EV[EV["HALF_triggers"] >= 30]
    # ---- annual metrics incl first-day return of each year ----
    ann = []
    for y, idx in eq["B0"].groupby(eq["B0"].index.year).groups.items():
        for a in ("B0", "HALF_FAIL", "ORB_C3"):
            e = eq[a].loc[idx]
            prior = eq[a].loc[:e.index[0]]
            anchor = float(prior.iloc[-2]) if len(prior) >= 2 else 50000.0
            r = pd.concat([pd.Series([anchor]), e.reset_index(drop=True)]).pct_change().dropna()
            block = pd.concat([pd.Series([anchor]), e.reset_index(drop=True)])
            ann.append({"year": int(y), "account": a, "return_pct": float((e.iloc[-1] / anchor - 1) * 100),
                        "dd_pct": float((block / block.cummax() - 1).min() * 100),
                        "sharpe": float(r.mean() / r.std() * np.sqrt(252)) if r.std() > 0 else np.nan,
                        "worst5_mean_pct": float(r.nsmallest(max(1, int(len(r) * 0.05))).mean() * 100),
                        "days": len(e)})
    pd.DataFrame(ann).to_csv(d / "annual_metrics.csv", index=False)
    # ---- static removal of same 5 worst B0 days ----
    rb = eq["B0"].pct_change(); worst_days = rb.nsmallest(5).index
    sens = []
    for a in ("B0", "HALF_FAIL", "ORB_C3"):
        r = eq[a].pct_change().drop(worst_days); e = pd.concat([pd.Series([1.0]), (1 + r).reset_index(drop=True)]).cumprod()
        sens.append({"account": a, **metrics_from_eq(e), "removed_days": "|".join(str(x.date()) for x in worst_days)})
    pd.DataFrame(sens).to_csv(d / "worst5_removed.csv", index=False)
    # ---- top3 non-overlapping per account, same intervals for all three ----
    tops = []; cross = []
    for a in ("B0", "HALF_FAIL", "ORB_C3"):
        e = eq[a]; p = e.cummax(); ddser = e / p - 1; used = []
        for _ in range(3):
            d2 = ddser.copy(); d2.loc[used] = 0
            t = d2.idxmin(); pk = e.loc[:t].idxmax()
            if t <= pk: break
            rec = e.loc[t:][e.loc[t:] >= e.loc[pk]]
            end_ep = rec.index[0] if len(rec) else e.index[-1]
            row = {"account": a, "peak": str(pk.date()), "trough": str(t.date()), "dd_pct": float(d2.loc[t] * 100),
                   "recovered": bool(len(rec)), "recovery_date": str(rec.index[0].date()) if len(rec) else ""}
            tops.append(row)
            cr = {"interval_owner": a, "peak": row["peak"], "trough": row["trough"], "owner_dd_pct": row["dd_pct"]}
            for b in ("B0", "HALF_FAIL", "ORB_C3"):
                q = eq[b]; cr[f"{b}_ret_pct"] = float((q.loc[t] / q.loc[pk] - 1) * 100) if pk in q.index and t in q.index else np.nan
            cross.append(cr)
            used.extend(e.index[(e.index >= pk) & (e.index <= end_ep)])
    pd.DataFrame(tops).to_csv(d / "top3_drawdowns.csv", index=False)
    pd.DataFrame(cross).to_csv(d / "top3_cross.csv", index=False)
    # ---- trigger-date direct increment, original PnL ----
    b0t = pd.read_csv(d / "B0_trades.csv"); ht = pd.read_csv(d / "HALF_FAIL_trades.csv")
    sd = r7_run.signal_directs({"trades": b0t}, {"trades": ht})
    part = ht[ht["reason"] == "HALF_FAIL_PARTIAL"].copy()
    part["key"] = pd.to_datetime(part["signal_dt"]).astype(str)
    pkey = part.set_index("key")
    bkey = b0t.assign(key=pd.to_datetime(b0t["signal_dt"]).astype(str)).set_index("key")
    sd["key"] = sd["key"].astype(str)
    sd = sd[sd["triggered"]].copy()
    sd["trigger_year"] = [int(pd.Timestamp(pkey.loc[k, "fail_bar2"] if "fail_bar2" in pkey.columns else pkey.loc[k, "signal_dt"]).year) if k in pkey.index else int(y) for k, y in zip(sd["key"], sd["exit_year"])]
    # trigger date from fail_bar2_label on signal day
    sd["trigger_year"] = [int(pd.Timestamp(sd.loc[i, "key"]).year) for i in sd.index]
    sd["b0_net"] = [float(bkey.loc[k, "net"]) if k in bkey.index else np.nan for k in sd["key"]]
    dy = sd.groupby("trigger_year").agg(triggers=("key", "count"), direct=("direct", "sum"),
                                        original_net=("b0_net", "sum")).reset_index()
    dy["direct_share_pct"] = dy["direct"] / dy["direct"].sum() * 100 if dy["direct"].sum() else np.nan
    dy.to_csv(d / "direct_by_year.csv", index=False)
    part[["signal_dt", "sleeve", "exit_dt", "exit", "size", "orig_qty", "net", "breakout_L", "fail_bar1_label", "fail_bar2_label"]].to_csv(d / "trigger_list.csv", index=False)
    # ---- HALF_DELAY misses and timing ----
    of = pd.read_csv(d / "HALF_FAIL_trades.csv"); dl = pd.read_csv(d / "HALF_DELAY_trades.csv")
    b0m = pd.read_csv(d / "B0_trades.csv"); b0m["key"] = pd.to_datetime(b0m["signal_dt"]).astype(str); b0m = b0m.set_index("key")
    ofl = of[of["reason"] == "HALF_FAIL_PARTIAL"].copy(); ofl["key"] = pd.to_datetime(ofl["signal_dt"]).astype(str); ofm = ofl.set_index("key")
    dpart = dl[dl["reason"] == "HALF_FAIL_PARTIAL"].copy(); dpart["key"] = pd.to_datetime(dpart["signal_dt"]).astype(str); dset = set(dpart["key"])
    misses = []
    for k, r in ofm.iterrows():
        if k in dset: continue
        sub = dl[pd.to_datetime(dl["signal_dt"]).astype(str) == k]
        reason = ";".join(sorted(set(sub["reason"].astype(str))))
        dec = str(r["fail_bar2_label"])
        cause = "too_late_for_delay" if dec >= "15:45" else ("stop_before_reduction" if "STOP" in reason else "other")
        misses.append({"signal_dt": k, "decision_label": dec, "b0_reason": str(b0m.loc[k, "reason"]) if k in b0m.index else "", "delay_reason": reason,
                       "delay_exit_dt": str(sub["exit_dt"].iloc[0]) if len(sub) else "", "cause": cause})
    DM = pd.DataFrame(misses); DM.to_csv(d / "delay_misses.csv", index=False)
    # ---- bootstrap: same indices, DD hdd-bdd / odd-bdd, CAGR defense, save arrays ----
    rets = {a: eq[a].pct_change().dropna().to_numpy() for a in ("B0", "HALF_FAIL", "ORB_C3")}
    N = len(rets["B0"]); full_days = (eq["B0"].index[-1] - eq["B0"].index[0]).days
    rng = np.random.RandomState(BOOT_SEED); boot = {}; arrays = {}
    for block in (5, 20, 60):
        nb = int(math.ceil(N / block)); idxs = [np.concatenate([[(s + k) % N for k in range(block)] for s in rng.randint(0, N, nb)])[:N] for _ in range(10000)]
        rows = []
        for idx in idxs:
            eB = np.concatenate([[1.0], np.cumprod(1 + rets["B0"][idx])])
            eH = np.concatenate([[1.0], np.cumprod(1 + rets["HALF_FAIL"][idx])])
            eO = np.concatenate([[1.0], np.cumprod(1 + rets["ORB_C3"][idx])])
            bdd = dd_pct(eB); hdd = dd_pct(eH); odd = dd_pct(eO)
            h_dd = dd_improve_pp(hdd, bdd); o_dd = dd_improve_pp(odd, bdd)
            b_cagr = (eB[-1] ** (365.25 / full_days) - 1) * 100; h_cagr = (eH[-1] ** (365.25 / full_days) - 1) * 100
            o_cagr = (eO[-1] ** (365.25 / full_days) - 1) * 100
            h_arith = rets["HALF_FAIL"][idx].mean() * 252 * 100 - rets["B0"][idx].mean() * 252 * 100
            o_arith = rets["ORB_C3"][idx].mean() * 252 * 100 - rets["B0"][idx].mean() * 252 * 100
            rows.append((h_dd, h_cagr - b_cagr, h_arith, o_dd, o_cagr - b_cagr, o_arith,
                         (eH[-1] > eB[-1]) and (hdd > bdd)))
        A = np.asarray(rows); arrays[f"block{block}"] = A
        boot[f"block{block}"] = {
            "n_boot": 10000, "n_returns": N, "seed": BOOT_SEED, "block": block, "full_days": full_days,
            "half_dd_improve_mean_pp": float(A[:, 0].mean()),
            "half_dd_improve_ci": [float(x) for x in np.percentile(A[:, 0], [2.5, 97.5])],
            "half_cagr_diff_mean_pp": float(A[:, 1].mean()),
            "half_cagr_diff_ci": [float(x) for x in np.percentile(A[:, 1], [2.5, 97.5])],
            "half_arith_diff_mean_pp": float(A[:, 2].mean()),
            "half_arith_diff_ci": [float(x) for x in np.percentile(A[:, 2], [2.5, 97.5])],
            "half_both_improve_rate": float(A[:, 6].mean()),
            "defense_rate": float(np.mean([defense_ok(c, d) for c, d in zip(A[:, 1], A[:, 0])])),
            "defense_rate_if_arith": float(np.mean([defense_ok(c, d) for c, d in zip(A[:, 2], A[:, 0])])),
            "orb_dd_improve_mean_pp": float(A[:, 3].mean()),
            "orb_cagr_diff_mean_pp": float(A[:, 4].mean()),
            "orb_arith_diff_mean_pp": float(A[:, 5].mean())}
    np.savez(d / "bootstrap_samples.npz", block5=arrays["block5"], block20=arrays["block20"], block60=arrays["block60"])
    point = {}
    for a in ("B0", "HALF_FAIL", "ORB_C3"):
        e = eq[a]; point[a] = {"return_pct": float((e.iloc[-1] / 50000.0 - 1) * 100),
                                "cagr_pct": float(acc[acc.account == a].cagr_pct.iloc[0]),
                                "dd_pct": float((e / e.cummax() - 1).min() * 100),
                                "sharpe": float(e.pct_change().mean() / e.pct_change().std() * np.sqrt(252))}
    boot["point"] = point; common.json_write(d / "bootstrap.json", boot)
    # ---- stopping checks ----
    stop = {"roll_252_reduce_rate": rollsum["HALF_FAIL__252"]["dd_reduce_rate"],
            "roll_504_reduce_rate": rollsum["HALF_FAIL__504"]["dd_reduce_rate"],
            "enough_restarts": int(len(enough)),
            "enough_restarts_majority_dd": bool((enough["HALF_dd_improve_pp"] > 0).mean() > 0.5) if len(enough) else False,
            "stress_dd_improve": dd_improve_pp(float(acc[acc.account == "HALF_STRESS"].max_dd_pct.iloc[0]), float(acc[acc.account == "B0_STRESS"].max_dd_pct.iloc[0])),
            "delay_dd_improve": dd_improve_pp(float(acc[acc.account == "HALF_DELAY"].max_dd_pct.iloc[0]), float(acc[acc.account == "B0"].max_dd_pct.iloc[0])),
            "cap3_dd_improve": dd_improve_pp(float(acc[acc.account == "HALF_CAP3"].max_dd_pct.iloc[0]), float(acc[acc.account == "B0_CAP3"].max_dd_pct.iloc[0])),
            "delay_misses": int(len(DM)), "delay_partial": int(len(dpart))}
    stop["all_pass"] = bool(stop["roll_252_reduce_rate"] > 0.5 and stop["roll_504_reduce_rate"] > 0.5
                            and stop["enough_restarts_majority_dd"] and stop["stress_dd_improve"] > 0
                            and stop["delay_dd_improve"] > 0)
    common.json_write(d / "stop_checks.json", stop)
    files = {}
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json", "manifest.json"): files[str(p.relative_to(d))] = common.sha256_file(p)
    (d / "checksums.sha256").write_text("\n".join(f"{h}  {f}" for f, h in files.items()) + "\n")
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": files})
    print(json.dumps({"roll": rollsum, "restarts": len(EV), "enough": len(enough), "stop": stop,
                      "boot": {k: (round(v["half_dd_improve_mean_pp"], 2), round(v["half_cagr_diff_mean_pp"], 2), round(v["half_arith_diff_mean_pp"], 2), round(v["defense_rate"], 3)) for k, v in boot.items() if k != "point"},
                      "delay_misses": len(DM)}, indent=2))


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214_r4")
