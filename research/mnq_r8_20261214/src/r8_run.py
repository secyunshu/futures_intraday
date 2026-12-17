"""R8: fixed reproduction/stress/restarts for HALF_FAIL."""
from __future__ import annotations
import json, sys, time
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, r2_metrics, mnq_baseline as B, r7_levels
from common import CACHE_ROOT

RUN = "round1_20261214"
FULL = {"B0": {}, "HALF_FAIL": {"fail": {"ORB"}, "partial": {"ORB"}},
        "ORB_C3": {"sleeve": {"ORB": {"risk_pct": 0.03}}}}
STRESS = {"B0_STRESS": {}, "HALF_STRESS": {"fail": {"ORB"}, "partial": {"ORB"}},
          "ORB_C3_STRESS": {"sleeve": {"ORB": {"risk_pct": 0.03}}}}
CAP = {"B0_CAP3": {}, "HALF_CAP3": {"fail": {"ORB"}, "partial": {"ORB"}},
       "ORB_C3_CAP3": {"sleeve": {"ORB": {"risk_pct": 0.03}}}}
DELAY = {"HALF_DELAY": {"fail": {"ORB"}, "partial": {"ORB"}, "delay": 1}}


def cfg(*, levels=None, fail=frozenset(), partial=frozenset(), sleeve=None, commission=1.0, slip=1.0,
        margin=1.0, max_qty=None, delay=0, trade_start=None):
    return lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A", leg_exit_label="16:00",
                             allow_b0=True, breakout_levels=levels, exit_fail_modules=frozenset(fail),
                             partial_modules=frozenset(partial), sleeve_cfg=sleeve,
                             commission_mult=commission, slip_mult=slip, margin_mult=margin,
                             max_qty=max_qty, partial_delay_bars=delay, trade_start=trade_start)


def run(f, **kw):
    return lab_engine.run_case(f, None, cfg(**kw), arm="B0", with_leg=False,
                               commission_mult=kw.get("commission", 1.0), slip_ticks=kw.get("slip", 1.0),
                               margin_mult=kw.get("margin", 1.0))


def metrics(res, start=None):
    d = res["daily"]
    if start is not None:
        d = d[d.index >= pd.Timestamp(start)]
    m = r2_metrics.account_metrics(d); tr = res["trades"]
    if start is not None:
        tr = tr[pd.to_datetime(tr["exit_dt"]) >= pd.Timestamp(start)]
    mk = res["marks"]["value"].astype(float)
    if start is not None: mk = mk[mk.index >= pd.Timestamp(start)]
    sig = tr.groupby("signal_dt")["net"].sum() if len(tr) else pd.Series(dtype=float)
    return {"trades": int(len(tr)), "signals": int(tr["signal_dt"].nunique()) if len(tr) else 0,
            "ending": float(d.iloc[-1]), "cagr_pct": float(m.get("cagr_pct", np.nan)),
            "max_dd_pct": float(m.get("max_dd_pct", np.nan)),
            "max_dd_15m_pct": float((mk / mk.cummax() - 1).min() * 100) if len(mk) else np.nan,
            "sharpe": float(m.get("sharpe", np.nan)), "worst5": float(m.get("worst5_mean_ret", np.nan)),
            "worst_trade": float(sig.min()) if len(sig) else np.nan,
            "actual_return_pct": float((d.iloc[-1] / 50000.0 - 1) * 100) if len(d) else np.nan,
            "days": int(len(d))}


def main(run_id=RUN):
    t0 = time.time(); d = CACHE_ROOT / run_id; d.mkdir(parents=True, exist_ok=True)
    reg = B.regime_series(); adj = B.adjusted(); raw = B.raw_bars(); mnq = feeds.build_mnq_feed(reg, None, raw.close)
    b0 = run(mnq); p0 = {"trades": len(b0["trades"]), "daily": len(b0["daily"]), "ending": float(b0["daily"].iloc[-1])}
    assert p0["trades"] == 600 and p0["daily"] == 1667 and abs(p0["ending"] - 471099.42074419215) <= 0.01
    levels, cand = r7_levels.candidate_levels(adj, mnq)
    assert all(cand["above"]); cand.to_csv(d / "candidates.csv", index=False)
    pd.DataFrame([{"signal_dt": k, "L": v} for k, v in levels.items()]).to_csv(d / "breakout_levels.csv", index=False)
    res = {}
    for group, comm, marg, cap, delay in (("FULL", 1.0, 1.0, None, 0), ("STRESS", 2.0, 1.5, None, 0),
                                          ("CAP", 1.0, 1.0, 3, 0), ("DELAY", 1.0, 1.0, None, 1)):
        arms = FULL if group == "FULL" else (STRESS if group == "STRESS" else (CAP if group == "CAP" else DELAY))
        for name, kw in arms.items():
            r = run(mnq, levels=levels, commission=comm, slip=comm, margin=marg, max_qty=cap, delay=delay,
                    fail=kw.get("fail", frozenset()), partial=kw.get("partial", frozenset()), sleeve=kw.get("sleeve"))
            res[name] = r
            r["trades"].to_csv(d / f"{name}_trades.csv", index=False)
            r["orders"].to_csv(d / f"{name}_orders.csv", index=False)
            r["daily"].rename("equity").to_csv(d / f"{name}_daily.csv", index_label="dt")
            pd.DataFrame(r["signals"]).to_csv(d / f"{name}_signals.csv", index=False)
    rows = []
    for name, r in res.items(): rows.append({"account": name, **metrics(r)})
    pd.DataFrame(rows).to_csv(d / "accounts_all.csv", index=False)
    # 7 restart groups x B0/HALF_FAIL/ORB_C3
    from datagate import full_sessions
    cal = pd.DatetimeIndex(full_sessions())
    starts = [pd.Timestamp("2020-04-27")]
    for y in range(2021, 2027):
        cands = [s for s in cal if s.year == y and s >= pd.Timestamp("2020-04-27")]
        starts.append(pd.Timestamp(cands[0]))
    rr = []
    for s in starts:
        for name, kw in FULL.items():
            r = run(mnq, levels=levels, trade_start=s, fail=kw.get("fail", frozenset()),
                    partial=kw.get("partial", frozenset()), sleeve=kw.get("sleeve"))
            m = metrics(r, start=s)
            tr = r["trades"]; tr = tr[pd.to_datetime(tr["exit_dt"]) >= s]
            ntrig = int(tr["reason"].isin(["HALF_FAIL_PARTIAL", "LFAIL"]).sum()) if name == "HALF_FAIL" else 0
            rr.append({"start": str(s.date()), "account": name, **m, "trigger_rows": ntrig})
            r["trades"].to_csv(d / f"restart_{s.date()}_{name}_trades.csv", index=False)
            prev = cal[cal < s][-1]
            dd0 = r["daily"]; dd0 = dd0[dd0.index >= s]
            anchor = pd.concat([pd.Series([50000.0], index=[prev]), dd0]).rename("equity")
            anchor.to_csv(d / f"restart_{s.date()}_{name}_daily.csv", index_label="dt")
    pd.DataFrame(rr).to_csv(d / "restarts.csv", index=False)
    # R7 final comparison
    r7 = common.CACHE_ROOT.parent / "mnq_r7_20261214/round1_20261214_r4"
    cmp = {}
    for name, r7n in (("B0", "B0"), ("HALF_FAIL", "HALF_FAIL"), ("ORB_C3", "ORB_C3")):
        rt = pd.read_csv(r7 / f"{r7n}__base_trades.csv"); rd = pd.read_csv(r7 / f"{r7n}__base_daily.csv", index_col=0, parse_dates=True)["equity"]
        mine = res[name]["trades"]; md = res[name]["daily"]
        cols = ["entry", "exit", "stop", "size", "entry_fee", "exit_fee", "net"]
        ok = len(rt) == len(mine)
        cmp[name] = {"n": [len(rt), len(mine)], "max_abs": {c: float(np.max(np.abs(rt[c].to_numpy() - mine[c].to_numpy()))) if ok else 9 for c in cols},
                     "daily_max_abs": float(np.max(np.abs(rd.to_numpy() - md.reindex(rd.index).to_numpy()))) if rd.index.equals(md.index) else 9,
                     "times": bool(ok and all((pd.to_datetime(rt[c]).to_numpy() == pd.to_datetime(mine[c]).to_numpy()).all() for c in ("signal_dt", "entry_dt", "exit_dt"))),
                     "reasons": bool(ok and (rt["reason"].astype(str).to_numpy() == mine["reason"].astype(str).to_numpy()).all())}
    summary = {"run_id": run_id, "seconds": round(time.time() - t0, 1), "p0": p0, "levels": len(levels),
               "candidates": len(cand), "accounts": len(res), "restarts": len(rr), "r7_compare": cmp,
               "starts": [str(s.date()) for s in starts]}
    common.json_write(d / "summary.json", summary)
    hashes = {str(p.relative_to(d)): common.sha256_file(p) for p in sorted(d.rglob("*")) if p.is_file() and p.name != "checksums.sha256"}
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": hashes, "summary": summary})
    (d / "checksums.sha256").write_text("\n".join(f"{common.sha256_file(p)}  {p.relative_to(d)}" for p in sorted(d.rglob("*")) if p.is_file() and p.name != "checksums.sha256") + "\n")
    print(json.dumps({"p0": p0, "seconds": summary["seconds"], "accounts": len(res), "restarts": len(rr),
                      "r7": {k: {"n": v["n"], "max": round(max(v["max_abs"].values()), 6), "daily": round(v["daily_max_abs"], 6)} for k, v in cmp.items()}}, indent=2)[:3000])


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else RUN)
