"""R6 supplementary: bootstrap, annual, buffers, per-module exits."""
from __future__ import annotations
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
import common
from common import CACHE_ROOT


def bootstrap(a_daily, b_daily, idxs):
    a = a_daily.dropna(); b = b_daily.dropna(); assert a.index.equals(b.index)
    ra = a.pct_change().dropna().to_numpy(); rb = b.pct_change().dropna().to_numpy(); N = len(ra)
    md = np.empty(len(idxs)); dd = np.empty(len(idxs))
    for i, idx in enumerate(idxs):
        md[i] = (ra[idx].mean() - rb[idx].mean()) * 252 * 100
        ea = np.concatenate([[1.0], np.cumprod(1 + ra[idx])]); eb = np.concatenate([[1.0], np.cumprod(1 + rb[idx])])
        dd[i] = ((ea / np.maximum.accumulate(ea) - 1).min() - (eb / np.maximum.accumulate(eb) - 1).min()) * 100
    point_dd = float((b / b.cummax() - 1).min() * 100 - (a / a.cummax() - 1).min() * 100) if False else None
    # point DD improvement = B0 DD - account DD (positive = smaller drawdown)
    bdd = float((b / b.cummax() - 1).min() * 100); add = float((a / a.cummax() - 1).min() * 100)
    return {"point_mean_ann_diff_pp": float((ra.mean() - rb.mean()) * 252 * 100),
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
    idxs = indices(); boot = {}
    for arm in ("ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"):
        for scen in ("base", "double"):
            b = pd.read_csv(d / f"B0__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            a = pd.read_csv(d / f"{arm}__{scen}_daily.csv", index_col=0, parse_dates=True)["equity"]
            boot[f"{arm}__{scen}"] = bootstrap(a, b, idxs)
    common.json_write(d / "bootstrap.json", boot)
    annuals = {}; rows = []; ex = []
    for r in acc.itertuples():
        daily = pd.read_csv(d / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        annuals[r.account] = annual(daily)
        pk, t, dd = dd_ep(pd.read_csv(d / f"B0__{r.scenario}_daily.csv", index_col=0, parse_dates=True)["equity"])
        a = daily; br = dd; ar = float((a.loc[t] / a.loc[pk] - 1) * 100) if pk in a.index and t in a.index else np.nan
        own = dd_ep(daily)
        rows.append({"account": r.account, "arm": r.arm, "scenario": r.scenario,
                     "b0_peak": str(pk.date()), "b0_trough": str(t.date()), "b0_dd_pct": br,
                     "account_return_pct": ar, "buffer_pct": ar - br,
                     "own_peak": str(own[0].date()), "own_trough": str(own[1].date()), "own_dd_pct": own[2]})
        if r.arm != "B0":
            b = annuals[f"B0__{r.scenario}"]; delta = {y: annuals[r.account][y]["return_pct"] - b[y]["return_pct"] for y in b}
            best = max(delta, key=lambda y: delta[y])
            ex.append({"account": r.account, "best_year": best,
                       "ex_best_year_pp": float(sum(v for y, v in delta.items() if y != best))})
    pd.DataFrame(rows).to_csv(d / "buffers.csv", index=False)
    pd.DataFrame(ex).to_csv(d / "exbest_year.csv", index=False)
    common.json_write(d / "annual_returns.json", annuals)
    # per-module exits
    mod = []
    for arm in ("ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"):
        tr = pd.read_csv(d / f"{arm}__base_trades.csv")
        for m in ("B", "ORB"):
            sub = tr[tr.sleeve == m]
            mod.append({"arm": arm, "module": m, "trades": len(sub),
                        "fail_exits": int(sub["reason"].isin(["LFAIL", "TIMECTRL"]).sum()),
                        "fail_net": float(sub[sub["reason"].isin(["LFAIL", "TIMECTRL"])]["net"].sum())})
    pd.DataFrame(mod).to_csv(d / "module_exits.csv", index=False)
    files = {}
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json", "manifest.json"):
            files[str(p.relative_to(d))] = common.sha256_file(p)
    (d / "checksums.sha256").write_text("\n".join(f"{h}  {f}" for f, h in files.items()) + "\n")
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": files})
    print(json.dumps({"bootstrap": {k: (round(v["mean_ann_diff_pp"], 3), [round(x, 3) for x in v["mean_ci"]],
                                        round(v["dd_improve_pp"], 3)) for k, v in boot.items()},
                      "buffers": len(rows), "exbest": len(ex)}, indent=2))


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214")
