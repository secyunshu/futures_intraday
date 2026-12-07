#!/usr/bin/env python3
"""ORB60（第一轮主策略） vs 情况 B（N=78/104, tol=0.4, ≥2 次测试 + 结构止损）。

同一口径：
  - 1 手 / $100k；2.5× 名义
  - 次日开盘入场；EOD 平仓；每日 1 笔
  - 成本 $1.25/边 + 0.25 点滑点
  - 与 SPY 含息 1.3% 对比；两者日收益相关性
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_bench as BENCH
import tl_engine as ENG
import tl_metrics as M
import tl_run as R
import tl_structure_b as SB
import run_final as F

FULL = ("2020-04-26", "2026-12-02")


def b_df(f, N, tol):
    fb = SB.build_b(f, N, tol_atr=tol)
    pref = f"stb{N}_{int(tol*100)}"
    sig = SB.signals_b(fb, pref, "B")
    spx = SB.stop_ref_b(fb, pref, sig)
    return R.merge_sig(fb, sig, spx)


def run_bt(df, sizing, **kw):
    bt = dict(size_mode="fixed", fixed_size=1, max_entries_per_day=1,
              exit_mode="stop", eod_flat=True)
    bt.update(sizing)
    bt.update(kw)
    r = ENG.run_backtest(df, start=FULL[0], end=FULL[1], **bt)
    ed = M.equity_daily(r["equity"])
    return r, ed, M.stats(ed), M.trade_stats(r["trades"])


def yearly(eq):
    y = eq.groupby(eq.index.year).apply(lambda x: x.iloc[-1] / x.iloc[0] - 1)
    return {int(k): round(float(v) * 100, 1) for k, v in y.items()}


def main():
    f = R.load_features()
    orb_df, _ = F.build_df(f, F.FINALS["L_ORB60_REF"])
    orb_o = dict(stop_mode="ref", exit_mode="stop", eod_flat=True)
    b78 = b_df(f, 78, 0.4)
    b104 = b_df(f, 104, 0.4)

    strat = {
        "ORB60": (orb_df, orb_o),
        "B78": (b78, dict(stop_mode="ref")),
        "B104": (b104, dict(stop_mode="ref")),
    }
    spy = BENCH.bench_series("SPY", FULL[0], FULL[1], div=0.013)

    rows = []
    eqs = {}
    for name, (df, extra) in strat.items():
        for tag, sizing in (("1手", {}), ("2.5x名义", dict(size_mode="notional", notional_frac=2.5, max_size=80))):
            r, ed, st, ts = run_bt(df, sizing, **extra)
            sr = ed.pct_change().dropna()
            ab = M.alpha_beta(sr, spy.pct_change().dropna())
            rows.append(dict(strategy=name, sizing=tag, n=ts["n"], net=round(r["final"] - 100000),
                             cagr=round(st["cagr"] * 100, 2), dd=round(st["max_dd"] * 100, 2),
                             sharpe=round(st["sharpe"], 2), calmar=round(st["calmar"], 2),
                             pf=round(ts["pf"], 2), win=round(ts["win"] * 100, 1),
                             alpha=round(ab["alpha_annual"] * 100, 2),
                             beta=round(ab["beta"], 2), t_alpha=round(ab["t_alpha"], 2),
                             corr_spy=round(float(sr.corr(spy.pct_change())), 3),
                             **{f"y{k}": v for k, v in yearly(ed).items()}))
            if tag == "2.5x名义":
                eqs[name] = ed
            print(f"{name:<6}{tag:<10} n={ts['n']:>4} net={r['final']-100000:>8.0f} "
                  f"CAGR={st['cagr']*100:>6.2f}% DD={st['max_dd']*100:>6.2f}% "
                  f"Sharpe={st['sharpe']:>5.2f} Calmar={st['calmar']:>5.2f} "
                  f"alpha={ab['alpha_annual']*100:>6.2f}% beta={ab['beta']:>5.2f} "
                  f"corr={sr.corr(spy.pct_change()):>5.3f}", flush=True)

    df = pd.DataFrame(rows)
    df.to_csv("results/compare_orb_vs_b.csv", index=False)
    print("\n=== 逐年（2.5x 名义，%）===")
    ycols = [c for c in df.columns if c.startswith("y")]
    print(df[df.sizing == "2.5x名义"][["strategy"] + ycols].to_string(index=False))

    print("\n=== 日收益相关矩阵（2.5x 名义，全期）===")
    rets = pd.DataFrame({k: v.pct_change() for k, v in eqs.items()}).dropna()
    print(rets.corr().round(3).to_string())
    print("\nwrote results/compare_orb_vs_b.csv")


if __name__ == "__main__":
    main()
