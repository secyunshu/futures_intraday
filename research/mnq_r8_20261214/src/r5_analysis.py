"""R5 supplementary analysis from native ledgers (annual anchor, drawdowns, risk, modules, selected)."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common
from common import CACHE_ROOT


def annual_returns(d):
    e = d.dropna(); out = {}; prev = float(e.iloc[0])
    for y, g in e.groupby(e.index.year):
        out[int(y)] = {"start": prev, "end": float(g.iloc[-1]),
                       "return_pct": float((g.iloc[-1] / prev - 1) * 100)}
        prev = float(g.iloc[-1])
    return out


def dd_interval(e):
    e = e.dropna(); peak = e.cummax(); dd = e / peak - 1; t = dd.idxmin(); p = e.loc[:t].idxmax()
    return {"peak": str(p.date()), "trough": str(t.date()), "dd_pct": float(dd.min() * 100),
            "peak_value": float(e.loc[p]), "trough_value": float(e.loc[t])}


def main(run_id="round1_20261214_r2"):
    run = CACHE_ROOT / run_id
    s = json.loads((run / "summary.json").read_text())
    acc = pd.read_csv(run / "accounts_all.csv")
    annual = {}; dd = {}; risk = []; module = []; times_bad = []
    b0_daily = pd.read_csv(run / "B0__base_daily.csv", index_col=0, parse_dates=True)["equity"]
    b0_trades = pd.read_csv(run / "B0__base_trades.csv")
    b0_trades["key"] = pd.to_datetime(b0_trades["signal_dt"]).astype(str)
    bm = b0_trades.set_index("key")
    for r in acc.itertuples():
        d = pd.read_csv(run / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        annual[r.account] = annual_returns(d)
        dd[r.account] = dd_interval(d)
        tr = pd.read_csv(run / f"{r.account}_trades.csv")
        if len(tr):
            tr["key"] = pd.to_datetime(tr["signal_dt"]).astype(str)
            risk.append({"account": r.account, "trades": len(tr),
                         "max_planned_risk_pct": float(tr["planned_risk_pct"].max()),
                         "max_post_risk_pct": float(tr["post_entry_risk_pct"].max()) if tr["post_entry_risk_pct"].notna().any() else np.nan,
                         "max_actual_risk_pct": float(tr["actual_risk_pct"].max()) if tr["actual_risk_pct"].notna().any() else np.nan,
                         "stop_rate": float((tr["reason"] == "STOP").mean()),
                         "gt3pct_loss_rate": float((tr["net"] / tr["signal_equity"] < -0.03).mean()),
                         "worst_trade": float(tr["net"].min())})
            for m in ("B", "ORB"):
                sub = tr[tr["sleeve"] == m]
                if len(sub):
                    module.append({"account": r.account, "module": m, "trades": len(sub),
                                   "per_lot": float(sub["net"].sum() / sub["size"].sum()),
                                   "eq_norm_mean": float((sub["net"] / sub["signal_equity"]).mean()),
                                   "stop_rate": float((sub["reason"] == "STOP").mean()),
                                   "gt3pct_loss_rate": float((sub["net"] / sub["signal_equity"] < -0.03).mean())})
            if r.scenario in ("base", "double", "margin1p5"):
                m = tr.set_index("key").join(bm[["entry_dt", "exit_dt", "entry_fee", "exit_fee", "size", "orig_qty"]], rsuffix="_b", how="inner")
                if len(m):
                    tdiff = max((pd.to_datetime(m["entry_dt"]) != pd.to_datetime(m["entry_dt_b"])).sum(),
                                (pd.to_datetime(m["exit_dt"]) != pd.to_datetime(m["exit_dt_b"])).sum())
                    mult = 2.0 if r.scenario == "double" else 1.0
                    fee_bad = int((m["entry_fee"] + m["exit_fee"] > (m["size"] * 2.5 * mult + 0.01)).sum())
                    if tdiff or fee_bad: times_bad.append({"account": r.account, "time": int(tdiff), "fee": fee_bad})
    pd.DataFrame([{"account": k, **v} for k, v in annual.items()]).to_csv(run / "annual_returns.csv", index=False)
    pd.DataFrame([{"account": k, **v} for k, v in dd.items()]).to_csv(run / "drawdowns.csv", index=False)
    pd.DataFrame(risk).to_csv(run / "risk_records.csv", index=False)
    pd.DataFrame(module).to_csv(run / "module_stats.csv", index=False)
    # ex-best year vs B0 (annual return difference)
    ex = []
    for r in acc.itertuples():
        if r.strategy == "B0": continue
        b = annual[f"B0__{r.scenario}"]; a = annual[r.account]
        delta = {y: a[y]["return_pct"] - b[y]["return_pct"] for y in sorted(set(a) & set(b))}
        best = max(delta, key=lambda y: delta[y]) if delta else None
        ex.append({"account": r.account, "best_year": best,
                   "ex_best_year_sum_pp": float(sum(v for y, v in delta.items() if y != best))})
    pd.DataFrame(ex).to_csv(run / "exbest_year.csv", index=False)
    # selected vs unselected diagnostic per state arm/module
    diag = []
    for name in ("V", "D", "VD", "I", "VD_ORB", "VD_B"):
        tr = pd.read_csv(run / f"{name}__base_trades.csv")
        if not len(tr): continue
        tr["key"] = pd.to_datetime(tr["signal_dt"])
        mods = ("ORB",) if name == "VD_ORB" else ("B",) if name == "VD_B" else ("B", "ORB")
        for m in mods:
            sub = tr[tr["sleeve"] == m]
            if not len(sub): continue
            on = sub["state_halved"].astype(bool)
            for flag, lab in ((True, "selected"), (False, "unselected")):
                x = sub[on == flag]
                if len(x):
                    diag.append({"strategy": name, "module": m, "group": lab, "n": len(x),
                                 "per_lot": float(x["net"].sum() / x["size"].sum()),
                                 "risk_mean": float(x["post_entry_risk_pct"].mean()),
                                 "stop_rate": float((x["reason"] == "STOP").mean()),
                                 "eq_norm_mean": float((x["net"] / x["signal_equity"]).mean())})
    pd.DataFrame(diag).to_csv(run / "selected_diagnostic.csv", index=False)
    common.json_write(run / "analysis_extra.json", {"annual": annual, "drawdowns": dd,
                                                    "unaffected_time_fee": times_bad,
                                                    "note": "annual returns use prior year-end anchor"})
    files = {}
    for pp in sorted(run.rglob("*")):
        if pp.is_file() and pp.name not in ("checksums.sha256", "verify.json", "manifest.json"):
            files[str(pp.relative_to(run))] = common.sha256_file(pp)
    (run / "checksums.sha256").write_text("\n".join(f"{h}  {f}" for f, h in files.items()) + "\n")
    common.json_write(run / "manifest.json", {"run_id": run_id, "hashes": files})
    print(json.dumps({"annual_rows": len(annual), "dd_rows": len(dd), "risk_rows": len(risk),
                      "module_rows": len(module), "selected_rows": len(diag),
                      "time_fee_bad": len(times_bad)}, indent=2))


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214_r2")
