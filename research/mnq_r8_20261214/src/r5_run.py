"""R5: PIT risk states + selective halving, 8 accounts x 5 scenarios (40 native accounts)."""
from __future__ import annotations
import json, math, sys, time
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, r2_metrics, mnq_baseline as B, r5_states
from common import CACHE_ROOT

RUN = "round1_20261214"
RISK = {"ORB_C3": {"ORB": {"risk_pct": 0.03}}}


def cfg(*, halve_days=frozenset(), halve_signals=None, halve_modules=frozenset({"B", "ORB"}),
        sleeve_cfg=None, commission=1.0, slip=1.0, margin=1.0):
    return lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                             leg_exit_label="16:00", allow_b0=True, sleeve_cfg=sleeve_cfg,
                             halve_days=frozenset(halve_days),
                             halve_signals=halve_signals, halve_modules=frozenset(halve_modules),
                             commission_mult=commission, slip_mult=slip, margin_mult=margin)


def run(f, *, halve_days=frozenset(), halve_signals=None, halve_modules=frozenset({"B", "ORB"}),
        sleeve_cfg=None, commission=1.0, slip=1.0, margin=1.0):
    return lab_engine.run_case(f, None, cfg(halve_days=halve_days, halve_signals=halve_signals,
                                           halve_modules=halve_modules, sleeve_cfg=sleeve_cfg,
                                           commission=commission, slip=slip, margin=margin),
                               arm="B0", with_leg=False,
                               commission_mult=commission, slip_ticks=slip, margin_mult=margin)


def _trades(res): return res["trades"]
def metrics(res):
    d = res["daily"]; m = r2_metrics.account_metrics(d); tr = _trades(res)
    marks = res["marks"]["value"].astype(float)
    ret = d.pct_change().dropna()
    return {"trades": int(len(tr)), "ending": float(d.iloc[-1]),
            "cagr_pct": float(m.get("cagr_pct", np.nan)), "max_dd_pct": float(m.get("max_dd_pct", np.nan)),
            "max_dd_15m_pct": float((marks / marks.cummax() - 1).min() * 100) if len(marks) else np.nan,
            "sharpe": float(m.get("sharpe", np.nan)),
            "worst5_mean_ret": float(m.get("worst5_mean_ret", np.nan)),
            "worst_trade": float(tr["net"].min()) if len(tr) else np.nan,
            "actual_return_pct": float((d.iloc[-1] / d.iloc[0] - 1) * 100),
            "days": int(len(d))}


def attribution(base, acc):
    b = base["trades"].copy(); a = acc["trades"].copy()
    b["key"] = pd.to_datetime(b["signal_dt"]).astype(str)
    a["key"] = pd.to_datetime(a["signal_dt"]).astype(str)
    bm = {r.key: r for r in b.itertuples()}; am = {r.key: r for r in a.itertuples()}
    direct = feedback = skipped = 0.0; matched = 0
    for k, br in bm.items():
        ar = am.get(k)
        if ar is None: skipped += -float(br.net); continue
        matched += 1
        apl = float(ar.net) / int(ar.size); bpl = float(br.net) / int(br.size)
        orig = int(getattr(ar, "orig_qty", ar.size))
        direct += (int(ar.size) - orig) * apl
        feedback += (orig - int(br.size)) * apl
    extra = sum(float(ar.net) for k, ar in am.items() if k not in bm)
    end_diff = float(acc["ending_equity"] - base["ending_equity"])
    resid = end_diff - (direct + feedback + skipped + extra)
    return {"end_diff": end_diff, "matched": matched, "direct_reduction": direct,
            "net_feedback": feedback, "skipped": skipped, "extra": extra, "residual": resid}


def bootstrap(base_daily, acc_daily, idx_list):
    b = base_daily.dropna(); a = acc_daily.dropna(); assert b.index.equals(a.index)
    rb = b.pct_change().dropna().to_numpy(); ra = a.pct_change().dropna().to_numpy(); N = len(rb)
    md = np.empty(len(idx_list)); dd = np.empty(len(idx_list))
    for i, idx in enumerate(idx_list):
        md[i] = (ra[idx].mean() - rb[idx].mean()) * 252 * 100
        eb = np.concatenate([[1.0], np.cumprod(1 + rb[idx])]); ea = np.concatenate([[1.0], np.cumprod(1 + ra[idx])])
        dd[i] = ((ea / np.maximum.accumulate(ea) - 1).min() - (eb / np.maximum.accumulate(eb) - 1).min()) * 100
    return {"mean_ann_diff_pp": float(md.mean()), "mean_ci": [float(x) for x in np.percentile(md, [2.5, 97.5])],
            "dd_improve_pp": float(dd.mean()), "dd_ci": [float(x) for x in np.percentile(dd, [2.5, 97.5])],
            "n_returns": N, "block": 20, "n_boot": len(idx_list), "seed": 20261214}


def build_indices(N=1666, block=20, n=10000, seed=20261214):
    rng = np.random.RandomState(seed); nb = int(math.ceil(N / block))
    return [np.concatenate([[(s + k) % N for k in range(block)] for s in rng.randint(0, N, nb)])[:N] for _ in range(n)]


def state_stats(base, acc, flags, modules=("B", "ORB")):
    b = base["trades"][base["trades"]["sleeve"].isin(modules)].copy()
    a = acc["trades"][acc["trades"]["sleeve"].isin(modules)].copy()
    b["key"] = pd.to_datetime(b["signal_dt"]).astype(str); a["key"] = pd.to_datetime(a["signal_dt"]).astype(str)
    am = a.set_index("key"); bm = b.set_index("key")
    cov = halved = 0; effects = {}; sel=[]; unsel=[]
    for k, br in bm.iterrows():
        ts = pd.Timestamp(br["signal_dt"]); on = bool(flags.get(ts, False) or flags.get(ts.normalize(), False))
        if on: cov += 1
        if k not in am.index: continue
        ar = am.loc[k]
        if int(ar["size"]) < int(ar["orig_qty"]):
            halved += 1
            apl = float(ar["net"]) / int(ar["size"])
            effects[k] = (int(ar["size"]) - int(ar["orig_qty"])) * apl
        _risk = float(ar["post_entry_risk_pct"]) if np.isfinite(float(ar["post_entry_risk_pct"])) else float(ar["planned_risk_pct"])
        rec = {"per_lot": float(ar["net"]) / int(ar["size"]), "risk": _risk,
               "stop": bool(ar["reason"] == "STOP"), "net": float(ar["net"]),
               "equity": float(ar["signal_equity"])}
        (sel if on else unsel).append(rec)
    pos = np.sort(np.array([x for x in effects.values() if x > 0]))[::-1]
    worst30 = list(base["trades"].nsmallest(30, "net")["signal_dt"].astype(str)); best30 = list(base["trades"].nlargest(30, "net")["signal_dt"].astype(str))
    w_keys = [k for k in worst30 if k in effects]; b_keys = [k for k in best30 if k in effects]
    def agg(rows):
        if not rows: return {"n":0}
        return {"n": len(rows), "per_lot_mean": float(np.mean([x["per_lot"] for x in rows])),
                "risk_mean": float(np.mean([x["risk"] for x in rows])),
                "stop_rate": float(np.mean([x["stop"] for x in rows])),
                "gt3pct_rate": float(np.mean([x["net"] / x["equity"] < -0.03 for x in rows]))}
    return {"signals": int(len(bm)), "coverage": int(cov), "halved": int(halved),
            "coverage_pct": float(cov / len(bm) * 100) if len(bm) else 0.0,
            "halved_pct": float(halved / len(bm) * 100) if len(bm) else 0.0,
            "direct_sum": float(sum(effects.values())), "direct_ex_best5": float(sum(effects.values()) - pos[:5].sum()),
            "worst30_captured": len(w_keys), "best30_hurt": len(b_keys),
            "worst30_direct": float(sum(effects[k] for k in w_keys)),
            "best30_direct": float(sum(effects[k] for k in b_keys)),
            "selected": agg(sel), "unselected": agg(unsel), "modules": list(modules)}


def gate(m, b):
    cg = m["cagr_pct"] - b["cagr_pct"]; dc = abs(m["max_dd_pct"]) - abs(b["max_dd_pct"])
    return {"double_opt": bool(cg > 0 and dc < 0), "return_type": bool(cg >= 2 and dc <= 1),
            "defense": bool(-dc >= 3 and cg >= -2), "cagr_gain_pp": float(cg), "dd_change_pp": float(dc)}


def main(run_id=RUN):
    t0 = time.time(); run_dir = CACHE_ROOT / run_id; run_dir.mkdir(parents=True, exist_ok=True)
    reg = B.regime_series(); raw = B.raw_bars(); mnq = feeds.build_mnq_feed(reg, None, raw.close)
    sessions = pd.DatetimeIndex(common.xnys().sessions_in_range("2020-04-27", "2026-12-10")).normalize()
    states = r5_states.daily_states(raw, sessions)
    # baseline B0 first for signals
    b0 = run(mnq)
    p0 = {"trades": len(b0["trades"]), "daily": len(b0["daily"]), "ending": float(b0["daily"].iloc[-1])}
    assert p0["trades"] == 600 and p0["daily"] == 1667 and abs(p0["ending"] - 471099.42074419215) <= 0.01
    sigdf = b0["signals"]
    sigs = pd.to_datetime(sigdf.loc[sigdf["outcome"] == "ARMED", "signal_dt"]) if len(sigdf) else []
    imap = r5_states.signal_states(raw, sigs)
    vd = set(states.index[states["VD"]]); vset = set(states.index[states["V"]]); dset = set(states.index[states["D"]])
    for d in (vd, vset, dset): d.clear() if False else None
    vd_days = set(states.index[states["VD"]].date); v_days = set(states.index[states["V"]].date); d_days = set(states.index[states["D"]].date)
    imap_true = {k for k, v in imap.items() if v}
    ACC = {
        "B0": dict(), "ORB_C3": dict(sleeve_cfg=RISK["ORB_C3"]),
        "V": dict(halve_days=v_days), "D": dict(halve_days=d_days), "VD": dict(halve_days=vd_days),
        "I": dict(halve_signals={k: True for k in imap_true}),
        "VD_ORB": dict(halve_days=vd_days, halve_modules={"ORB"}),
        "VD_B": dict(halve_days=vd_days, halve_modules={"B"}),
    }
    segs = {"seg2020_22": ("2020-04-27", "2022-12-31"), "seg2023_26": ("2023-01-03", "2026-12-10")}
    results = {}
    for name, kw in ACC.items():
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            f = mnq
            if scen.startswith("seg"):
                a, b = segs[scen]; f = mnq[(mnq.index >= pd.Timestamp(a)) & (mnq.index <= pd.Timestamp(b) + pd.Timedelta(hours=16))]
            costs = dict(commission=2.0, slip=2.0) if scen == "double" else dict()
            marg = 1.5 if scen == "margin1p5" else 1.0
            res = run(f, commission=costs.get("commission", 1.0), slip=costs.get("slip", 1.0), margin=marg, **kw)
            results[f"{name}__{scen}"] = res
            res["trades"].to_csv(run_dir / f"{name}__{scen}_trades.csv", index=False)
            res["orders"].to_csv(run_dir / f"{name}__{scen}_orders.csv", index=False)
            res["daily"].rename("equity").to_csv(run_dir / f"{name}__{scen}_daily.csv", index_label="dt")
            pd.DataFrame(res["signals"]).to_csv(run_dir / f"{name}__{scen}_signals.csv", index=False)
    # metrics table
    rows = []
    for k, res in results.items():
        name, scen = k.split("__"); m = metrics(res); b = results[f"B0__{scen}"]; bm = metrics(b)
        g = gate(m, bm)
        rows.append({"account": k, "strategy": name, "scenario": scen, **m, **g})
    acc = pd.DataFrame(rows); acc.to_csv(run_dir / "accounts_all.csv", index=False)
    # attribution and state stats vs B0 same scenario
    attr = {}; st = {}
    for name in ACC:
        if name in ("B0", "ORB_C3"): continue
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            k = f"{name}__{scen}"; b = results[f"B0__{scen}"]
            attr[k] = attribution(b, results[k])
            if scen == "base":
                flags = {}
                if name in ("V",): flags = {pd.Timestamp(d): True for d in v_days}
                elif name in ("D",): flags = {pd.Timestamp(d): True for d in d_days}
                elif name.startswith("VD"): flags = {pd.Timestamp(d): True for d in vd_days}
                elif name == "I": flags = {k2: True for k2 in imap_true}
                for d in states.index:
                    if d not in flags: flags[d] = False
                mods = ("ORB",) if name == "VD_ORB" else ("B",) if name == "VD_B" else ("B", "ORB")
                st[name] = state_stats(b, results[k], flags, mods)
    control = state_stats(results["B0__base"], results["ORB_C3__base"], {}, ("B", "ORB"))
    control["compressed"] = control.pop("halved")
    control["note"] = "ORB_C3 is a pre-existing 3% risk-cap control; reductions are cap compression, not state halving"
    common.json_write(run_dir / "attribution.json", attr)
    common.json_write(run_dir / "state_stats.json", st)
    common.json_write(run_dir / "control_stats.json", {"ORB_C3": control})
    states.assign(day=states.index).to_csv(run_dir / "states.csv", index=False)
    # bootstrap full-period accounts (base/double/margin)
    idx = build_indices()
    boot = {}
    for name in ACC:
        for scen in ("base", "double", "margin1p5"):
            k = f"{name}__{scen}"; b = results[f"B0__{scen}"]
            boot[k] = bootstrap(b["daily"], results[k]["daily"], idx)
    common.json_write(run_dir / "bootstrap.json", boot)
    # baseline R3 comparison
    r3 = common.CACHE_ROOT.parent / "mnq_r3_20261213/round1_20261213_r2"
    r3cmp = {}
    for tag, r3tag in (("base", "base"), ("double", "double")):
        rt = pd.read_csv(r3 / f"trades_baseline__{r3tag}.csv"); rd = pd.read_csv(r3 / f"daily_baseline__{r3tag}.csv", index_col=0, parse_dates=True)["equity"]
        rt2 = results[f"B0__{tag}"]["trades"]; rd2 = results[f"B0__{tag}"]["daily"]
        cols = ["entry", "exit", "stop", "size", "entry_fee", "exit_fee", "net"]
        r3cmp[tag] = {"n": [len(rt), len(rt2)],
                      "max_abs": {c: float(np.max(np.abs(rt[c].to_numpy() - rt2[c].to_numpy()))) if len(rt) == len(rt2) else 9 for c in cols},
                      "daily_max_abs": float(np.max(np.abs(rd.to_numpy() - rd2.reindex(rd.index).to_numpy()))) if rd.index.equals(rd2.index) else 9,
                      "times_equal": bool(len(rt) == len(rt2) and all((pd.to_datetime(rt[c]).to_numpy() == pd.to_datetime(rt2[c]).to_numpy()).all() for c in ("signal_dt", "entry_dt", "exit_dt")))}
    summary = {"run_id": run_id, "seconds": round(time.time() - t0, 1), "p0": p0,
               "accounts": int(len(acc)), "states": {"V_days": len(v_days), "D_days": len(d_days),
               "VD_days": len(vd_days), "I_signals": len(imap_true), "signals": len(sigs)},
               "r3_compare": r3cmp, "attribution": attr, "state_stats": st,
               "note": "PIT V/D/VD from prior complete days; I from current path to signal; no OOS"}
    common.json_write(run_dir / "summary.json", summary)
    hashes = {str(p.relative_to(run_dir)): common.sha256_file(p) for p in sorted(run_dir.rglob("*")) if p.is_file() and p.name != "checksums.sha256"}
    common.json_write(run_dir / "manifest.json", {"run_id": run_id, "hashes": hashes, "summary": summary})
    lines = [f"{common.sha256_file(p)}  {p.relative_to(run_dir)}" for p in sorted(run_dir.rglob("*")) if p.is_file() and p.name != "checksums.sha256"]
    (run_dir / "checksums.sha256").write_text("\n".join(lines) + "\n")
    print(json.dumps({"run_id": run_id, "seconds": summary["seconds"], "p0": p0,
                      "accounts": len(acc), "states": summary["states"], "r3": r3cmp},
                     indent=2, ensure_ascii=False, default=str)[:4000])


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else RUN)
