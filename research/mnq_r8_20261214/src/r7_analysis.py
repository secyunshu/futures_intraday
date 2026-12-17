"""R7 supplement: bootstrap, annual, buffers (B0/ORB_FULL intervals), direct ex-best5/year."""
from __future__ import annotations
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
import common
from common import CACHE_ROOT


def boot(a, b, idxs, point_cagr=float("nan")):
    a = a.dropna(); b = b.dropna(); assert a.index.equals(b.index)
    ra = a.pct_change().dropna().to_numpy(); rb = b.pct_change().dropna().to_numpy(); N = len(ra)
    md = np.empty(len(idxs)); dd = np.empty(len(idxs))
    for i, idx in enumerate(idxs):
        md[i] = (ra[idx].mean() - rb[idx].mean()) * 252 * 100
        ea = np.concatenate([[1.0], np.cumprod(1 + ra[idx])]); eb = np.concatenate([[1.0], np.cumprod(1 + rb[idx])])
        dd[i] = ((ea / np.maximum.accumulate(ea) - 1).min() - (eb / np.maximum.accumulate(eb) - 1).min()) * 100
    bdd = float((b / b.cummax() - 1).min() * 100); add = float((a / a.cummax() - 1).min() * 100)
    return {"point_cagr_diff_pp": float(point_cagr),
            "point_mean_ann_diff_pp": float((ra.mean() - rb.mean()) * 252 * 100),
            "point_dd_improve_pp": float(add - bdd),
            "mean_ann_diff_pp": float(md.mean()), "mean_ci": [float(x) for x in np.percentile(md, [2.5, 97.5])],
            "dd_improve_pp": float(dd.mean()), "dd_ci": [float(x) for x in np.percentile(dd, [2.5, 97.5])],
            "n_returns": N, "block": 20, "n_boot": len(idxs), "seed": 20261214}


def indices(N=1666, block=20, n=10000, seed=20261214):
    rng = np.random.RandomState(seed); nb = int(math.ceil(N / block))
    return [np.concatenate([[(s + k) % N for k in range(block)] for s in rng.randint(0, N, nb)])[:N] for _ in range(n)]


def annual(d):
    e = d.dropna(); out = {}; prev = float(e.iloc[0])
    for y, g in e.groupby(e.index.year):
        out[int(y)] = {"start": prev, "end": float(g.iloc[-1]), "return_pct": float((g.iloc[-1] / prev - 1) * 100)}
        prev = float(g.iloc[-1])
    return out


def dd_ep(e):
    e = e.dropna(); p = e.cummax(); d = e / p - 1; t = d.idxmin(); pk = e.loc[:t].idxmax()
    return pk, t, float(d.min() * 100)


def main(run_id="round1_20261214"):
    d = CACHE_ROOT / run_id; acc = pd.read_csv(d / "accounts_all.csv")
    idxs = indices(); bs = {}
    for arm in ("ORB_FULL", "HALF_FAIL", "HALF_TIME", "ORB_C3"):
        for scen in ("base", "double"):
            b = pd.read_csv(d / f"B0__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            a = pd.read_csv(d / f"{arm}__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            cagr_diff = float(a.iloc[-1] ** (365.25 / ((a.index[-1] - a.index[0]).days)) - b.iloc[-1] ** (365.25 / ((b.index[-1] - b.index[0]).days))) * 100 if False else None
            row = acc[(acc["arm"] == arm) & (acc["scenario"] == scen)].iloc[0]
            base_row = acc[(acc["arm"] == "B0") & (acc["scenario"] == scen)].iloc[0]
            bs[f"{arm}__{scen}"] = boot(a, b, idxs, point_cagr=float(row["cagr_pct"] - base_row["cagr_pct"]))
    common.json_write(d / "bootstrap.json", bs)
    annuals = {}; rows = []
    b0pk, b0tr, b0dd = dd_ep(pd.read_csv(d / "B0__base_daily.csv", index_col=0, parse_dates=True)["equity"])
    afpk, aftr, afdd = dd_ep(pd.read_csv(d / "ORB_FULL__base_daily.csv", index_col=0, parse_dates=True)["equity"])
    for r in acc.itertuples():
        daily = pd.read_csv(d / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        annuals[r.account] = annual(daily)
        own = dd_ep(daily)
        # same scenario B0 and ORB_FULL peaks
        bpk, btr, bdd = dd_ep(pd.read_csv(d / f"B0__{r.scenario}_daily.csv", index_col=0, parse_dates=True)["equity"])
        fpk, ftr, fdd = dd_ep(pd.read_csv(d / f"ORB_FULL__{r.scenario}_daily.csv", index_col=0, parse_dates=True)["equity"])
        def ret(eq, p, t): return float((eq.loc[t] / eq.loc[p] - 1) * 100) if p in eq.index and t in eq.index else np.nan
        rows.append({"account": r.account, "arm": r.arm, "scenario": r.scenario,
                     "b0_peak": str(bpk.date()), "b0_trough": str(btr.date()), "b0_dd_pct": bdd,
                     "acct_in_b0_pct": ret(daily, bpk, btr), "buffer_vs_b0_pp": ret(daily, bpk, btr) - bdd,
                     "orbfull_peak": str(fpk.date()), "orbfull_trough": str(ftr.date()), "orbfull_dd_pct": fdd,
                     "acct_in_orbfull_pct": ret(daily, fpk, ftr), "buffer_vs_orbfull_pp": ret(daily, fpk, ftr) - fdd,
                     "own_peak": str(own[0].date()), "own_trough": str(own[1].date()), "own_dd_pct": own[2]})
    pd.DataFrame(rows).to_csv(d / "buffers.csv", index=False)
    common.json_write(d / "annual_returns.json", annuals)
    # direct-effect ex-best5 / ex-best year / modules, using R7 B0-half direct definition
    import r7_run
    ex = []; ex5 = {}; modrows = []
    for arm in ("ORB_FULL", "HALF_FAIL", "HALF_TIME", "ORB_C3"):
        sd = r7_run.signal_directs({"trades": pd.read_csv(d / "B0__base_trades.csv")},
                                   {"trades": pd.read_csv(d / f"{arm}__base_trades.csv")})
        ds = sd["direct"].to_numpy(float)
        pos = sorted([x for x in ds if x > 0], reverse=True)
        ex5[arm] = {"direct": float(ds.sum()), "ex_best5_direct": float(ds.sum() - sum(pos[:5])),
                    "top5_positive": pos[:5], "triggered_n": int(sd["triggered"].sum())}
        delta = {}
        for y, g in sd.groupby("exit_year"): delta[int(y)] = float(g["direct"].sum())
        best = max(delta, key=lambda y: delta[y]) if delta else None
        ex.append({"arm": arm, "best_year": best,
                   "ex_best_year_direct_usd": float(sum(v for y, v in delta.items() if y != best)),
                   "delta_by_year_usd": json.dumps({str(k): v for k, v in delta.items()})})
        for sl in ("B", "ORB"):
            sub = sd[(sd["triggered"]) & (sd["sleeve"] == sl)]
            modrows.append({"arm": arm, "module": sl, "triggered": len(sub), "direct": float(sub["direct"].sum()),
                            "half_qty_diff": float(sub["half_qty_diff"].sum()),
                            "remainder_direct": float(sub["remainder_direct"].sum())})
    pd.DataFrame(ex).to_csv(d / "exbest_year.csv", index=False)
    common.json_write(d / "direct_exbest5.json", ex5)
    pd.DataFrame(modrows).to_csv(d / "module_direct.csv", index=False)
    # triple drawdown intervals: each of B0 / ORB_FULL / HALF_FAIL own worst interval, all three returns
    trip = []
    for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
        eqs = {a: pd.read_csv(d / f"{a}__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"] for a in ("B0", "ORB_FULL", "HALF_FAIL")}
        for owner, e in eqs.items():
            pk, tr, dd = dd_ep(e)
            row = {"scenario": scen, "interval_owner": owner, "peak": str(pk.date()), "trough": str(tr.date()), "owner_dd_pct": dd}
            for a, q in eqs.items():
                row[f"{a}_ret_pct"] = float((q.loc[tr] / q.loc[pk] - 1) * 100) if pk in q.index and tr in q.index else np.nan
            trip.append(row)
    pd.DataFrame(trip).to_csv(d / "triple_dd.csv", index=False)
    files = {}
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "manifest.json", "verify.json"):
            files[str(p.relative_to(d))] = common.sha256_file(p)
    (d / "checksums.sha256").write_text("\n".join(f"{h}  {f}" for f, h in files.items()) + "\n")
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": files})
    print(json.dumps({"bootstrap": {k: (round(v["point_mean_ann_diff_pp"], 2), round(v["mean_ann_diff_pp"], 2), round(v["point_dd_improve_pp"], 2), round(v["dd_improve_pp"], 2)) for k, v in bs.items()},
                      "buffers": len(rows), "exbest": len(ex)}, indent=2))


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214")
