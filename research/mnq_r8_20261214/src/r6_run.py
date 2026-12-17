"""R6: breakout-failure exits (ORB/B/both) + time control, 5 accounts x 5 scenarios."""
from __future__ import annotations
import json, math, sys, time
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, r2_metrics, mnq_baseline as B, r6_levels
from common import CACHE_ROOT

RUN = "round1_20261214_r2"; SEGS = {"seg2020_22": ("2020-04-27", "2022-12-31"),
                                 "seg2023_26": ("2023-01-03", "2026-12-10")}


def cfg(*, levels=None, fail_modules=frozenset(), time_control=False, commission=1.0, slip=1.0, margin=1.0):
    return lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                             leg_exit_label="16:00", allow_b0=True,
                             breakout_levels=levels, exit_fail_modules=frozenset(fail_modules),
                             time_control=time_control, commission_mult=commission,
                             slip_mult=slip, margin_mult=margin)


def run(f, **kw):
    return lab_engine.run_case(f, None, cfg(**kw), arm="B0", with_leg=False,
                               commission_mult=kw.get("commission", 1.0),
                               slip_ticks=kw.get("slip", 1.0),
                               margin_mult=kw.get("margin", 1.0))


def metrics(res):
    d = res["daily"]; m = r2_metrics.account_metrics(d); tr = res["trades"]
    mk = res["marks"]["value"].astype(float)
    return {"trades": int(len(tr)), "ending": float(d.iloc[-1]), "cagr_pct": float(m.get("cagr_pct", np.nan)),
            "max_dd_pct": float(m.get("max_dd_pct", np.nan)),
            "max_dd_15m_pct": float((mk / mk.cummax() - 1).min() * 100) if len(mk) else np.nan,
            "sharpe": float(m.get("sharpe", np.nan)), "worst5": float(m.get("worst5_mean_ret", np.nan)),
            "worst_trade": float(tr["net"].min()) if len(tr) else np.nan,
            "actual_return_pct": float((d.iloc[-1] / d.iloc[0] - 1) * 100), "days": int(len(d))}


def attribution(base, acc):
    b = base["trades"].copy(); a = acc["trades"].copy()
    b["key"] = pd.to_datetime(b["signal_dt"]).astype(str); a["key"] = pd.to_datetime(a["signal_dt"]).astype(str)
    bm = {r.key: r for r in b.itertuples()}; am = {r.key: r for r in a.itertuples()}
    direct = 0.0; path = 0.0; skip = 0.0; matched = 0
    for k, br in bm.items():
        ar = am.get(k)
        if ar is None: skip += -float(br.net); continue
        matched += 1
        apl = float(ar.net) / int(ar.size); bpl = float(br.net) / int(br.size)
        direct += int(br.size) * (apl - bpl)
        path += (int(ar.size) - int(br.size)) * apl
    extra = sum(float(ar.net) for k, ar in am.items() if k not in bm)
    end = float(acc["ending_equity"] - base["ending_equity"])
    return {"matched": matched, "direct_exit": direct, "size_path": path, "skipped": skip, "extra": extra,
            "end_diff": end, "path_residual": end - direct - path - skip - extra}


def annual(daily):
    e = daily.dropna(); out = {}; prev = float(e.iloc[0])
    for y, g in e.groupby(e.index.year):
        out[int(y)] = float(g.iloc[-1] - prev); prev = float(g.iloc[-1])
    return out


def main(run_id=RUN):
    t0 = time.time(); run_dir = CACHE_ROOT / run_id; run_dir.mkdir(parents=True, exist_ok=True)
    reg = B.regime_series(); adj = B.adjusted(); raw = B.raw_bars()
    mnq = feeds.build_mnq_feed(reg, None, raw.close)
    b0 = run(mnq)
    p0 = {"trades": len(b0["trades"]), "daily": len(b0["daily"]), "ending": float(b0["daily"].iloc[-1])}
    assert p0["trades"] == 600 and p0["daily"] == 1667 and abs(p0["ending"] - 471099.42074419215) <= 0.01
    lv = r6_levels.levels_for_signals(adj, b0["trades"][["signal_dt", "sleeve"]])
    bad = sum(1 for v in lv.values() if not v["above"])
    assert bad == 0, f"signals not above L: {bad}"
    levels = {k: v["L"] for k, v in lv.items() if np.isfinite(v["L"])}
    lrows = [{"signal_dt": k, **v} for k, v in lv.items()]
    pd.DataFrame(lrows).to_csv(run_dir / "breakout_levels.csv", index=False)
    ACC = {"B0": dict(levels=levels), "ORB_FAIL": dict(levels=levels, fail_modules={"ORB"}),
           "B_FAIL": dict(levels=levels, fail_modules={"B"}), "BOTH_FAIL": dict(levels=levels, fail_modules={"B", "ORB"}),
           "TIME_CONTROL": dict(levels=levels, time_control=True)}
    results = {}
    for name, kw in ACC.items():
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            f = mnq
            if scen.startswith("seg"):
                a, b = SEGS[scen]; f = mnq[(mnq.index >= pd.Timestamp(a)) & (mnq.index <= pd.Timestamp(b) + pd.Timedelta(hours=16))]
            comm = 2.0 if scen == "double" else 1.0; slip = 2.0 if scen == "double" else 1.0
            marg = 1.5 if scen == "margin1p5" else 1.0
            res = run(f, commission=comm, slip=slip, margin=marg, **kw)
            results[f"{name}__{scen}"] = res
            res["trades"].to_csv(run_dir / f"{name}__{scen}_trades.csv", index=False)
            res["orders"].to_csv(run_dir / f"{name}__{scen}_orders.csv", index=False)
            res["daily"].rename("equity").to_csv(run_dir / f"{name}__{scen}_daily.csv", index_label="dt")
            pd.DataFrame(res["signals"]).to_csv(run_dir / f"{name}__{scen}_signals.csv", index=False)
    rows = []
    for k, res in results.items():
        n, scen = k.split("__"); m = metrics(res); bm = metrics(results[f"B0__{scen}"])
        rows.append({"account": k, "arm": n, "scenario": scen, **m,
                     "cagr_gain_pp": m["cagr_pct"] - bm["cagr_pct"],
                     "dd_change_pp": abs(m["max_dd_pct"]) - abs(bm["max_dd_pct"])})
    acc = pd.DataFrame(rows); acc.to_csv(run_dir / "accounts_all.csv", index=False)
    attr = {}
    for n in ACC:
        if n == "B0": continue
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            attr[f"{n}__{scen}"] = attribution(results[f"B0__{scen}"], results[f"{n}__{scen}"])
    common.json_write(run_dir / "attribution.json", attr)
    # exit diagnostics: fail triggers / stop savings / missed rebound
    diag = {}
    for n in ("ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"):
        tr = results[f"{n}__base"]["trades"].copy(); b = results["B0__base"]["trades"].copy()
        b["key"] = pd.to_datetime(b["signal_dt"]).astype(str); tr["key"] = pd.to_datetime(tr["signal_dt"]).astype(str)
        m = tr.merge(b[["key", "reason", "net", "exit_dt"]], on="key", suffixes=("", "_b"))
        fail = m[m["reason"].isin(["LFAIL", "TIMECTRL"])]
        diag[n] = {"fail_exits": int(len(fail)), "fail_net": float(fail["net"].sum()),
                   "baseline_same_net": float(fail["net_b"].sum()),
                   "direct_fail": float((fail["net"] - fail["net_b"]).sum()),
                   "baseline_stops_on_fail": int((fail["reason_b"] == "STOP").sum()),
                   "early_vs_next": int((fail["reason_b"] == "NEXT_0930").sum()),
                   "trigger_rate": float(len(fail) / len(tr)) if len(tr) else 0.0}
    common.json_write(run_dir / "exit_diag.json", diag)
    # annual and ex-best5 direct effect
    ann = {k: annual(v["daily"]) for k, v in results.items()}
    common.json_write(run_dir / "annual.json", ann)
    ex = {}
    for n in ("ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"):
        direct = []
        b = results["B0__base"]["trades"]; a = results[f"{n}__base"]["trades"]
        bm = b.set_index(pd.to_datetime(b["signal_dt"]).astype(str)); am = a.set_index(pd.to_datetime(a["signal_dt"]).astype(str))
        by_reason = {"STOP": [], "NEXT_0930": []}
        for k in bm.index.intersection(am.index):
            br = bm.loc[k]; ar = am.loc[k]
            d = int(br["size"]) * (float(ar["net"]) / int(ar["size"]) - float(br["net"]) / int(br["size"]))
            direct.append(d)
            if str(br["reason"]) in by_reason: by_reason[str(br["reason"])].append(d)
        pos = sorted([x for x in direct if x > 0], reverse=True)
        ex[n] = {"direct": float(sum(direct)), "ex_best5": float(sum(direct) - sum(pos[:5])),
                 "direct_by_b0_reason": {k: {"n": len(v), "sum": float(sum(v)),
                                               "ex_best5": float(sum(v) - sum(sorted([x for x in v if x > 0], reverse=True)[:5]))}
                                          for k, v in by_reason.items()}}
    common.json_write(run_dir / "direct_effects.json", ex)
    # baseline R5 compare
    r5 = common.CACHE_ROOT.parent / "mnq_r5_20261214/round1_20261214_r2"
    cmp = {}
    for tag in ("base", "double"):
        rt = pd.read_csv(r5 / f"B0__{tag}_trades.csv"); rd = pd.read_csv(r5 / f"B0__{tag}_daily.csv", index_col=0, parse_dates=True)["equity"]
        rt2 = results[f"B0__{tag}"]["trades"]; rd2 = results[f"B0__{tag}"]["daily"]
        cols = ["entry", "exit", "stop", "size", "entry_fee", "exit_fee", "net"]
        cmp[tag] = {"n": [len(rt), len(rt2)],
                    "max_abs": {c: float(np.max(np.abs(rt[c].to_numpy() - rt2[c].to_numpy()))) if len(rt) == len(rt2) else 9 for c in cols},
                    "daily_max_abs": float(np.max(np.abs(rd.to_numpy() - rd2.reindex(rd.index).to_numpy()))) if rd.index.equals(rd2.index) else 9}
    summary = {"run_id": run_id, "seconds": round(time.time() - t0, 1), "p0": p0,
               "levels_checked": len(lv), "levels_below": int(bad), "accounts": int(len(acc)),
               "r5_compare": cmp, "exit_diag": diag, "direct_effects": ex,
               "note": "exit-only experiments; L frozen at signal from original RTH"}
    common.json_write(run_dir / "summary.json", summary)
    hashes = {str(p.relative_to(run_dir)): common.sha256_file(p) for p in sorted(run_dir.rglob("*")) if p.is_file() and p.name != "checksums.sha256"}
    common.json_write(run_dir / "manifest.json", {"run_id": run_id, "hashes": hashes, "summary": summary})
    lines = [f"{common.sha256_file(p)}  {p.relative_to(run_dir)}" for p in sorted(run_dir.rglob("*")) if p.is_file() and p.name != "checksums.sha256"]
    (run_dir / "checksums.sha256").write_text("\n".join(lines) + "\n")
    print(json.dumps({"run_id": run_id, "seconds": summary["seconds"], "p0": p0,
                      "levels": summary["levels_checked"], "accounts": len(acc), "r5": cmp,
                      "diag": diag}, indent=2, ensure_ascii=False, default=str)[:4000])


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else RUN)
