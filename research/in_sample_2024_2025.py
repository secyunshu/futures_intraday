#!/usr/bin/env python3
"""在 2024-2025 上做**样本内**优化，目标是跑赢同期 SPY（+44.3%）。

用户明确允许过拟合，所以这里是"尽全力找最好"，不做过拟合惩罚。
所有数字来自 Backtrader 原生账户。滑点 2.0 点（5 秒轮询现实值）。
"""
import itertools
import json
import os

import backtrader as bt
import pandas as pd


CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m_full.csv")
IS = ("2024-01-01", "2025-12-31")
CASH = 50000.0
SPY_TARGET = 0.443


class ORBS(bt.Strategy):
    """ORB（开盘区间突破）+ 可选缺口过滤 + 收盘平仓。"""
    params = dict(range_bars=2, end_hour=15, stop_atr=1.0, trail_atr=2.0,
                  tp_r=0.0, time_bars=0, long_only=True, gap_filter=False, eod_flat=False,
                  skip_dates=None)

    def __init__(self):
        self.atr = bt.indicators.ATR(self.data, period=14)
        self.or_hi = self.or_lo = None
        self.ready = None
        self.gap = None
        self.dir = 0
        self.entry_px = self.stop_px = self.tp_px = None
        self.bar_in = 0
        self.hi = self.lo = 0.0

    def next(self):
        d = self.data
        t = d.datetime.datetime(0)
        if len(d) < 60 or self.atr[0] <= 0:
            return
        A = self.atr[0]
        if t.hour == 10 and t.minute == 0 and len(d) > 4:
            n = self.p.range_bars
            self.or_hi = max(d.high[-k] for k in range(n))
            self.or_lo = min(d.low[-k] for k in range(n))
            self.ready = t
            so = d.open[-1]
            pc = None
            for k in range(2, 100):
                try:
                    pt = d.datetime.datetime(-k)
                except Exception:
                    break
                if pt.date() != t.date() and pt.hour >= 15:
                    pc = d.close[-k]; break
            self.gap = (so - pc) if pc is not None else None

        if self.position.size != 0:
            self.hi = max(self.hi, d.high[0]) if self.dir == 1 else self.hi
            self.lo = min(self.lo, d.low[0]) if self.dir == -1 else self.lo
            if self.p.eod_flat and t.hour >= 16:
                self.close(); return
            if (self.dir == 1 and d.low[0] <= self.stop_px) or (self.dir == -1 and d.high[0] >= self.stop_px):
                self.close(); return
            if self.tp_px and ((self.dir == 1 and d.high[0] >= self.tp_px) or (self.dir == -1 and d.low[0] <= self.tp_px)):
                self.close(); return
            if self.p.trail_atr > 0:
                R = (d.close[0] - self.entry_px) * self.dir / (self.p.stop_atr * self.A0)
                if R >= 0.5:
                    tr = (self.hi - self.p.trail_atr * self.A0) if self.dir == 1 else (self.lo + self.p.trail_atr * self.A0)
                    self.stop_px = max(self.stop_px, tr) if self.dir == 1 else min(self.stop_px, tr)
            if self.p.time_bars and len(self) - self.bar_in >= self.p.time_bars:
                self.close()
            return

        if self.ready is None or t <= self.ready:
            return
        if not (10 <= t.hour < self.p.end_hour):
            return
        if self.p.skip_dates and t.date() in self.p.skip_dates:
            return
        up = d.close[0] > self.or_hi
        dn = d.close[0] < self.or_lo
        if not (up or dn):
            return
        if self.p.gap_filter and self.gap is not None:
            if up and self.gap <= 0:
                return
            if dn and self.gap >= 0:
                return
        if up:
            self.dir = 1; self.buy()
        elif dn and not self.p.long_only:
            self.dir = -1; self.sell()
        else:
            return
        self.entry_px = d.close[0]
        self.stop_px = self.entry_px - self.dir * self.p.stop_atr * A
        self.tp_px = self.entry_px + self.dir * self.p.tp_r * self.p.stop_atr * A if self.p.tp_r > 0 else None
        self.A0 = A
        self.hi = self.lo = self.entry_px
        self.bar_in = len(self)


def run(df, params, stake=1, slip=2.0, cash=CASH):
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=df.loc[IS[0]:IS[1]]))
    c.addstrategy(ORBS, **params)
    c.broker.setcash(cash)
    c.broker.setcommission(commission=1.25, mult=2.0, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(slip)
    c.addsizer(bt.sizers.FixedSize, stake=stake)
    c.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    c.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    s = c.run()[0]
    ta = s.analyzers.ta.get_analysis(); dd = s.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    won = ta.get("won", {}).get("total", 0)
    return dict(n=n, pnl=pnl, ret=pnl / cash, dd=dd.get("max", {}).get("drawdown", 0.0),
                win=won / n * 100 if n else 0)


def main():
    df = pd.read_csv(CSV, parse_dates=["dt"]).set_index("dt").sort_index()
    print(f"目标：2024-2025 跑赢 SPY +{SPY_TARGET*100:.1f}%")
    rows = []
    grid = list(itertools.product((2, 4), (13, 15, 16), (1.0,), (0.0, 2.5),
                                  (0.0, 2.0), (0,), (False, True), (False, True)))
    print(f"共 {len(grid)} 组", flush=True)
    for rng, endh, stop, trail, tp, tb, gapf, eod in grid:
        P = dict(range_bars=rng, end_hour=endh, stop_atr=stop, trail_atr=trail,
                 tp_r=tp, time_bars=tb, gap_filter=gapf, eod_flat=eod, long_only=True)
        r = run(df, P)
        if r["n"] < 60:
            continue
        r.update(P)
        rows.append(r)
    rows.sort(key=lambda x: -x["ret"])
    with open("research/insample_2024_2025.json", "w") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    print(f"\n有效 {len(rows)} 组，前 15：")
    print(f"{'rng':>4}{'end':>4}{'stop':>5}{'trail':>6}{'tp':>5}{'tb':>4}{'gap':>5}{'eod':>5}"
          f"{'笔数':>6}{'收益%':>8}{'回撤%':>7}{'胜率':>6}")
    for r in rows[:15]:
        print(f"{r['range_bars']:>4}{r['end_hour']:>4}{r['stop_atr']:>5.1f}{r['trail_atr']:>6.1f}"
              f"{r['tp_r']:>5.1f}{r['time_bars']:>4}{int(r['gap_filter']):>5}{int(r['eod_flat']):>5}"
              f"{r['n']:>6}{r['ret']*100:>8.1f}{r['dd']:>7.1f}{r['win']:>6.1f}")


if __name__ == "__main__":
    main()
