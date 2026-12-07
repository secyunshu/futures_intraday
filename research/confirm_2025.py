#!/usr/bin/env python3
"""Backtrader 原生确认（用真正的 Stop 单，盘中触发在止损价成交）。"""
import os

import backtrader as bt
import pandas as pd

CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m_full.csv")
MULT, COMM = 2.0, 1.25


class Burst(bt.Strategy):
    params = dict(sma_n=20, slope_abs=5.0, brk_buf=0.1, stop_atr=0.7,
                  time_bars=8, range_cap=2.0)

    def __init__(self):
        self.mid = bt.indicators.SMA(self.data.close, period=self.p.sma_n)
        self.atr = bt.indicators.ATR(self.data, period=14)
        self.entry_order = None
        self.stop_order = None
        self.dir = 0
        self.bar_in = 0
        self.pending_stop = None

    def notify_order(self, order):
        if order.status == order.Completed:
            if self.entry_order is not None and order.ref == self.entry_order.ref:
                A = self.pending_stop
                px = order.executed.price
                stop_px = px - self.dir * self.p.stop_atr * A
                self.stop_order = (self.sell(exectype=bt.Order.Stop, price=stop_px) if self.dir == 1
                                   else self.buy(exectype=bt.Order.Stop, price=stop_px))
                self.bar_in = len(self)
                self.entry_order = None
            elif self.stop_order is not None and order.ref == self.stop_order.ref:
                self.stop_order = None

    def next(self):
        d = self.data
        if len(d) < 60 or self.atr[0] <= 0:
            return
        A = self.atr[0]
        h = d.datetime.datetime(0).hour
        if self.position.size != 0:
            if len(self) - self.bar_in >= self.p.time_bars:
                if self.stop_order and self.stop_order.alive():
                    self.cancel(self.stop_order)
                    self.stop_order = None
                self.close()
            return
        if not (9 <= h < 17):
            return
        if self.entry_order is not None and self.entry_order.alive():
            return
        slope = self.mid[0] - self.mid[-2]
        p3h = max(d.high[-1], d.high[-2], d.high[-3])
        p3l = min(d.low[-1], d.low[-2], d.low[-3])
        rng = d.high[0] - d.low[0]
        if (slope >= self.p.slope_abs and d.close[0] >= p3h + self.p.brk_buf * A
                and rng <= self.p.range_cap * A):
            self.dir = 1; self.pending_stop = A; self.entry_order = self.buy()
        elif (slope <= -self.p.slope_abs and d.close[0] <= p3l - self.p.brk_buf * A
              and rng <= self.p.range_cap * A):
            self.dir = -1; self.pending_stop = A; self.entry_order = self.sell()


def run(df, params, start, end, slip=2.0):
    sub = df.loc[start:end]
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=sub))
    c.addstrategy(Burst, **params)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=COMM, mult=MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(slip)
    c.addsizer(bt.sizers.FixedSize, stake=1)
    c.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    c.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    s = c.run()[0]
    ta = s.analyzers.ta.get_analysis(); dd = s.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    won = ta.get("won", {}).get("total", 0)
    return dict(n=n, pnl=pnl, win=won / n * 100 if n else 0, dd=dd.get("max", {}).get("drawdown", 0.0))


if __name__ == "__main__":
    df = pd.read_csv(CSV, parse_dates=["dt"]).set_index("dt").sort_index()
    print("Backtrader 原生（Stop 单盘中触发，滑点 2.0 点，1 手 / $50k）")
    print(f"{'sma':>4}{'slope':>6}{'stop':>5}{'tb':>4}{'2025净$':>9}{'2025笔':>7}{'2026净$':>9}{'2026笔':>7}{'2026胜率':>8}{'2026DD':>7}")
    for sma, slope, stop, tb in [(20, 5.0, 0.7, 8), (20, 5.0, 1.0, 8),
                                 (20, 3.0, 0.7, 8), (20, 5.0, 0.7, 6),
                                 (20, 5.0, 0.7, 12), (20, 5.0, 1.5, 8)]:
        P = dict(sma_n=sma, slope_abs=slope, stop_atr=stop, time_bars=tb)
        i = run(df, P, "2025-01-01", "2025-12-31")
        o = run(df, P, "2026-01-01", "2026-12-31")
        print(f"{sma:>4}{slope:>6.1f}{stop:>5.1f}{tb:>4}{i['pnl']:>9.0f}{i['n']:>7}{o['pnl']:>9.0f}{o['n']:>7}"
              f"{o['win']:>8.1f}{o['dd']:>7.1f}", flush=True)
