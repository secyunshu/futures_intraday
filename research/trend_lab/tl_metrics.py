#!/usr/bin/env python3
"""trend_lab 绩效指标：全部从 Backtrader 原生 broker 的逐 bar 权益曲线派生。"""
from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def equity_daily(eq: pd.DataFrame) -> pd.Series:
    """逐 bar 权益 → 每日最后一个权益值。"""
    x = eq.copy()
    x["date"] = pd.to_datetime(x["dt"]).dt.normalize()
    s = x.groupby("date")["value"].last()
    s.index = pd.to_datetime(s.index)
    return s.sort_index()


def drawdown(series: pd.Series) -> pd.Series:
    peak = series.cummax()
    return series / peak - 1.0


def max_dd(series: pd.Series) -> float:
    return float(drawdown(series).min())


def sharpe(daily_ret: pd.Series, rf: float = 0.0) -> float:
    r = daily_ret.dropna()
    if len(r) < 20 or r.std() == 0:
        return float("nan")
    ex = r - rf / TRADING_DAYS
    return float(ex.mean() / ex.std(ddof=1) * np.sqrt(TRADING_DAYS))


def sortino(daily_ret: pd.Series, rf: float = 0.0) -> float:
    r = daily_ret.dropna()
    if len(r) < 20:
        return float("nan")
    ex = r - rf / TRADING_DAYS
    dn = ex[ex < 0].std(ddof=1)
    if not dn or np.isnan(dn):
        return float("nan")
    return float(ex.mean() / dn * np.sqrt(TRADING_DAYS))


def cagr(series: pd.Series) -> float:
    if len(series) < 2 or series.iloc[0] <= 0:
        return float("nan")
    days = (series.index[-1] - series.index[0]).days
    if days <= 0:
        return float("nan")
    return float((series.iloc[-1] / series.iloc[0]) ** (365.25 / days) - 1.0)


def yearly_returns(series: pd.Series) -> pd.DataFrame:
    """按自然年收益；首年 = 年初到年末（用序列首个值作为起点近似）。"""
    out = []
    for y, g in series.groupby(series.index.year):
        start = g.iloc[0]
        end = g.iloc[-1]
        ret = end / start - 1.0
        out.append(dict(year=int(y), ret=float(ret), end_equity=float(end)))
    return pd.DataFrame(out)


def stats(equity_series: pd.Series, rf: float = 0.0) -> dict:
    e = equity_series.dropna()
    if len(e) < 2:
        return {}
    ret = e.pct_change().dropna()
    dd = drawdown(e)
    return dict(
        total_return=float(e.iloc[-1] / e.iloc[0] - 1.0),
        cagr=cagr(e),
        max_dd=float(dd.min()),
        sharpe=sharpe(ret, rf),
        sortino=sortino(ret, rf),
        calmar=float(cagr(e) / abs(dd.min())) if dd.min() < 0 else float("nan"),
        n_days=int(len(e)),
        start=str(e.index[0].date()), end=str(e.index[-1].date()),
        final_value=float(e.iloc[-1]),
    )


def trade_stats(trades: pd.DataFrame) -> dict:
    if trades is None or len(trades) == 0:
        return dict(n=0, win=float("nan"), pf=float("nan"), avg_r=float("nan"), avg_pnl=0.0)
    pnl = trades["pnl"].to_numpy(float)
    wins = pnl[pnl > 0]
    losses = pnl[pnl < 0]
    return dict(
        n=int(len(pnl)),
        win=float((pnl > 0).mean()),
        pf=float(wins.sum() / abs(losses.sum())) if len(losses) and losses.sum() != 0 else float("inf"),
        avg_r=float(trades["r"].mean()) if "r" in trades else float("nan"),
        avg_pnl=float(pnl.mean()),
        med_pnl=float(np.median(pnl)),
        biggest_win=float(pnl.max()), biggest_loss=float(pnl.min()),
        avg_bars=float(trades["bars"].mean()) if "bars" in trades else float("nan"),
    )


def alpha_beta(strategy_ret: pd.Series, bench_ret: pd.Series) -> dict:
    """日频 OLS：r_s = alpha + beta * r_b + e。返回 alpha(日/年)、beta、t 值。"""
    df = pd.concat([strategy_ret.rename("s"), bench_ret.rename("b")], axis=1).dropna()
    if len(df) < 30:
        return dict(alpha_daily=np.nan, alpha_annual=np.nan, beta=np.nan, t_alpha=np.nan, n=len(df))
    x = df["b"].to_numpy(float)
    y = df["s"].to_numpy(float)
    X = np.column_stack([np.ones(len(x)), x])
    beta_hat, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta_hat
    n, k = X.shape
    s2 = resid @ resid / (n - k)
    cov = s2 * np.linalg.inv(X.T @ X)
    se = np.sqrt(np.diag(cov))
    return dict(alpha_daily=float(beta_hat[0]),
                alpha_annual=float(beta_hat[0] * TRADING_DAYS),
                beta=float(beta_hat[1]),
                t_alpha=float(beta_hat[0] / se[0]) if se[0] > 0 else np.nan,
                n=int(n))


def fmt_stats_row(name: str, s: dict) -> str:
    return (f"{name:<28} total {s['total_return']*100:7.1f}%  CAGR {s['cagr']*100:6.2f}%  "
            f"DD {s['max_dd']*100:6.1f}%  Sharpe {s['sharpe']:5.2f}  Calmar {s['calmar']:5.2f}")
