#!/usr/bin/env python3
"""把每笔交易拆成：入场小时 × 日内/隔夜 段，回答"利润到底来自哪里"。"""
import pandas as pd
import backtrader as bt

import in_sample_2024_2025 as S

MULT, COMM = 2.0, 1.25


class Tracker(S.ORBS):
    def __init__(self):
        super().__init__()
        self.cur = None
        self.trades = []
        self._rth_close = {}

    def _close1600(self, day):
        return self._rth_close.get(day)

    def next(self):
        d = self.data
        t = d.datetime.datetime(0)
        self._rth_close[t.date()] = d.close[0]   # 每天最后一根即 16:00 收盘
        super().next()

    def notify_order(self, order):
        if order.status != order.Completed:
            return
        if self.position.size != 0 and self.cur is None:
            self.cur = dict(entry_dt=self.data.datetime.datetime(0),
                            entry=order.executed.price, dir=self.dir)
        elif self.position.size == 0 and self.cur is not None:
            self.cur.update(exit_dt=self.data.datetime.datetime(0), exit=order.executed.price)
            self.trades.append(self.cur)
            self.cur = None


def run(df, params):
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=df))
    c.addstrategy(Tracker, **params)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=COMM, mult=MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(2.0)
    c.addsizer(bt.sizers.FixedSize, stake=1)
    st = c.run()[0]
    return st.trades, st._rth_close


def main():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    P = dict(range_bars=4, end_hour=15, stop_atr=1.0, trail_atr=2.5, tp_r=0.0,
             time_bars=0, gap_filter=True, eod_flat=False, long_only=True)
    trades, closes = run(df, P)
    rows = []
    for t in trades:
        d = t["dir"]; e = t["entry"]; x = t["exit"]
        day = t["entry_dt"].date()
        c16 = closes.get(day, x)
        same_day = t["exit_dt"].date() == day
        if same_day:
            intra = (x - e) * d * MULT
            over = 0.0
        else:
            intra = (c16 - e) * d * MULT
            over = (x - c16) * d * MULT
        gross = (x - e) * d * MULT
        rows.append(dict(hour=t["entry_dt"].hour, date=t["entry_dt"], dir=d,
                         intra=intra, over=over, gross=gross,
                         cost=2 * COMM, net=gross - 2 * COMM,
                         exit_hour=t["exit_dt"].hour, exit_date=t["exit_dt"]))
    d = pd.DataFrame(rows)
    print(f"交易 {len(d)} 笔\n")
    print("=== 按入场小时 ===")
    g = d.groupby("hour").agg(笔数=("net", "size"), 净盈亏=("net", "sum"),
                              日内段=("intra", "sum"), 隔夜段=("over", "sum"))
    g["每笔"] = g.净盈亏 / g.笔数
    print(g.round(0).to_string())
    print(f"\n合计 净 ${d.net.sum():,.0f}  日内段 ${d.intra.sum():,.0f}  隔夜段 ${d.over.sum():,.0f}")
    print("\n=== 按年份 ===")
    d["year"] = pd.to_datetime(d.date).dt.year
    y = d.groupby("year").agg(笔数=("net", "size"), 净盈亏=("net", "sum"),
                              日内段=("intra", "sum"), 隔夜段=("over", "sum"))
    print(y.round(0).to_string())
    print("\n=== 隔夜占比 ===")
    print(f"隔夜段占总毛利比例: {d.over.sum()/(d.intra.sum()+d.over.sum())*100:.0f}%")
    print(f"隔夜交易占比: {(d.over!=0).mean()*100:.0f}%")
    d.to_csv("research/trade_decomposition.csv", index=False)


if __name__ == "__main__":
    main()
