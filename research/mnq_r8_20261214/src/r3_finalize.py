"""Final authoritative R3 post-processing (no strategy changes, no matrix rerun)."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, mnq_baseline as B
from common import CACHE_ROOT

OUT = "postprocess_final"


def _key(df):
    d = df.copy(); d["key"] = pd.to_datetime(d["signal_dt"]).astype(str) + "|" + d["sleeve"].astype(str); return d


def ex5_static(direct):
    d = np.asarray(direct, dtype=float); pos = np.sort(d[d > 0])[::-1]
    return {"exit_sum": float(d.sum()), "best5_sum": float(pos[:5].sum()),
            "ex_best5": float(d.sum() - pos[:5].sum())}


def annual_metrics(daily):
    e = daily.dropna(); r = e.pct_change().dropna();
    years = (e.index[-1] - e.index[0]).days / 365.25
    cagr = (e.iloc[-1] / e.iloc[0]) ** (1 / years) - 1 if years > 0 else np.nan
    return {"arithmetic_ann_pct": float(r.mean() * 252 * 100), "cagr_pct": float(cagr * 100),
            "vol_ann_pct": float(r.std() * np.sqrt(252) * 100)}


def dd_interval(eq):
    e = eq.dropna(); peak = e.cummax(); dd = e / peak - 1; trough = dd.idxmin(); pk = e.loc[:trough].idxmax()
    return {"peak": pd.Timestamp(pk), "trough": pd.Timestamp(trough), "dd_pct": float(dd.min() * 100)}


def in_interval(ts, dd):
    return pd.Timestamp(dd["peak"]) < pd.Timestamp(ts) <= pd.Timestamp(dd["trough"])


def buffer_against(acct, base, peak=None, trough=None):
    bdd = dd_interval(base)
    if not isinstance(peak, pd.Timestamp) or not isinstance(trough, pd.Timestamp):
        peak, trough = bdd["peak"], bdd["trough"]
    s = float(base.loc[peak]); e = float(base.loc[trough]); se = float(acct.loc[peak]); ae = float(acct.loc[trough])
    br = e / s - 1; ar = ae / se - 1
    return {"base_return_pct": br * 100, "acct_return_pct": ar * 100,
            "buffer_pct": (ar - br) * 100, "buffer_usd": (ae - se) - (e - s),
            "start_equity_gap": se - s, "base_peak": peak, "base_trough": trough}


def _bars_close_at(bars, ts):
    sub = bars.loc[bars.index <= ts]
    return float(sub.iloc[-1]["close"]) if len(sub) else np.nan


def interval_pnl(tr, dd, bars):
    start = pd.Timestamp(dd["peak"]); end = pd.Timestamp(dd["trough"])
    s_ts = start + pd.Timedelta(hours=16); e_ts = end + pd.Timedelta(hours=16)
    sc = _bars_close_at(bars, s_ts); ec = _bars_close_at(bars, e_ts)
    out = []
    for t in tr.itertuples():
        en = pd.Timestamp(t.entry_dt); ex = pd.Timestamp(t.exit_dt); q = int(t.size)
        if en > e_ts or ex <= s_ts: continue
        sp = sc if en <= s_ts else float(t.entry)
        ep = ec if ex > e_ts else float(t.exit)
        fee = 0.0
        if en > s_ts: fee += float(t.entry_fee)
        if ex <= e_ts: fee += float(t.exit_fee)
        out.append({"key": f"{pd.Timestamp(t.signal_dt)}|{t.sleeve}", "module": t.sleeve,
                    "pnl": (ep - sp) * 2.0 * q - fee, "size": q,
                    "exit_in": ex <= e_ts, "entry_in": en > s_ts})
    return out


def build_bridges(trades, daily, acc, tag):
    base = trades[f"baseline__{tag}"]; bd = daily[f"baseline__{tag}"]
    rows = []
    for arm in sorted(set(acc["arm"]) - {"baseline"}):
        k = f"{arm}__{tag}"; a = trades[k]
        bk = _key(base); ak = _key(a); bm = {r.key: r for r in bk.itertuples()}; am = {r.key: r for r in ak.itertuples()}
        ds = []; qty = 0.0; skip = 0.0
        for key, br in bm.items():
            ar = am.get(key)
            if ar is None: skip += -float(br.net); continue
            bpl = float(br.net) / int(br.size); apl = float(ar.net) / int(ar.size)
            ds.append(int(br.size) * (apl - bpl)); qty += (int(ar.size) - int(br.size)) * apl
        ex = ex5_static(ds)
        end_delta = float(daily[k].iloc[-1]) - float(bd.iloc[-1])
        rows.append({"account": k, "arm": arm, "cost": tag, "n_direct": len(ds),
                     "exit_effect": ex["exit_sum"], "ex_best5_exit": ex["ex_best5"],
                     "best5_exit": ex["best5_sum"], "qty_effect": qty, "skipped": skip,
                     "end_delta": end_delta,
                     "residual": end_delta - (ex["exit_sum"] + qty + skip),
                     "annual_arithmetic_pct": annual_metrics(daily[k])["arithmetic_ann_pct"],
                     "cagr_pct": annual_metrics(daily[k])["cagr_pct"]})
    return pd.DataFrame(rows)


def year_net(tr):
    if len(tr) == 0: return {}
    y = pd.to_datetime(tr["exit_dt"]).dt.year
    return {int(k): float(v) for k, v in tr.groupby(y)["net"].sum().items()}


def exbest_year(trades, acc, tag):
    base = year_net(trades[f"baseline__{tag}"]); rows = []
    for arm in sorted(set(acc["arm"]) - {"baseline"}):
        k = f"{arm}__{tag}"; a = year_net(trades[k])
        years = sorted(set(base) & set(a)); delta = {y: a[y] - base[y] for y in years}
        best = max(delta, key=lambda z: delta[z]) if delta else None
        rows.append({"account": k, "arm": arm, "cost": tag, "best_year": best,
                     "ex_best_year_sum": float(sum(v for y, v in delta.items() if y != best)),
                     "delta_by_year": json.dumps(delta)})
    return pd.DataFrame(rows)


def dd_buffers(trades, daily, acc):
    rows = []
    for tag in ("base", "double"):
        bd = daily[f"baseline__{tag}"]; bdd = dd_interval(bd)
        bars = B.adjusted()
        for r in acc.itertuples():
            k = r.account
            if r.cost != tag: continue
            eq = daily[k]
            if k == f"baseline__{tag}":
                rows.append({"account": k, "cost": tag, "base_peak": bdd["peak"], "base_trough": bdd["trough"],
                             "base_return_pct": 0.0, "acct_return_pct": 0.0, "buffer_pct": 0.0,
                             "buffer_usd": 0.0, "start_equity_gap": 0.0, "exit_effect": 0.0,
                             "qty_effect": 0.0, "skipped": 0.0, "open_cross": 0.0, "residual": 0.0})
                continue
            buf = buffer_against(eq, bd)
            base_tr = trades[f"baseline__{tag}"]; arm_tr = trades[k]
            bint = {x["key"]: x for x in interval_pnl(base_tr, bdd, bars)}
            aint = {x["key"]: x for x in interval_pnl(arm_tr, bdd, bars)}
            ex = qty = skip = 0.0
            for key, bp in bint.items():
                ap = aint.get(key)
                if ap is None: skip += -bp["pnl"]; continue
                bpl = bp["pnl"] / bp["size"]; apl = ap["pnl"] / ap["size"]
                ex += bp["size"] * (apl - bpl); qty += (ap["size"] - bp["size"]) * apl
            for key, ap in aint.items():
                if key not in bint: skip += -ap["pnl"]
            resid = buf["buffer_usd"] - (ex + qty + skip)
            rows.append({"account": k, "cost": tag, "base_peak": bdd["peak"], "base_trough": bdd["trough"],
                         "base_return_pct": buf["base_return_pct"], "acct_return_pct": buf["acct_return_pct"],
                         "buffer_pct": buf["buffer_pct"], "buffer_usd": buf["buffer_usd"],
                         "start_equity_gap": buf["start_equity_gap"], "exit_effect": ex,
                         "qty_effect": qty, "skipped": skip, "open_cross": 0.0, "residual": resid})
    return pd.DataFrame(rows)


def unified_worst5(daily):
    bkey = "baseline__base" if "baseline__base" in daily else next(iter(daily))
    b = daily[bkey].dropna(); br = b.pct_change().dropna(); worst = br.nsmallest(5).index
    rows = []
    for k, e in daily.items():
        r = e.dropna().pct_change().fillna(0.0); r2 = r.copy(); r2.loc[worst] = 0.0
        e2 = (1 + r2).cumprod() * e.dropna().iloc[0]
        dd_full = float((e.dropna() / e.dropna().cummax() - 1).min() * 100)
        dd_adj = float((e2 / e2.cummax() - 1).min() * 100)
        rows.append({"account": k, "worst_days": ",".join(str(x.date()) for x in worst),
                     "dd_full_pct": dd_full, "dd_ex_baseline_worst5_pct": dd_adj,
                     "dd_change_pp": dd_adj - dd_full})
    return pd.DataFrame(rows)


def _target_modules(arm):
    import r3_run
    sc = r3_run.ARMS.get(arm, {})
    return {m: v.get("exit") for m, v in sc.items() if v.get("exit") in ("F", "W", "T")}


def _next_0945(bars, after):
    sub = bars.loc[bars.index > after]
    for ts in sub.index:
        if ts.strftime("%H:%M") == "09:45": return ts
    return None


def _stop_before(bars, start, end, stop, include_start=True, include_end=False):
    lo = start if include_start else start + pd.Timedelta(microseconds=1)
    sub = bars.loc[(bars.index >= lo) & ((bars.index <= end) if include_end else (bars.index < end))]
    return bool(len(sub) and (sub["low"] <= stop).any())


def expected_trade(tr, mode, bars, slip_ticks=1.0, double=False):
    entry = float(tr["entry"]); stop = float(tr["stop"]); qty = int(tr["size"])
    en = pd.Timestamp(tr["entry_dt"]); lab = en.strftime("%H:%M")
    day = en.normalize(); end = day + pd.Timedelta(hours=15, minutes=45)
    next45 = _next_0945(bars, end)
    def gap_stop(ts):
        return ts is not None and ts in bars.index and float(bars.loc[ts, "open"]) <= stop
    if mode == "F":
        if _stop_before(bars, en, day + pd.Timedelta(hours=16), stop):
            return "STOP", None
        return "F_EXIT", day + pd.Timedelta(hours=16)
    if mode == "W":
        if lab > "15:45":
            if _stop_before(bars, en, next45, stop) or gap_stop(next45): return "STOP", None
            return "NEXT_0930", None
        if _stop_before(bars, en, day + pd.Timedelta(hours=16), stop):
            return "STOP", None
        ts = day + pd.Timedelta(hours=15, minutes=45)
        if ts in bars.index:
            close = float(bars.loc[ts, "close"])
            fee = float(tr["entry_fee"]) + 1.25 * (2.0 if double else 1.0) * qty
            slip = 0.25 * slip_ticks * 2.0 * qty
            if (close - entry) * 2.0 * qty - fee - slip <= 1e-6:
                return "W_EXIT", day + pd.Timedelta(hours=16)
        if next45 is not None and (_stop_before(bars, end, next45, stop, include_start=False) or gap_stop(next45)):
            return "STOP", None
        return "NEXT_0930", None
    R = entry - stop
    if en in bars.index and (float(bars.loc[en, "low"]) <= stop or float(bars.loc[en, "open"]) <= stop):
        return "STOP", None
    peak = -np.inf; trig = None
    for ts, b in bars.loc[(bars.index > en) & (bars.index <= end)].iterrows():
        if float(b["open"]) <= stop:
            return "STOP", None
        c = float(b["close"]); peak = max(peak, c)
        if R > 0 and peak >= entry + R and c <= peak - R:
            trig = ts; break
        if float(b["low"]) <= stop:
            return "STOP", None
    if trig is None:
        if next45 is not None and (_stop_before(bars, end, next45, stop, include_start=False) or gap_stop(next45)):
            return "STOP", None
        return "NEXT_0930", None
    loc = bars.index.get_loc(trig); nxt = bars.index[loc + 1] if loc + 1 < len(bars) else None
    return "T_EXIT", pd.Timestamp(nxt) if nxt is not None else None


def ohlc_coverage(trades, acc):
    bars = B.adjusted(); rows = []
    for r in acc.itertuples():
        modes = _target_modules(r.arm)
        if not modes: continue
        tr = trades[r.account]; slip = 2.0 if r.cost == "double" else 1.0
        for t in tr.itertuples():
            m = t.sleeve
            if m not in modes: continue
            mode = modes[m]
            exp_reason, exp_ts = expected_trade(t._asdict(), mode, bars, slip_ticks=slip, double=(r.cost == "double"))
            ok_time = exp_ts is None or pd.Timestamp(exp_ts) == pd.Timestamp(t.exit_dt)
            # exit fill: F/W/T/NEXT at next bar open minus slip; STOP at stop/open minus slip
            ok_price = True
            if t.reason in ("F_EXIT", "W_EXIT", "T_EXIT", "NEXT_0930") and pd.Timestamp(t.exit_dt) in bars.index:
                op = float(bars.loc[pd.Timestamp(t.exit_dt), "open"])
                lo = op - 0.25 * slip - 1e-6; hi = op + 0.25 * slip + 1e-6
                ok_price = lo <= float(t.exit) <= hi
            elif t.reason == "STOP" and pd.Timestamp(t.exit_dt) in bars.index:
                b = bars.loc[pd.Timestamp(t.exit_dt)]; stop = float(t.stop)
                base_px = float(b["open"]) if float(b["open"]) <= stop else stop
                ok_price = abs(float(t.exit) - base_px) <= 0.25 * slip + 1e-6
            rows.append({"account": r.account, "module": m, "mode": mode, "signal_dt": t.signal_dt,
                         "reason": t.reason, "expected_reason": exp_reason, "ok_reason": t.reason == exp_reason,
                         "ok_time": bool(ok_time), "ok_price": bool(ok_price), "exit_dt": t.exit_dt,
                         "expected_exit": exp_ts})
    return pd.DataFrame(rows)


def main(run_id="round1_20261213_r2"):
    run = CACHE_ROOT / run_id; out = run / OUT; out.mkdir(parents=True, exist_ok=True)
    acc = pd.read_csv(run / "accounts_all.csv")
    trades = {k: pd.read_csv(run / f"trades_{k}.csv") for k in acc["account"]}
    daily = {k: pd.read_csv(run / f"daily_{k}.csv", index_col=0, parse_dates=True)["equity"] for k in acc["account"]}
    cmp = pd.concat([build_bridges(trades, daily, acc, "base"), build_bridges(trades, daily, acc, "double")], ignore_index=True)
    cmp.to_csv(out / "comparisons.csv", index=False)
    ex = pd.concat([exbest_year(trades, acc, "base"), exbest_year(trades, acc, "double")], ignore_index=True)
    ex.to_csv(out / "exbest_year.csv", index=False)
    am = pd.DataFrame([{"account": k, **annual_metrics(daily[k])} for k in daily])
    am.to_csv(out / "annual_metrics.csv", index=False)
    bf = dd_buffers(trades, daily, acc); bf.to_csv(out / "dd_buffer.csv", index=False)
    w5 = unified_worst5(daily); w5.to_csv(out / "unified_worst5.csv", index=False)
    # risk by module
    rk = []
    for k, tr in trades.items():
        for m in ("B", "ORB", "ALL"):
            sub = tr if m == "ALL" else tr[tr["sleeve"] == m]
            rk.append({"account": k, "module": m,
                       "max_planned_risk_pct": float(sub["planned_risk_pct"].max()) if len(sub) else np.nan,
                       "max_realized_loss_pct": float(np.max(np.maximum(0, -sub["net"]) / sub["signal_equity"])) if len(sub) else np.nan})
    pd.DataFrame(rk).to_csv(out / "risk_by_module.csv", index=False)
    oh = ohlc_coverage(trades, acc); oh.to_csv(out / "ohlc_coverage.csv", index=False)
    summary = {"run_id": run_id, "comparisons": len(cmp), "exbest": len(ex),
               "ohlc_rows": int(len(oh)), "ohlc_reason_fail": int((~oh["ok_reason"]).sum()) if len(oh) else 0,
               "ohlc_time_fail": int((~oh["ok_time"]).sum()) if len(oh) else 0,
               "ohlc_price_fail": int((~oh["ok_price"]).sum()) if len(oh) else 0,
               "orb_c3_buffer": float(bf[(bf.account == "ORB_C3__base")]["buffer_usd"].iloc[0]),
               "baseline_self_buffers": {t: float(bf[(bf.account == f"baseline__{t}")]["buffer_usd"].iloc[0]) for t in ("base", "double")},
               "orb_c3_orb_risk": float(pd.DataFrame(rk).query("account=='ORB_C3__base' and module=='ORB'")["max_planned_risk_pct"].iloc[0]),
               "orb_c3_all_risk": float(pd.DataFrame(rk).query("account=='ORB_C3__base' and module=='ALL'")["max_planned_risk_pct"].iloc[0])}
    common.json_write(out / "summary.json", summary)
    print(json.dumps(summary, indent=2, ensure_ascii=False, default=str)[:3000])
    return summary


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261213_r2")
