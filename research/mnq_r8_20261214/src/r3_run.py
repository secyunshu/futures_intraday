"""R3b: 19 fixed arms, base/double, attribution, bootstrap, segments/margin."""
from __future__ import annotations
import json, math, sys, time
from datetime import datetime
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, r2_metrics, mnq_baseline as B
from common import COMMISSION, spec

ARMS = {
    "baseline": {},
    "B_F": {"B": {"exit": "F"}}, "ORB_F": {"ORB": {"exit": "F"}},
    "B_W": {"B": {"exit": "W"}}, "ORB_W": {"ORB": {"exit": "W"}},
    "B_T": {"B": {"exit": "T"}}, "ORB_T": {"ORB": {"exit": "T"}},
    "B_C": {"B": {"risk_pct": 0.02}}, "ORB_C": {"ORB": {"risk_pct": 0.02}},
    "B_H": {"B": {"halve": True}}, "ORB_H": {"ORB": {"halve": True}},
    "combo_TS_W": {"B": {"exit": "T"}, "ORB": {"exit": "W"}},
    "combo_WC": {"ORB": {"exit": "W", "risk_pct": 0.02}},
    "unified_C": {"B": {"risk_pct": 0.02}, "ORB": {"risk_pct": 0.02}},
    "unified_H": {"B": {"halve": True}, "ORB": {"halve": True}},
    "ORB_C3": {"ORB": {"risk_pct": 0.03}}, "ORB_C4": {"ORB": {"risk_pct": 0.04}},
    "unified_C3": {"B": {"risk_pct": 0.03}, "ORB": {"risk_pct": 0.03}},
    "unified_C4": {"B": {"risk_pct": 0.04}, "ORB": {"risk_pct": 0.04}},
}
R3B = {"ORB_C3", "ORB_C4", "unified_C3", "unified_C4"}


def feed():
    reg = B.regime_series(); raw = B.raw_bars()
    return feeds.build_mnq_feed(reg, None, raw.close)


def cfg_for(sc, margin=1.0):
    return lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                             leg_exit_label="16:00", allow_b0=True, sleeve_cfg=sc,
                             margin_mult=margin)


def run(f, sc, costs=(1., 1.), margin=1., start=None, end=None):
    g = f
    if start is not None:
        g = g[g.index >= pd.Timestamp(start)]
    if end is not None:
        g = g[g.index <= pd.Timestamp(end) + pd.Timedelta(hours=16)]
    return lab_engine.run_case(g, None, cfg_for(sc, margin), arm="B0", with_leg=False,
                               commission_mult=costs[0], slip_ticks=costs[1],
                               margin_mult=margin, name="r3")


def metrics(res):
    daily = res["daily"].dropna(); marks = res["marks"]["value"].astype(float); tr = res["trades"]
    net = tr["net"].astype(float) if len(tr) else pd.Series(dtype=float)
    m = r2_metrics.account_metrics(daily)
    dd15 = float((marks / marks.cummax() - 1).min() * 100) if len(marks) else np.nan
    peak = daily.cummax(); under = daily < peak; longest = 0; cur = None
    for dt, u in under.items():
        if u and cur is None: cur = dt
        elif not u and cur is not None: longest = max(longest, (dt - cur).days); cur = None
    if cur is not None: longest = max(longest, (daily.index[-1] - cur).days)
    risk = tr["planned_risk_pct"].astype(float) if "planned_risk_pct" in tr else pd.Series(dtype=float)
    realized = float(np.nanmax(np.maximum(0.0, -net) / tr["signal_equity"].astype(float))) if len(tr) else np.nan
    trig = tr["reason"].value_counts().to_dict() if len(tr) else {}
    c = {"trades": int(len(tr)), "net_sum": float(net.sum()), "cagr_pct": float(m.get("cagr_pct", np.nan)),
         "max_dd_daily_pct": float(m.get("max_dd_pct", np.nan)), "max_dd_15m_pct": dd15,
         "sharpe": float(m.get("sharpe", np.nan)), "ending_equity": float(m.get("ending_equity", np.nan)),
         "calmar": float(m.get("cagr_pct", np.nan) / abs(m.get("max_dd_pct", np.nan))) if m.get("max_dd_pct") else np.nan,
         "worst5_mean_ret": float(m.get("worst5_mean_ret", np.nan)),
         "worst_trade": float(net.min()) if len(net) else np.nan, "recovery_days": int(longest),
         "max_planned_risk_pct": float(risk.max()) if len(risk) else np.nan,
         "max_realized_loss_pct": realized,
         "skipped_zero": int(res["funnel"].get("R3_SKIP_ZERO", 0)),
         "skipped_last_bar": int(res["funnel"].get("R3_SKIP_LAST_BAR", 0)),
         "trig_F": int(trig.get("F_EXIT", 0)), "trig_W": int(trig.get("W_EXIT", 0)),
         "trig_T": int(trig.get("T_EXIT", 0)), "trig_STOP": int(trig.get("STOP", 0)),
         "trig_NEXT": int(trig.get("NEXT_0930", 0))}
    c["per_lot"] = float(net.sum() / tr["size"].sum()) if len(tr) and tr["size"].sum() else np.nan
    c["per_signal_equity_mean"] = float((net / tr["signal_equity"]).mean()) if len(tr) else np.nan
    return c


def annual_table(daily):
    e = daily.dropna(); out = {}; prev = float(e.iloc[0])
    for y, g in e.groupby(e.index.year):
        out[int(y)] = {"ending": float(g.iloc[-1]), "net": float(g.iloc[-1] - prev),
                       "return_pct": float((g.iloc[-1] / prev - 1) * 100)}
        prev = float(g.iloc[-1])
    return out


def bridge(base, arm):
    b = base["trades"].copy(); a = arm["trades"].copy()
    for x in (b, a):
        if len(x):
            x["key"] = pd.to_datetime(x["signal_dt"]).astype(str) + "|" + x["sleeve"].astype(str)
            x["module"] = x["sleeve"].astype(str)
    bm = {r.key: r for r in b.itertuples()} if len(b) else {}
    am = {r.key: r for r in a.itertuples()} if len(a) else {}
    per_mod = {"B": {"exit": 0., "qty": 0., "skip": 0., "nets": []},
               "ORB": {"exit": 0., "qty": 0., "skip": 0., "nets": []}}
    matched = 0; skipped = 0.; extra = 0.
    for k, br in bm.items():
        ar = am.get(k); mod = str(br.module)
        if ar is None:
            skipped += -float(br.net); per_mod[mod]["skip"] += -float(br.net); continue
        matched += 1
        bpl = float(br.net) / int(br.size); apl = float(ar.net) / int(ar.size)
        ex = int(br.size) * (apl - bpl); qe = (int(ar.size) - int(br.size)) * apl
        per_mod[mod]["exit"] += ex; per_mod[mod]["qty"] += qe
        per_mod[mod]["nets"].append(float(ar.net) - float(br.net))
    for k, ar in am.items():
        if k not in bm: extra += float(ar.net)
    def open_mtm(res):
        tot = 0.
        for p in res.get("open_positions", []):
            if p.get("kind") != "MNQ": continue
            tot += (float(p["last_close"]) - float(p["entry"])) * spec("MNQ")["point_value"] * int(p["qty"]) - float(p["entry_fee"])
        return tot
    delta = float(arm["ending_equity"] - base["ending_equity"])
    exit_eff = sum(v["exit"] for v in per_mod.values()); qty_eff = sum(v["qty"] for v in per_mod.values())
    open_diff = open_mtm(arm) - open_mtm(base)
    resid = delta - (exit_eff + qty_eff + skipped + extra + open_diff)
    all_nets = [n for v in per_mod.values() for n in v["nets"]]
    all_nets_sorted = sorted(all_nets, reverse=True)
    direct = sum(all_nets); ex5 = direct - sum(all_nets_sorted[:5]) if len(all_nets_sorted) >= 5 else direct
    return {"matched": matched, "exit_effect": exit_eff, "qty_effect": qty_eff, "skipped": skipped,
            "extra": extra, "open_mtm_diff": open_diff, "residual": resid, "end_delta": delta,
            "per_module": {m: {k: v for k, v in d.items() if k != "nets"} for m, d in per_mod.items()},
            "direct_increment": direct, "ex_best5_direct": ex5,
            "best5_sum": sum(all_nets_sorted[:5]) if len(all_nets_sorted) >= 5 else direct}


def drawdown_interval(daily, peak=None, trough=None):
    peak = peak or daily.idxmax(); trough = trough or daily.loc[peak:].idxmin()
    return peak, trough


def bootstrap_ci(base_daily, arm_daily, block=20, n=10000, seed=20261213):
    b = base_daily.dropna(); a = arm_daily.dropna()
    assert b.index.equals(a.index), "bootstrap indices must align"
    rb = b.pct_change().dropna().to_numpy(); ra = a.pct_change().dropna().to_numpy()
    assert len(rb) == len(ra) == 1666, (len(rb), len(ra))
    N = 1666; rng = np.random.RandomState(seed); nb = int(math.ceil(N / block))
    md = np.empty(n); dd = np.empty(n)
    base_dd = float((b / b.cummax() - 1).min() * 100); arm_dd = float((a / a.cummax() - 1).min() * 100)
    for i in range(n):
        starts = rng.randint(0, N, nb)
        idx = np.concatenate([[(s + k) % N for k in range(block)] for s in starts])[:N]
        md[i] = (ra[idx].mean() - rb[idx].mean()) * 252 * 100
        eqb = np.cumprod(1 + rb[idx]); eqa = np.cumprod(1 + ra[idx])
        dd[i] = ((eqa / np.maximum.accumulate(eqa) - 1).min()
                 - (eqb / np.maximum.accumulate(eqb) - 1).min()) * 100
    return {"point_mean_ann_diff_pp": float((a.pct_change().dropna().mean() - b.pct_change().dropna().mean()) * 252 * 100),
            "point_dd_improve_pp": float(abs(base_dd) - abs(arm_dd)),
            "mean_ann_diff_pp": float(np.mean(md)), "mean_ci": [float(np.percentile(md, 2.5)), float(np.percentile(md, 97.5))],
            "dd_improve_pp": float(np.mean(dd)), "dd_ci": [float(np.percentile(dd, 2.5)), float(np.percentile(dd, 97.5))],
            "n_returns": N, "block": block, "n_boot": n, "seed": seed}


def gate(m, b):
    cg = m["cagr_pct"] - b["cagr_pct"]; dc = abs(m["max_dd_daily_pct"]) - abs(b["max_dd_daily_pct"])
    return {"double_opt": bool(cg > 0 and dc < 0), "return_type": bool(cg >= 2.0 and dc <= 1.0),
            "defense": bool(-dc >= 3.0 and cg >= -2.0), "cagr_gain_pp": float(cg), "dd_change_pp": float(dc)}


def main(run_id="round1_20261213_r2"):
    d = common.CACHE_ROOT / run_id; d.mkdir(parents=True, exist_ok=True); t0 = time.time()
    f = feed(); costs = {"base": (1., 1.), "double": (2., 2.)}
    res = {}
    for arm, sc in ARMS.items():
        for tag, c in costs.items():
            res[f"{arm}__{tag}"] = run(f, sc, c)
    base = res["baseline__base"]; bd = res["baseline__double"]
    ref_d = pd.read_csv(common.L_CACHE / "baseline_daily.csv", index_col=0, parse_dates=True)["equity"]
    ref_t = pd.read_csv(common.L_CACHE / "baseline_trades.csv")
    p0 = {"trades": len(base["trades"]), "daily": len(base["daily"]),
          "ending": float(base["daily"].iloc[-1]),
          "daily_diff": float((base["daily"].reindex(ref_d.index) - ref_d).abs().max()),
          "trade_keys": bool(len(base["trades"]) == len(ref_t)),
          "trade_net_diff": float(np.max(np.abs(base["trades"]["net"].to_numpy() - ref_t["net"].to_numpy())))}
    assert p0["trades"] == 600 and p0["daily"] == 1667 and abs(p0["ending"] - 471099.42074419215) <= 0.01
    assert p0["daily_diff"] <= 0.01 and p0["trade_net_diff"] <= 0.01
    # R2 final double baseline comparison (read-only)
    r2d = common.CACHE_ROOT.parent / "mnq_r2_20261213/round1_20261213_r3"
    r2cmp = {}
    if (r2d / "supp_b0_double_daily.csv").exists():
        r2daily = pd.read_csv(r2d / "supp_b0_double_daily.csv", index_col=0, parse_dates=True)["equity"]
        r2t = pd.read_csv(r2d / "supp_b0_double_trades.csv")
        r2cmp = {"daily_max_abs_diff": float(np.max(np.abs(bd["daily"].reindex(r2daily.index) - r2daily))),
                 "trade_net_max_abs_diff": float(np.max(np.abs(bd["trades"]["net"].to_numpy() - r2t["net"].to_numpy()))) if len(bd["trades"]) == len(r2t) else 9,
                 "n": [len(bd["trades"]), len(r2t)]}
    rows = []; annual = {}; bridges = {}; boot = {}
    from r3_postprocess import build_indices, shared_bootstrap
    shared_idx = build_indices()
    for arm in ARMS:
        for tag in ("base", "double"):
            k = f"{arm}__{tag}"; r = res[k]; m = metrics(r)
            b = base if tag == "base" else bd; g = gate(m, metrics(b))
            rows.append({"account": k, "arm": arm, "cost": tag, "r3b": arm in R3B, **m, **g})
            annual[k] = annual_table(r["daily"])
            if arm != "baseline":
                bridges[k] = bridge(b, r); boot[k] = shared_bootstrap(b["daily"], r["daily"], shared_idx)
    acc = pd.DataFrame(rows); acc.to_csv(d / "accounts_all.csv", index=False)
    common.json_write(d / "annual.json", annual)
    common.json_write(d / "bridges.json", bridges)
    common.json_write(d / "bootstrap.json", boot)
    # gates from base only; non-dominated includes baseline
    base_acc = acc[acc["cost"] == "base"].copy()
    gated = base_acc[(base_acc[["double_opt", "return_type", "defense"]].any(axis=1))]["account"].tolist()
    non_dom = []
    for _, r in base_acc.iterrows():
        dom = any((o["cagr_pct"] >= r["cagr_pct"] and abs(o["max_dd_daily_pct"]) <= abs(r["max_dd_daily_pct"])
                   and (o["cagr_pct"] > r["cagr_pct"] or abs(o["max_dd_daily_pct"]) < abs(r["max_dd_daily_pct"])))
                  for _, o in base_acc.iterrows())
        if not dom: non_dom.append(r["account"])
    if "baseline__base" not in non_dom:
        non_dom.insert(0, "baseline__base")
    common.json_write(d / "gates.json", {"gated_base": gated, "non_dominated": non_dom,
                                         "r3b_arms": sorted(R3B), "baseline": base_acc[base_acc.arm == "baseline"].iloc[0].to_dict()})
    # extra validation set
    extra_arms = ["baseline"] + [g.split("__")[0] for g in gated] + \
                 ["B_T", "B_W", "ORB_W", "B_C", "ORB_C", "combo_WC", "ORB_H",
                  "ORB_C3", "ORB_C4", "unified_C3", "unified_C4"]
    extra_arms = list(dict.fromkeys(extra_arms))
    seg_rows = []; mar_rows = []
    for arm in extra_arms:
        sc = ARMS[arm]
        for start, end, name in (("2020-04-27", "2022-12-31", "seg2020_22"),
                                 ("2023-01-03", "2026-12-10", "seg2023_26")):
            r = run(f, sc, start=start, end=end); m = metrics(r)
            seg_rows.append({"account": f"{arm}__{name}", "arm": arm, "segment": name, **m})
            r["trades"].to_csv(d / f"seg_trades_{arm}__{name}.csv", index=False)
            r["orders"].to_csv(d / f"seg_orders_{arm}__{name}.csv", index=False)
            r["daily"].rename("equity").to_csv(d / f"seg_daily_{arm}__{name}.csv", index_label="dt")
        rm = run(f, sc, margin=1.5); mar_rows.append({"account": f"{arm}__margin1.5", "arm": arm, **metrics(rm)})
        rm["trades"].to_csv(d / f"margin_trades_{arm}.csv", index=False)
        rm["orders"].to_csv(d / f"margin_orders_{arm}.csv", index=False)
        rm["daily"].rename("equity").to_csv(d / f"margin_daily_{arm}.csv", index_label="dt")
    pd.DataFrame(seg_rows).to_csv(d / "segments.csv", index=False)
    pd.DataFrame(mar_rows).to_csv(d / "margin_1p5.csv", index=False)
    # B_T seven-trigger attribution
    bt = pd.read_csv(d / "trades_B_T__base.csv") if (d / "trades_B_T__base.csv").exists() else None
    if bt is None:
        bt = res["B_T__base"]["trades"].copy()
    t7 = bt[bt["reason"] == "T_EXIT"].copy()
    base_bt = res["baseline__base"]["trades"].copy()
    base_bt["key"] = pd.to_datetime(base_bt["signal_dt"]).astype(str) + "|" + base_bt["sleeve"].astype(str)
    m7 = []
    for r in t7.itertuples():
        key = f"{pd.Timestamp(r.signal_dt)}|{r.sleeve}"
        b = base_bt[base_bt["key"] == key]
        base_net = float(b["net"].iloc[0]) if len(b) else np.nan
        m7.append({"signal_dt": str(r.signal_dt), "sleeve": r.sleeve, "size": int(r.size),
                   "net": float(r.net), "base_net": base_net, "delta": float(r.net) - base_net if np.isfinite(base_net) else np.nan})
    t7df = pd.DataFrame(m7)
    t7df.to_csv(d / "bt_seven_triggers.csv", index=False)
    max_gain_share = float(t7df["net"].max() / t7df["net"].sum()) if len(t7df) and t7df["net"].sum() else np.nan
    common.json_write(d / "bt_seven_summary.json", {"n": int(len(t7df)), "net_sum": float(t7df["net"].sum()),
                                                    "max_gain": float(t7df["net"].max()) if len(t7df) else np.nan,
                                                    "max_gain_share": max_gain_share,
                                                    "rows": m7})
    # save all ledgers
    for k, r in res.items():
        r["trades"].to_csv(d / f"trades_{k}.csv", index=False)
        r["orders"].to_csv(d / f"orders_{k}.csv", index=False)
        r["daily"].rename("equity").to_csv(d / f"daily_{k}.csv", index_label="dt")
        pd.DataFrame(r["signals"]).to_csv(d / f"signals_{k}.csv", index=False)
    summary = {"run_id": run_id, "seconds": round(time.time() - t0, 1), "accounts": int(len(acc)),
               "arms": list(ARMS), "r3b_arms": sorted(R3B), "gated_base": gated,
               "non_dominated": non_dom, "extra_validation_arms": extra_arms,
               "p0": p0, "r2_double_compare": r2cmp,
               "baseline": metrics(base), "baseline_double": metrics(bd),
               "bt_seven": {"n": int(len(t7df)), "net_sum": float(t7df["net"].sum()),
                            "max_gain_share": max_gain_share}}
    common.json_write(d / "summary.json", summary)
    hashes = {str(p.relative_to(d)): common.sha256_file(p) for p in sorted(d.rglob("*"))
              if p.is_file() and p.name != "checksums.sha256"}
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": hashes, "summary": summary})
    lines = [f"{common.sha256_file(p)}  {p.relative_to(d)}" for p in sorted(d.rglob("*"))
             if p.is_file() and p.name != "checksums.sha256"]
    (d / "checksums.sha256").write_text("\n".join(lines) + "\n")
    print(json.dumps({"run_id": run_id, "seconds": summary["seconds"], "accounts": len(acc),
                      "p0": p0, "r2": r2cmp, "gated": gated, "non_dom": non_dom,
                      "bt7": summary["bt_seven"]}, indent=2, ensure_ascii=False, default=str)[:4000])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261213_r2")
