#!/usr/bin/env python3
"""trend_lab 基准：SPY / QQQ 买入持有，以及与策略的逐年对比。"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_data as D
import tl_metrics as M

DIV_YIELD = 0.0135   # SPY 近年股息率约 1.3-1.5%，作为总收益近似（明确标注为假设）


def bench_series(name="SPY", start="2020-04-27", end="2026-12-02",
                 div: float = 0.0) -> pd.Series:
    df = D.load_spy() if name == "SPY" else D.load_qqq()
    s = df["close"].loc[start:end].astype(float)
    if div:
        days = (s.index - s.index[0]).days
        s = s * (1 + div) ** (days / 365.25)
    return s


def bench_stats(name="SPY", start="2020-04-27", end="2026-12-02", div=0.0) -> dict:
    s = bench_series(name, start, end, div)
    st = M.stats(s)
    st["name"] = name + ("_TR" if div else "_price")
    st["div"] = div
    return st


def yearly_table(strategy_equity: pd.Series, spy: pd.Series, div=0.0) -> pd.DataFrame:
    """策略 vs SPY 逐年：收益、年内最大回撤、Sharpe。"""
    strat = strategy_equity.copy()
    if div:
        d = (spy.index - spy.index[0]).days
        spy = spy * (1 + div) ** (d / 365.25)
    rows = []
    years = sorted(set(strat.index.year) | set(spy.index.year))
    for y in years:
        se = strat[strat.index.year == y]
        sp = spy[spy.index.year == y]
        if len(se) < 5:
            continue
        sr = se.iloc[-1] / se.iloc[0] - 1
        pr = sp.iloc[-1] / sp.iloc[0] - 1 if len(sp) > 1 else np.nan
        sdd = M.max_dd(se)
        pdd = M.max_dd(sp)
        ssh = M.sharpe(se.pct_change().dropna())
        psh = M.sharpe(sp.pct_change().dropna())
        rows.append(dict(year=y, strat_ret=sr, spy_ret=pr,
                         strat_dd=sdd, spy_dd=pdd,
                         strat_sharpe=ssh, spy_sharpe=psh))
    return pd.DataFrame(rows)


def print_annual(df: pd.DataFrame):
    print(f"{'year':<6}{'strat':>9}{'SPY':>9}{'excess':>9}{'sDD':>8}{'pDD':>8}{'sSharpe':>9}{'pSharpe':>9}")
    for _, r in df.iterrows():
        print(f"{int(r.year):<6}{r.strat_ret*100:>8.1f}%{r.spy_ret*100:>8.1f}%"
              f"{(r.strat_ret-r.spy_ret)*100:>8.1f}%{r.strat_dd*100:>7.1f}%{r.spy_dd*100:>7.1f}%"
              f"{r.strat_sharpe:>9.2f}{r.spy_sharpe:>9.2f}")


if __name__ == "__main__":
    for div in (0.0, DIV_YIELD):
        st = bench_stats("SPY", div=div)
        print(M.fmt_stats_row("SPY" + ("_TR" if div else "_price"), st))
    s = bench_series("SPY")
    print("\nyearly SPY price return:")
    yr = s.groupby(s.index.year).apply(lambda x: x.iloc[-1] / x.iloc[0] - 1)
    print((yr * 100).round(1).to_string())
