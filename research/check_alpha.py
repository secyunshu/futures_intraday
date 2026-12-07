#!/usr/bin/env python3
"""检验 2：对 QQQ 做 alpha 回归（日频/周频），含 t 值。"""
import numpy as np
import pandas as pd
import backtrader as bt

import in_sample_2024_2025 as S

FULL = ("2020-04-01", "2026-12-02")


def equity_curve(params, start, end, stake=4):
    class Eq(S.ORBS):
        def __init__(self):
            super().__init__(); self.eq = []

        def next(self):
            super().next()
            self.eq.append((pd.Timestamp(self.data.datetime.date(0)), self.broker.getvalue()))
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=df.loc[start:end]))
    c.addstrategy(Eq, **params)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=1.25, mult=2.0, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(2.0)
    c.addsizer(bt.sizers.FixedSize, stake=stake)
    st = c.run()[0]
    e = pd.Series(dict(st.eq))
    e.index = pd.to_datetime(e.index)
    return e[~e.index.duplicated()].sort_index()


def ols(y, x):
    """y = a + b*x；返回 alpha(日), beta, alpha 的 t 值（含 Newey-West lag=5）"""
    X = np.column_stack([np.ones(len(x)), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    resid = y - X @ beta
    n, k = X.shape
    try:
        XtX_inv = np.linalg.inv(X.T @ X)
    except np.linalg.LinAlgError:
        return beta[0], beta[1], 0.0
    # Newey-West
    u = (X * resid[:, None])
    Ssum = u.T @ u
    lag = 5
    for L in range(1, lag + 1):
        w = 1 - L / (lag + 1)
        G = u[L:].T @ u[:-L]
        Ssum += w * (G + G.T)
    cov = XtX_inv @ Ssum @ XtX_inv
    se_nw = np.sqrt(np.diag(cov))
    return beta[0], beta[1], beta[0] / se_nw[0]


def main():
    base = dict(range_bars=4, end_hour=15, stop_atr=1.0, trail_atr=2.5, tp_r=0.0,
                time_bars=0, gap_filter=True, eod_flat=False, long_only=True)
    qqq = pd.read_csv("data/qqq_daily_ohlc.csv", parse_dates=["dt"]).set_index("dt").sort_index().close
    spy = pd.read_csv("data/spy_daily_ohlc.csv", parse_dates=["dt"]).set_index("dt").sort_index().close

    for tag, params in (("只做多", dict(base, long_only=True)), ("双向", dict(base, long_only=False))):
        e = equity_curve(params, *FULL)
        r = e.pct_change().dropna()
        r.index = pd.to_datetime(r.index)
        for bench_name, bench in (("QQQ", qqq), ("SPY", spy)):
            b = bench.pct_change().dropna()
            j = pd.concat([r.rename("s"), b.rename("b")], axis=1, sort=True).dropna()
            a, beta, t = ols(j.s.values, j.b.values)
            print(f"[{tag} vs {bench_name}]  日频: alpha {a*100:+.4f}%/日 (~{((1+a)**252-1)*100:+.1f}%/年)  "
                  f"beta {beta:.2f}  alpha t={t:+.2f}  样本 {len(j)}")
            # 周频
            rw = (1 + j.s).resample("W-FRI").prod() - 1
            bw = (1 + j.b).resample("W-FRI").prod() - 1
            w = pd.concat([rw.rename("s"), bw.rename("b")], axis=1).dropna()
            aw, betaw, tw = ols(w.s.values, w.b.values)
            print(f"            周频: alpha {aw*100:+.3f}%/周  beta {betaw:.2f}  t={tw:+.2f}  样本 {len(w)}")


if __name__ == "__main__":
    main()
