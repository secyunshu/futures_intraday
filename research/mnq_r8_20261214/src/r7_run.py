"""R7: partial failure exit (ORB only) + time control, 5 accounts x 5 scenarios."""
from __future__ import annotations
import json, math, sys, time
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, r2_metrics, mnq_baseline as B, r7_levels
from common import CACHE_ROOT

RUN = "round1_20261214"; SEGS = {"seg2020_22": ("2020-04-27", "2022-12-31"), "seg2023_26": ("2023-01-03", "2026-12-10")}
ACC = {"B0": {}, "ORB_FULL": {"fail": {"ORB"}}, "HALF_FAIL": {"fail": {"ORB"}, "partial": {"ORB"}},
       "HALF_TIME": {"time": True, "time_modules": {"ORB"}, "partial": {"ORB"}},
       "ORB_C3": {"sleeve": {"ORB": {"risk_pct": 0.03}}}}


def cfg(*, levels=None, fail=frozenset(), partial=frozenset(), time_control=False, time_modules=frozenset({"B", "ORB"}), sleeve=None, commission=1.0, slip=1.0, margin=1.0):
    return lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A", leg_exit_label="16:00", allow_b0=True,
                             breakout_levels=levels, exit_fail_modules=frozenset(fail),
                             partial_modules=frozenset(partial), time_control=time_control,
                             time_control_modules=frozenset(time_modules), sleeve_cfg=sleeve,
                             commission_mult=commission, slip_mult=slip, margin_mult=margin)


def run(f, **kw):
    return lab_engine.run_case(f, None, cfg(**kw), arm="B0", with_leg=False,
                               commission_mult=kw.get("commission", 1.0), slip_ticks=kw.get("slip", 1.0),
                               margin_mult=kw.get("margin", 1.0))


def metrics(res):
    d = res["daily"]; m = r2_metrics.account_metrics(d); tr = res["trades"]; mk = res["marks"]["value"].astype(float)
    sig_net = tr.groupby("signal_dt")["net"].sum() if len(tr) else pd.Series(dtype=float)
    return {"trades": int(len(tr)), "signals": int(tr["signal_dt"].nunique()) if len(tr) else 0,
            "ending": float(d.iloc[-1]), "cagr_pct": float(m.get("cagr_pct", np.nan)),
            "max_dd_pct": float(m.get("max_dd_pct", np.nan)),
            "max_dd_15m_pct": float((mk / mk.cummax() - 1).min() * 100) if len(mk) else np.nan,
            "sharpe": float(m.get("sharpe", np.nan)), "worst5": float(m.get("worst5_mean_ret", np.nan)),
            "worst_trade": float(sig_net.min()) if len(sig_net) else np.nan,
            "worst_trade_row": float(tr["net"].min()) if len(tr) else np.nan,
            "actual_return_pct": float((d.iloc[-1] / d.iloc[0] - 1) * 100), "days": int(len(d))}


TRIG_REASONS = ["HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL", "LFAIL", "TIMECTRL"]


def aggregate_by_signal(tr):
    """One row per signal. True partial trigger = HALF_*_PARTIAL row; split-stop fills
    (STOP_HALF + STOP_REST) are one STOP event and are not partial."""
    rows = []
    for s, sub in tr.groupby("signal_dt"):
        part = sub[sub["reason"].isin(["HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL"])]
        rem = sub[~sub["reason"].isin(["HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL"])]
        base_reason = "STOP" if (sub["reason"] == "STOP").any() else "NEXT_0930"
        triggered = bool(sub["reason"].isin(TRIG_REASONS).any())
        if len(part):
            pq = int(part["size"].sum()); rq = int(rem["size"].sum())
            pn = float(part["net"].sum()); rn = float(rem["net"].sum())
            rows.append({"signal_dt": s, "partial": True, "triggered": triggered,
                         "partial_qty": pq, "remainder_qty": rq,
                         "partial_perlot": pn / pq if pq else np.nan,
                         "remainder_perlot": rn / rq if rq else 0.0,
                         "total_qty": int(sub["size"].sum()), "net": float(sub["net"].sum()),
                         "entry": float(sub["entry"].iloc[0]), "stop": float(sub["stop"].iloc[0]),
                         "orig_qty": int(sub["orig_qty"].iloc[0]), "base_reason": base_reason,
                         "sleeve": str(sub["sleeve"].iloc[0]), "exit_year": int(pd.Timestamp(sub["exit_dt"].iloc[0]).year)})
        else:
            rows.append({"signal_dt": s, "partial": False, "triggered": triggered,
                         "partial_qty": 0, "remainder_qty": int(sub["size"].sum()),
                         "partial_perlot": np.nan,
                         "remainder_perlot": float(sub["net"].sum()) / int(sub["size"].sum()),
                         "total_qty": int(sub["size"].sum()), "net": float(sub["net"].sum()),
                         "entry": float(sub["entry"].iloc[0]), "stop": float(sub["stop"].iloc[0]),
                         "orig_qty": int(sub["orig_qty"].iloc[0]), "base_reason": base_reason,
                         "sleeve": str(sub["sleeve"].iloc[0]), "exit_year": int(pd.Timestamp(sub["exit_dt"].iloc[0]).year)})
    return pd.DataFrame(rows)


def signal_directs(base, arm):
    """Per-signal decomposition using B0 original quantity for the half direct effect.

    direct         = floor(B0 qty / 2) * (partial per-lot net - B0 per-lot net)
    half_qty_diff  = (actual partial qty - floor(B0 qty / 2)) * partial per-lot net
    remainder_dir  = (B0 qty - floor(B0 qty / 2)) * (remainder per-lot - B0 per-lot)
    size_path      = (actual remainder qty - (B0 qty - floor(B0 qty / 2))) * remainder per-lot
    For non-partial signals: direct = B0 qty*(new per-lot-B0 per-lot); size_path=(actual qty-B0 qty)*new per-lot.
    """
    b = aggregate_by_signal(base["trades"]); a = aggregate_by_signal(arm["trades"])
    b["key"] = pd.to_datetime(b["signal_dt"]).astype(str); a["key"] = pd.to_datetime(a["signal_dt"]).astype(str)
    bm = b.set_index("key"); am = a.set_index("key")
    out = []
    for k, br in bm.iterrows():
        if k not in am.index:
            out.append({"key": k, "matched": False, "triggered": False, "base_reason": br["base_reason"],
                        "sleeve": br["sleeve"], "exit_year": int(br["exit_year"]), "direct": 0.0,
                        "half_qty_diff": 0.0, "remainder_direct": 0.0, "size_path": 0.0,
                        "partial": False, "actual_net_diff": -float(br["net"])})
            continue
        ar = am.loc[k]; bq = int(br["total_qty"]); bpl = float(br["net"]) / bq
        aq = int(ar["total_qty"]); new_pl = float(ar["net"]) / aq
        if ar["partial"]:
            half_a = int(ar["partial_qty"]); rest = int(ar["remainder_qty"])
            half_b0 = bq // 2; rem_b0 = bq - half_b0
            ppl = float(ar["partial_perlot"]); rpl = float(ar["remainder_perlot"])
            direct = half_b0 * (ppl - bpl)
            half_diff = (half_a - half_b0) * ppl
            rem_dir = rem_b0 * (rpl - bpl)
            path = (rest - rem_b0) * rpl
        else:
            direct = bq * (new_pl - bpl); half_diff = 0.0; rem_dir = 0.0; path = (aq - bq) * new_pl
        out.append({"key": k, "matched": True, "triggered": bool(ar["triggered"]),
                    "base_reason": br["base_reason"], "sleeve": br["sleeve"], "exit_year": int(br["exit_year"]),
                    "direct": direct, "half_qty_diff": half_diff, "remainder_direct": rem_dir,
                    "size_path": path, "partial": bool(ar["partial"]),
                    "actual_net_diff": float(ar["net"]) - float(br["net"])})
    return pd.DataFrame(out)


def attribution(base, arm):
    sd = signal_directs(base, arm)
    extra = 0.0  # all arms are exit-only on the same signals; no new/skipped entries
    end = float(arm["ending_equity"] - base["ending_equity"])
    direct = float(sd["direct"].sum()); half_diff = float(sd["half_qty_diff"].sum())
    rem_dir = float(sd["remainder_direct"].sum()); path = float(sd["size_path"].sum())
    by = {}
    for reason in ("STOP", "NEXT_0930"):
        sub = sd[(sd["triggered"]) & (sd["base_reason"] == reason)]
        by[reason] = {"n": int(len(sub)), "direct": float(sub["direct"].sum())}
    bymod = {}
    for m in ("B", "ORB"):
        sub = sd[(sd["triggered"]) & (sd["sleeve"] == m)]
        bymod[m] = {"n": int(len(sub)), "direct": float(sub["direct"].sum())}
    return {"direct": direct, "half_qty_diff": half_diff, "remainder_direct": rem_dir,
            "size_path": path, "skipped": 0.0, "extra": extra, "end_diff": end,
            "residual": end - direct - half_diff - rem_dir - path - extra,
            "actual_net_diff": float(sd["actual_net_diff"].sum()),
            "triggered_n": int(sd["triggered"].sum()),
            "direct_by_b0_reason": by, "direct_by_module": bymod}


def annual(d):
    e = d.dropna(); out = {}; prev = float(e.iloc[0])
    for y, g in e.groupby(e.index.year): out[int(y)] = float(g.iloc[-1] - prev); prev = float(g.iloc[-1])
    return out


def main(run_id=RUN):
    t0 = time.time(); d = CACHE_ROOT / run_id; d.mkdir(parents=True, exist_ok=True)
    reg = B.regime_series(); adj = B.adjusted(); raw = B.raw_bars(); mnq = feeds.build_mnq_feed(reg, None, raw.close)
    b0 = run(mnq); p0 = {"trades": len(b0["trades"]), "daily": len(b0["daily"]), "ending": float(b0["daily"].iloc[-1])}
    assert p0["trades"] == 600 and p0["daily"] == 1667 and abs(p0["ending"] - 471099.42074419215) <= 0.01
    levels, cand = r7_levels.candidate_levels(adj, mnq)
    assert all(cand["above"])
    b0sig = set(map(pd.Timestamp, b0["trades"]["signal_dt"]))
    assert b0sig <= set(levels), f"B0 signals missing from candidates: {len(b0sig - set(levels))}"
    cand.to_csv(d / "candidates.csv", index=False)
    pd.DataFrame([{"signal_dt": k, "L": v} for k, v in levels.items()]).to_csv(d / "breakout_levels.csv", index=False)
    lv = {k: {"L": v, "above": True} for k, v in levels.items() if k in b0sig}
    res = {}; rows = []
    for name, kw in ACC.items():
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            f = mnq
            if scen.startswith("seg"):
                a, b = SEGS[scen]; f = mnq[(mnq.index >= pd.Timestamp(a)) & (mnq.index <= pd.Timestamp(b) + pd.Timedelta(hours=16))]
            comm = 2.0 if scen == "double" else 1.0; slip = 2.0 if scen == "double" else 1.0
            marg = 1.5 if scen == "margin1p5" else 1.0
            r = run(f, levels=levels, commission=comm, slip=slip, margin=marg,
                    fail=kw.get("fail", frozenset()), partial=kw.get("partial", frozenset()),
                    time_control=kw.get("time", False), time_modules=kw.get("time_modules", frozenset({"B", "ORB"})),
                    sleeve=kw.get("sleeve"))
            res[f"{name}__{scen}"] = r
            r["trades"].to_csv(d / f"{name}__{scen}_trades.csv", index=False)
            r["orders"].to_csv(d / f"{name}__{scen}_orders.csv", index=False)
            r["daily"].rename("equity").to_csv(d / f"{name}__{scen}_daily.csv", index_label="dt")
            pd.DataFrame(r["signals"]).to_csv(d / f"{name}__{scen}_signals.csv", index=False)
    for k, r in res.items():
        n, scen = k.split("__"); m = metrics(r); bm = metrics(res[f"B0__{scen}"])
        rows.append({"account": k, "arm": n, "scenario": scen, **m,
                     "cagr_gain_pp": m["cagr_pct"] - bm["cagr_pct"],
                     "dd_change_pp": abs(m["max_dd_pct"]) - abs(bm["max_dd_pct"])})
    acc = pd.DataFrame(rows); acc.to_csv(d / "accounts_all.csv", index=False)
    attr = {f"{n}__{scen}": attribution(res[f"B0__{scen}"], res[f"{n}__{scen}"])
            for n in ACC if n != "B0" for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26")}
    common.json_write(d / "attribution.json", attr)
    # trigger list: partial and full exits
    trig = []
    for n in ("HALF_FAIL", "HALF_TIME", "ORB_FULL"):
        for scen in ("base", "double"):
            tr = res[f"{n}__{scen}"]["trades"]
            for t in tr.itertuples():
                if t.reason in ("HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL", "LFAIL", "TIMECTRL"):
                    trig.append({"account": f"{n}__{scen}", "signal_dt": t.signal_dt, "sleeve": t.sleeve,
                                 "L": t.breakout_L, "bar1_label": t.fail_bar1_label, "bar1_close": t.fail_bar1_close,
                                 "bar2_label": t.fail_bar2_label, "bar2_close": t.fail_bar2_close,
                                 "decision": t.fail_decision, "exit_dt": t.exit_dt, "exit": t.exit,
                                 "reason": t.reason, "size": t.size, "orig_qty": t.orig_qty, "leg_part": t.leg_part,
                                 "net": t.net, "entry_fee": t.entry_fee})
    pd.DataFrame(trig).to_csv(d / "triggers.csv", index=False)
    # R6 / R3 reproduction
    r6 = common.CACHE_ROOT.parent / "mnq_r6_20261214/round1_20261214_r2"
    cmp = {}
    for name, r6name in (("B0", "B0"), ("ORB_FULL", "ORB_FAIL")):
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            rt = pd.read_csv(r6 / f"{r6name}__{scen}_trades.csv"); rd = pd.read_csv(r6 / f"{r6name}__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            mine = res[f"{name}__{scen}"]["trades"]; md = res[f"{name}__{scen}"]["daily"]
            cols = ["entry", "exit", "stop", "size", "entry_fee", "exit_fee", "net"]
            ok = len(rt) == len(mine)
            cmp[f"{name}__{scen}"] = {"n": [len(rt), len(mine)],
                                      "max_abs": {c: float(np.max(np.abs(rt[c].to_numpy() - mine[c].to_numpy()))) if ok else 9 for c in cols},
                                      "daily_max_abs": float(np.max(np.abs(rd.to_numpy() - md.reindex(rd.index).to_numpy()))) if rd.index.equals(md.index) else 9,
                                      "times": bool(ok and all((pd.to_datetime(rt[c]).to_numpy() == pd.to_datetime(mine[c]).to_numpy()).all() for c in ("signal_dt", "entry_dt", "exit_dt"))),
                                      "reasons": bool(ok and (rt["reason"].astype(str).to_numpy() == mine["reason"].astype(str).to_numpy()).all())}
    r3 = common.CACHE_ROOT.parent / "mnq_r3_20261213/round1_20261213_r2"
    r3cmp = {}
    for scen in ("base", "double"):
        rt = pd.read_csv(r3 / f"trades_ORB_C3__{scen}.csv"); rd = pd.read_csv(r3 / f"daily_ORB_C3__{scen}.csv", index_col=0, parse_dates=True)["equity"]
        mine = res[f"ORB_C3__{scen}"]["trades"]; md = res[f"ORB_C3__{scen}"]["daily"]
        cols = ["entry", "exit", "stop", "size", "entry_fee", "exit_fee", "net"]
        ok = len(rt) == len(mine)
        r3cmp[scen] = {"n": [len(rt), len(mine)], "max_abs": {c: float(np.max(np.abs(rt[c].to_numpy() - mine[c].to_numpy()))) if ok else 9 for c in cols},
                       "daily_max_abs": float(np.max(np.abs(rd.to_numpy() - md.reindex(rd.index).to_numpy()))) if rd.index.equals(md.index) else 9,
                       "reasons": bool(ok and (rt["reason"].astype(str).to_numpy() == mine["reason"].astype(str).to_numpy()).all())}
    summary = {"run_id": run_id, "seconds": round(time.time() - t0, 1), "p0": p0, "accounts": len(acc),
               "levels": len(levels), "candidates": len(cand), "b0_candidates": len(lv), "r6_compare": cmp, "r3_compare": r3cmp, "attribution": attr,
               "note": "R7 partial ORB exit; R6 full-ret; R3 ORB_C3 control; native only"}
    common.json_write(d / "summary.json", summary)
    hashes = {str(p.relative_to(d)): common.sha256_file(p) for p in sorted(d.rglob("*")) if p.is_file() and p.name != "checksums.sha256"}
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": hashes, "summary": summary})
    (d / "checksums.sha256").write_text("\n".join(f"{common.sha256_file(p)}  {p.relative_to(d)}" for p in sorted(d.rglob("*")) if p.is_file() and p.name != "checksums.sha256") + "\n")
    print(json.dumps({"run_id": run_id, "seconds": summary["seconds"], "p0": p0, "accounts": len(acc),
                      "r6": {k: {"n": v["n"], "max": round(max(v["max_abs"].values()), 6), "daily": round(v["daily_max_abs"], 6)} for k, v in cmp.items()},
                      "r3": r3cmp}, indent=2, ensure_ascii=False)[:4000])


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else RUN)
