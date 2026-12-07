#!/usr/bin/env python3
"""首小时反转研究（MNQ 期货表达）。

机制假设：开盘首小时的单向冲动是流动性冲击，之后回补 → 首小时涨则做空、跌则做多。
对照：首小时延续（顺势）。全部 Backtrader 原生，滑点 2.0 点（5 秒轮询的现实值）。

IS=2020-04~2024-12；OOS=2025-01~2026-12。
"""
import itertools
import os

import backtrader as bt
import pandas as pd

CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m_full.csv")
MULT, TICK, COMM = 2.0, 0.25, 1.25
SLIP = 2.0


class FirstHour(bt.Strategy):
    """09:30-10:30 收盘后按首小时涨跌决定方向；持到指定时间退出。"""
    params = dict(
        thr_atr=0.0,        # 首小时涨跌幅阈值（×ATR）；0 = 任何方向
        reverse=True,       # True = 反转，False = 延续
        exit_hour=16,       # 退出时刻（ET），16 = 收盘
        stop_atr=0.0,       # >0 加初始止损
        atr_n=14,
    )

    def __init__(self):
        self.atr = bt.indicators.ATR(self.data, period=self.p.atr_n)
        self.done_today = None
        self.entry_px = None
        self.dir = 0
        self.stop_px = None

    def next(self):
        t = self.data.datetime.datetime(0)
        d = self.data
        if len(d) < 60:
            return
        # 持仓：到点或触发止损就平
        if self.position.size != 0:
            if self.p.stop_atr > 0 and self.stop_px is not None:
                if (self.dir == 1 and d.low[0] <= self.stop_px) or (self.dir == -1 and d.high[0] >= self.stop_px):
                    self.close(); return
            if t.hour >= self.p.exit_hour:
                self.close()
            return
        # 信号：10:30 那根收盘定方向，10:45 开盘入场
        if t.hour == 10 and t.minute == 30 and self.done_today != t.date():
            self.done_today = t.date()
            # 首小时收益 = 10:30 收盘 − 09:30 开盘（09:45 那根的 open）
            opens = None
            for k in range(1, 6):
                pt = d.datetime.datetime(-k)
                if pt.hour == 9 and pt.minute == 45:
                    opens = d.open[-k]; break
            if opens is None:
                return
            move = d.close[0] - opens
            A = self.atr[0]
            if A <= 0:
                return
            if abs(move) < self.p.thr_atr * A:
                return
            sign = 1 if move > 0 else -1
            self.dir = -sign if self.p.reverse else sign
            self.entry_px = d.close[0]
            if self.p.stop_atr > 0:
                self.stop_px = self.entry_px - self.dir * self.p.stop_atr * A
            self.buy() if self.dir == 1 else self.sell()


def run(df, params, start, end, stake=1):
    sub = df.loc[start:end]
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=sub))
    c.addstrategy(FirstHour, **params)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=COMM, mult=MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(SLIP)
    c.addsizer(bt.sizers.FixedSize, stake=stake)
    c.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    c.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    s = c.run()[0]
    ta = s.analyzers.ta.get_analysis(); dd = s.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    won = ta.get("won", {}).get("total", 0)
    return dict(n=n, pnl=pnl, win=won / n * 100 if n else 0, dd=dd.get("max", {}).get("drawdown", 0.0))


def main():
    df = pd.read_csv(CSV, parse_dates=["dt"]).set_index("dt").sort_index()
    print(f"{'模式':<6}{'阈值':>5}{'退时':>5}{'止损':>5}{'IS笔':>6}{'IS净$':>9}{'OOS笔':>6}{'OOS净$':>9}{'OOS回撤':>8}")
    rows = []
    for rev, thr, exh, stp in itertools.product((True, False), (0.0, 0.5, 1.0), (12, 14, 16), (0.0, 1.0)):
        P = dict(reverse=rev, thr_atr=thr, exit_hour=exh, stop_atr=stp)
        i = run(df, P, "2020-04-01", "2024-12-31")
        o = run(df, P, "2025-01-01", "2026-12-03")
        rows.append(dict(P, is_n=i["n"], is_pnl=round(i["pnl"]), is_win=round(i["win"], 1),
                         oos_n=o["n"], oos_pnl=round(o["pnl"]), oos_win=round(o["win"], 1), oos_dd=round(o["dd"], 1)))
        print(f"{'反转' if rev else '延续':<6}{thr:>5.1f}{exh:>5}{stp:>5}{i['n']:>6}{i['pnl']:>9.0f}"
              f"{o['n']:>6}{o['pnl']:>9.0f}{o['dd']:>8.1f}", flush=True)
    pd.DataFrame(rows).to_csv("research/first_hour.csv", index=False)


if __name__ == "__main__":
    main()
