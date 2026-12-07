#!/usr/bin/env python3
"""检验 1：随机入场对照。

做法：保持出场规则完全相同（止损 1ATR + 移动止损 2.5ATR + 无固定止盈），
把"跳空高开日 + 开盘区间突破入场"替换成"随机日子 + 随机时点做多"，
重复 N 次，看真实策略落在随机分布的哪个分位。
"""
import random
import sys

import backtrader as bt
import pandas as pd

import in_sample_2024_2025 as S

IS = tuple(sys.argv[2:4]) if len(sys.argv) >= 4 else ("2024-01-01", "2025-12-31")


class RandomEntry(S.ORBS):
    params = dict(seed=0, prob=0.5)

    def __init__(self):
        super().__init__()
        self.rng = random.Random(self.p.seed)
        self.done_day = None
        self.plan = {}

    def next(self):
        d = self.data
        t = d.datetime.datetime(0)
        if len(d) < 60 or self.atr[0] <= 0:
            return
        A = self.atr[0]
        day = t.date()
        if self.position.size != 0:
            super().next()
            return
        # 每天随机决定一个入场 bar
        if day not in self.plan:
            self.plan[day] = (self.rng.random() < self.p.prob,
                              self.rng.randint(0, 19))     # 10:00-15:00 共 20 根
        take, offset = self.plan[day]
        if not take:
            return
        if not (10 <= t.hour < 15):
            return
        idx = (t.hour - 10) * 4 + t.minute // 15
        if idx != offset:
            return
        self.dir = 1
        self.buy()
        px = d.close[0]
        self.entry_px = px
        self.stop_px = px - 1.0 * A
        self.tp_px = None
        self.A0 = A
        self.hi = self.lo = px
        self.bar_in = len(self)


def run(df, params, stake=4):
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=df.loc[IS[0]:IS[1]]))
    c.addstrategy(RandomEntry, **params)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=1.25, mult=2.0, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(2.0)
    c.addsizer(bt.sizers.FixedSize, stake=stake)
    c.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    c.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    s = c.run()[0]
    ta = s.analyzers.ta.get_analysis(); dd = s.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    return dict(n=n, pnl=pnl, ret=pnl / 50000 * 100, dd=dd.get("max", {}).get("drawdown", 0.0))


def main():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    N = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    # 真实策略
    S.IS = IS
    real = S.run(df, dict(range_bars=4, end_hour=15, stop_atr=1.0, trail_atr=2.5, tp_r=0.0,
                          time_bars=0, gap_filter=True, eod_flat=False, long_only=True), stake=4)
    print(f"真实策略: {real['n']} 笔  收益 {real['ret']*100:+.1f}%  回撤 {real['dd']:.1f}%", flush=True)
    prob = real["n"] / 500.0     # 2024-25 约 500 个交易日
    results = []
    for seed in range(N):
        r = run(df, dict(seed=seed, prob=min(prob, 0.9)))
        results.append(r["ret"])
        if seed % 20 == 0:
            print(f"  seed {seed}: {r['n']} 笔 {r['ret']:+.1f}%", flush=True)
    s = pd.Series(results)
    print(f"\n随机对照 {len(s)} 次: 均值 {s.mean():+.1f}%  中位 {s.median():+.1f}%  "
          f"5%分位 {s.quantile(0.05):+.1f}%  95%分位 {s.quantile(0.95):+.1f}%")
    pct = (s < real["ret"] * 100).mean() * 100
    print(f"真实策略 {real['ret']*100:+.1f}% 位于随机分布的第 {pct:.0f} 百分位")
    s.to_csv("research/random_entry_dist.csv", index=False, header=["ret"])


if __name__ == "__main__":
    main()
