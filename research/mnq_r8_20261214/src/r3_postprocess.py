"""R3 authoritative post-processing from the final native ledgers (no strategy changes)."""
from __future__ import annotations
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, mnq_baseline as B
from common import CACHE_ROOT

ROLL = common.TRADES / "futures_intraday/mnq-v11/roll_schedule.csv"
OUTNAME = "postprocess"


def _load(run_dir: Path):
    acc = pd.read_csv(run_dir / "accounts_all.csv")
    trades = {}
    for k in acc["account"]:
        trades[k] = pd.read_csv(run_dir / f"trades_{k}.csv")
    daily = {k: pd.read_csv(run_dir / f"daily_{k}.csv", index_col=0, parse_dates=True)["equity"]
             for k in acc["account"]}
    return acc, trades, daily


def _key(df):
    d = df.copy()
    d["key"] = pd.to_datetime(d["signal_dt"]).astype(str) + "|" + d["sleeve"].astype(str)
    return d


def compare_ledgers(base: pd.DataFrame, arm: pd.DataFrame, base_end: float, arm_end: float) -> dict:
    b = _key(base); a = _key(arm)
    bm = {r.key: r for r in b.itertuples()}; am = {r.key: r for r in a.itertuples()}
    mods = {"B": {"exit": 0.0, "qty": 0.0, "skip": 0.0, "nets": []},
            "ORB": {"exit": 0.0, "qty": 0.0, "skip": 0.0, "nets": []}}
    for k, br in bm.items():
        m = str(br.sleeve); ar = am.get(k)
        if ar is None:
            mods[m]["skip"] += -float(br.net); continue
        bpl = float(br.net) / int(br.size); apl = float(ar.net) / int(ar.size)
        mods[m]["exit"] += int(br.size) * (apl - bpl)
        mods[m]["qty"] += (int(ar.size) - int(br.size)) * apl
    skipped = sum(v["skip"] for v in mods.values()); extra = 0.0
    for k, ar in am.items():
        if k not in bm: extra += float(ar.net)
    delta = float(arm_end - base_end)
    exit_eff = sum(v["exit"] for v in mods.values()); qty_eff = sum(v["qty"] for v in mods.values())
    resid = delta - (exit_eff + qty_eff + skipped + extra)
    direct = [n for v in mods.values() for n in v["nets"]]
    return {"end_delta": delta, "exit_effect": exit_eff, "qty_effect": qty_eff,
            "skipped": skipped, "extra": extra, "residual": resid,
            "per_module": {m: {k: v for k, v in d.items() if k != "nets"} for m, d in mods.items()}}


def direct_effects(base: pd.DataFrame, arm: pd.DataFrame) -> list[dict]:
    b = _key(base); a = _key(arm); am = {r.key: r for r in a.itertuples()}
    out = []
    for br in b.itertuples():
        ar = am.get(br.key)
        if ar is None: continue
        bpl = float(br.net) / int(br.size); apl = float(ar.net) / int(ar.size)
        out.append({"signal_dt": str(br.signal_dt), "sleeve": br.sleeve,
                    "base_size": int(br.size), "arm_size": int(ar.size),
                    "base_net": float(br.net), "arm_net": float(ar.net),
                    "base_per_lot": bpl, "arm_per_lot": apl,
                    "direct_exit_effect": int(br.size) * (apl - bpl),
                    "qty_effect": (int(ar.size) - int(br.size)) * apl,
                    "skip": 0.0})
    return out


def dd_interval(eq: pd.Series) -> dict:
    e = eq.dropna(); peak = e.cummax(); dd = e / peak - 1.0
    trough = dd.idxmin(); peak_date = e.loc[:trough].idxmax()
    return {"peak": peak_date, "trough": trough, "dd_pct": float(dd.min() * 100),
            "peak_value": float(e.loc[peak_date]), "trough_value": float(e.loc[trough])}


def exbest_year(base_y: dict, arm_y: dict) -> dict:
    years = sorted(set(base_y) & set(arm_y))
    def _net(v):
        return float(v["net"]) if isinstance(v, dict) else float(v)
    delta = {int(y): _net(arm_y[y]) - _net(base_y[y]) for y in years}
    best = max(delta, key=lambda y: delta[y]) if delta else None
    return {"delta_by_year": delta, "best_year": best, "ex_best_year_sum": float(sum(v for y, v in delta.items() if y != best))}


def sim_dd(returns) -> float:
    r = np.asarray(returns, dtype=float)
    eq = np.concatenate([[1.0], np.cumprod(1.0 + r)])
    return float((eq / np.maximum.accumulate(eq) - 1.0).min() * 100)


def shared_bootstrap(base_daily: pd.Series, arm_daily: pd.Series, idx_list, n_boot=10000):
    b = base_daily.dropna(); a = arm_daily.dropna(); assert b.index.equals(a.index)
    rb = b.pct_change().dropna().to_numpy(); ra = a.pct_change().dropna().to_numpy()
    assert len(rb) == len(ra) == 1666
    md = np.empty(n_boot); dds = np.empty(n_boot)
    for i, idx in enumerate(idx_list):
        md[i] = (ra[idx].mean() - rb[idx].mean()) * 252 * 100
        dds[i] = sim_dd(ra[idx]) - sim_dd(rb[idx])
    base_dd = float((b / b.cummax() - 1).min() * 100); arm_dd = float((a / a.cummax() - 1).min() * 100)
    return {"point_mean_ann_diff_pp": float((ra.mean() - rb.mean()) * 252 * 100),
            "point_dd_improve_pp": float(abs(base_dd) - abs(arm_dd)),
            "mean_ann_diff_pp": float(md.mean()), "mean_ci": [float(np.percentile(md, 2.5)), float(np.percentile(md, 97.5))],
            "dd_improve_pp": float(dds.mean()), "dd_ci": [float(np.percentile(dds, 2.5)), float(np.percentile(dds, 97.5))],
            "n_returns": 1666, "block": 20, "n_boot": n_boot, "seed": 20261213}


def build_indices(N=1666, block=20, n=10000, seed=20261213):
    rng = np.random.RandomState(seed); nb = int(math.ceil(N / block))
    return [np.concatenate([[(s + k) % N for k in range(block)] for s in rng.randint(0, N, nb)])[:N]
            for _ in range(n)]


def ohlc_trigger_checks(run_dir: Path, trades: dict, acc: pd.DataFrame) -> pd.DataFrame:
    bars = B.adjusted(); rows = []
    for r in acc.itertuples():
        tr = trades[r.account]
        for t in tr.itertuples():
            if t.reason not in ("F_EXIT", "W_EXIT", "T_EXIT", "STOP", "NEXT_0930"): continue
            if t.reason not in ("F_EXIT", "W_EXIT", "T_EXIT"): continue
            ed = pd.Timestamp(t.entry_dt); xd = pd.Timestamp(t.exit_dt)
            ok = True; msg = ""
            if ed not in bars.index or xd not in bars.index:
                ok = False; msg = "missing bar"
            elif t.reason == "F_EXIT":
                ok = (xd.normalize() == ed.normalize() and xd.strftime("%H:%M") == "16:00")
                msg = "F label/date"
            elif t.reason == "W_EXIT":
                lab = ed.strftime("%H:%M")
                if not (lab <= "15:45"): ok = False; msg = "W entry label"
                else:
                    ts = pd.Timestamp(ed.normalize()) + pd.Timedelta(hours=15, minutes=45)
                    if ts not in bars.index: ok = False; msg = "W 15:45 bar missing"
                    else:
                        close = float(bars.loc[ts, "close"]); entry = float(t.entry)
                        mult = 2.0 if str(r.account).endswith("__double") else 1.0
                        slip_ticks = 2.0 if mult == 2.0 else 1.0
                        fee = float(t.entry_fee) + 1.25 * mult * int(t.size)
                        slip = 0.25 * slip_ticks * 2.0 * int(t.size)
                        profit = (close - entry) * 2.0 * int(t.size) - fee - slip
                        ok = profit <= 1e-6; msg = f"W profit {profit:.4f}"
            else:  # T_EXIT: reconstruct first trigger
                lab = ed.strftime("%H:%M"); R = float(t.entry) - float(t.stop)
                day = ed.normalize(); end = day + pd.Timedelta(hours=15, minutes=45)
                sub = bars.loc[(bars.index > ed) & (bars.index <= end) & (bars.index.normalize() == day)]
                peak = -np.inf; trig = None
                for ts, br in sub.iterrows():
                    peak = max(peak, float(br["close"]))
                    if R > 0 and peak >= float(t.entry) + R and float(br["close"]) <= peak - R:
                        trig = ts; break
                if trig is None: ok = False; msg = "T no trigger"
                else:
                    nxt = bars.index[bars.index.get_loc(trig) + 1] if bars.index.get_loc(trig) + 1 < len(bars) else None
                    ok = nxt is not None and pd.Timestamp(nxt) == xd; msg = f"T trigger {trig} next {nxt}"
            rows.append({"account": r.account, "signal_dt": t.signal_dt, "reason": t.reason,
                         "ok": bool(ok), "detail": msg})
    return pd.DataFrame(rows)


def main(run_id="round1_20261213_r2", out_name=OUTNAME):
    run_dir = CACHE_ROOT / run_id; out = run_dir / out_name; out.mkdir(parents=True, exist_ok=True)
    acc, trades, daily = _load(run_dir)
    base = trades["baseline__base"]; bd = trades["baseline__double"]
    base_end = float(daily["baseline__base"].iloc[-1]); bd_end = float(daily["baseline__double"].iloc[-1])
    rows = []; bt7 = []
    for arm in sorted(set(acc["arm"]) - {"baseline"}):
        for tag in ("base", "double"):
            k = f"{arm}__{tag}"; b = base if tag == "base" else bd
            be = base_end if tag == "base" else bd_end
            d = compare_ledgers(b, trades[k], be, float(daily[k].iloc[-1])); d.update({"account": k, "arm": arm, "cost": tag})
            rows.append(d)
            if arm == "B_T" and tag == "base":
                all_eff = direct_effects(b, trades[k])
                tmap = {f"{pd.Timestamp(x.signal_dt)}|{x.sleeve}": x.reason for x in trades[k].itertuples()}
                bt7 = [x for x in all_eff if tmap.get(f"{pd.Timestamp(x['signal_dt'])}|{x['sleeve']}") == "T_EXIT"]
    corr = pd.DataFrame(rows); corr.to_csv(out / "bridges_corrected.csv", index=False)
    t7 = pd.DataFrame(bt7).sort_values("signal_dt")
    t7.to_csv(out / "bt_seven_direct.csv", index=False)
    pos = t7["direct_exit_effect"].clip(lower=0).sort_values(ascending=False)
    direct_sum = float(t7["direct_exit_effect"].sum()); max_share = float(t7["direct_exit_effect"].max() / direct_sum) if direct_sum else np.nan
    ex5 = float(direct_sum - pos.head(5).sum())
    common.json_write(out / "bt_seven_summary.json", {"n": int(len(t7)), "direct_sum": direct_sum,
        "max_effect": float(t7["direct_exit_effect"].max()), "max_share": max_share,
        "qty_effect_sum": float(t7["qty_effect"].sum()), "skip_sum": float(t7["skip"].sum()),
        "ex_best5_direct": ex5, "top5_positive": float(pos.head(5).sum())})
    # annual net detail + ex-best year
    ann = json.loads((run_dir / "annual.json").read_text()); arows = []; exrows = []
    for arm in sorted(set(acc["arm"]) - {"baseline"}):
        for tag in ("base", "double"):
            k = f"{arm}__{tag}"; b = "baseline__base" if tag == "base" else "baseline__double"
            d = exbest_year(ann[b], ann[k]); d.update({"account": k, "arm": arm, "cost": tag}); exrows.append(d)
            for y, v in d["delta_by_year"].items():
                arows.append({"account": k, "year": y, "new_net": ann[k].get(str(y), {}).get("net"),
                              "old_net": ann[b].get(str(y), {}).get("net"), "delta_net": v})
    pd.DataFrame(arows).to_csv(out / "annual_detail.csv", index=False)
    pd.DataFrame(exrows).to_csv(out / "exbest_year.csv", index=False)
    # dd intervals + same-interval buffer/components
    dd = {k: dd_interval(daily[k]) for k in daily}
    ddrows = [{"account": k, **v} for k, v in dd.items()]; pd.DataFrame(ddrows).to_csv(out / "drawdown_intervals.csv", index=False)
    bp = pd.Timestamp(dd["baseline__base"]["peak"]); bt = pd.Timestamp(dd["baseline__base"]["trough"])
    buf = []
    for r in acc.itertuples():
        k = r.account; eq = daily[k]; change = float(eq.loc[bt] - eq.loc[bp]); bchange = float(daily["baseline__base"].loc[bt] - daily["baseline__base"].loc[bp])
        qty = 0.0; ex = 0.0
        if k != "baseline__base":
            b = base if r.cost == "base" else bd
            for key, ar in _key(trades[k]).set_index("key").iterrows():
                if bp <= pd.Timestamp(ar["exit_dt"]) <= bt:
                    br = _key(b); br = br[br["key"] == key]
                    if len(br):
                        bpl = br["net"].iloc[0] / br["size"].iloc[0]; apl = ar["net"] / ar["size"]
                        ex += br["size"].iloc[0] * (apl - bpl); qty += (ar["size"] - br["size"].iloc[0]) * apl
        buf.append({"account": k, "base_peak": bp, "base_trough": bt, "change": change,
                    "buffer_vs_baseline": change - bchange, "interval_exit_effect": ex,
                    "interval_qty_effect": qty, "residual": (change - bchange) - ex - qty})
    pd.DataFrame(buf).to_csv(out / "baseline_dd_buffer.csv", index=False)
    # roll tags
    rolls = pd.DatetimeIndex(pd.read_csv(ROLL)["switch_date"])
    rr = []
    for k, tr in trades.items():
        if len(tr) == 0: continue
        ent = pd.to_datetime(tr["entry_dt"]).dt.normalize(); ext = pd.to_datetime(tr["exit_dt"]).dt.normalize()
        cross = [any((r > e) and (r <= x) for r in rolls) for e, x in zip(ent, ext)]
        tr = tr.copy(); tr["roll_cross"] = cross
        rr.append({"account": k, "n": int(len(tr)), "roll_n": int(sum(cross)),
                   "roll_net": float(tr.loc[tr["roll_cross"], "net"].sum()),
                   "no_roll_net": float(tr.loc[~tr["roll_cross"], "net"].sum())})
        tr.to_csv(out / f"roll_tags_{k}.csv", index=False)
    pd.DataFrame(rr).to_csv(out / "roll_summary.csv", index=False)
    # per-module summary (exit/qty/skip/per-lot/equity-norm/triggers), base & double
    modrows = []
    for r in corr.itertuples():
        k = r.account; tr = trades[k]
        for m, d in r.per_module.items():
            sub = tr[tr["sleeve"] == m]
            modrows.append({"account": k, "module": m, "exit_effect": d["exit"], "qty_effect": d["qty"],
                            "skip": d["skip"], "per_lot": float(sub["net"].sum() / sub["size"].sum()) if len(sub) and sub["size"].sum() else np.nan,
                            "eq_norm_mean": float((sub["net"] / sub["signal_equity"]).mean()) if len(sub) else np.nan,
                            "n": int(len(sub)), "trig_F": int((sub["reason"] == "F_EXIT").sum()),
                            "trig_W": int((sub["reason"] == "W_EXIT").sum()),
                            "trig_T": int((sub["reason"] == "T_EXIT").sum()),
                            "trig_STOP": int((sub["reason"] == "STOP").sum())})
    pd.DataFrame(modrows).to_csv(out / "module_summary.csv", index=False)
    # ORB budget detailed analysis
    bor = []
    for arm in ("ORB_C", "ORB_C3", "ORB_C4", "unified_C", "unified_C3", "unified_C4"):
        for tag in ("base", "double"):
            k = f"{arm}__{tag}"; tr = trades[k]
            target = tr[tr["sleeve"] == "ORB"] if arm.startswith("ORB") else tr
            capped = target[target["size"] < target["orig_qty"]]
            bor.append({"account": k, "capped_trades": int(len(capped)), "trades": int(len(target)),
                        "orig_lots": int(target["orig_qty"].sum()), "kept_lots": int(target["size"].sum()),
                        "cut_lots": int((target["orig_qty"] - target["size"]).sum()),
                        "cut_share": float((target["orig_qty"] - target["size"]).sum() / target["orig_qty"].sum()) if target["orig_qty"].sum() else 0.0,
                        "net_sum": float(tr["net"].sum()),
                        "eq_norm_mean": float((tr["net"] / tr["signal_equity"]).mean()) if len(tr) else np.nan,
                        "max_planned_risk_pct": float(tr["planned_risk_pct"].max()),
                        "b_module_capped": int((tr[tr["sleeve"] == "B"]["size"] < tr[tr["sleeve"] == "B"]["orig_qty"]).sum())})
    pd.DataFrame(bor).to_csv(out / "orb_budget.csv", index=False)
    # extreme-day drawdown attribution
    exd = []
    for arm in ("ORB_C", "ORB_C3", "ORB_C4", "unified_C3", "unified_C4"):
        for tag in ("base",):
            k = f"{arm}__{tag}"; e = daily[k].dropna(); r = e.pct_change().dropna()
            base_r = daily["baseline__base"].dropna().pct_change().dropna()
            worst = r.nsmallest(5).index
            e2 = e.copy(); er = e.pct_change().fillna(0); er.loc[worst] = 0; e2 = (1 + er).cumprod() * e.iloc[0]
            exd.append({"account": k, "dd_full": dd[k]["dd_pct"], "dd_ex_worst5_days": float((e2 / e2.cummax() - 1).min() * 100),
                        "worst_days": [str(x) for x in worst], "baseline_dd": dd["baseline__base"]["dd_pct"]})
    pd.DataFrame(exd).to_csv(out / "extreme_day_dd.csv", index=False)
    # corrected shared bootstrap (36 comparisons)
    idxs = build_indices()
    brows = []
    for r in corr.itertuples():
        k = r.account; b = "baseline__base" if r.cost == "base" else "baseline__double"
        d = shared_bootstrap(daily[b], daily[k], idxs); d.update({"account": k, "arm": r.arm, "cost": r.cost}); brows.append(d)
    pd.DataFrame(brows).to_csv(out / "bootstrap_corrected.csv", index=False)
    # OHLC trigger checks
    och = ohlc_trigger_checks(run_dir, trades, acc); och.to_csv(out / "ohlc_trigger_checks.csv", index=False)
    summary = {"run_id": run_id, "n_comparisons": int(len(corr)), "bt_seven": json.loads((out / "bt_seven_summary.json").read_text()),
               "exbest_year_bad": int(sum(1 for x in exrows if abs(x["ex_best_year_sum"] - 23681.21) < 1)),
               "bootstrap_rows": int(len(brows)), "ohlc_rows": int(len(och)),
               "ohlc_fail": int((~och["ok"]).sum()) if len(och) else 0,
               "roll_rows": int(len(rr)), "dd_rows": int(len(ddrows))}
    common.json_write(out / "postprocess_summary.json", summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str)[:3000])
    return summary


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261213_r2")
