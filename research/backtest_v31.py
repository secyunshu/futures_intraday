#!/usr/bin/env python3
"""v3.1 规则的 Backtrader 原生回测（MNQ 15 分）。

口径严格对齐 docs/playbook.md：
  入场：体制 / 突破 / 延伸 / 振幅 / 动能 / 量能 六条
  出场：结构止损 → +1R 保本 → +1.5R 半仓止盈并启移动止损(1.5ATR) → +3R 全平
        60 分钟未到 +0.5R 时间止损
用法：python research/backtest_v31.py [csv]
"""
import os
import sys

import backtrader as bt
import pandas as pd

CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m.csv")
POINT_VALUE = 2.0        # MNQ: $2 / 点
COMMISSION = 1.25        # 单边约 $1.25/手


class V31(bt.Strategy):
    params = dict(
        slope_thr=2.0,       # 中轨斜率
        ext_thr=2.5,         # 延伸上限 ×ATR
        range_thr=2.0,       # 振幅上限 ×ATR
        rvol_thr=1.1,        # 量能倍数
        atr_len=14, boll_len=20,
        trail_mult=1.5,      # 移动止损 ×ATR
        tp1_r=1.5, tp2_r=3.0, be_r=1.0,
        time_stop_bars=4,    # 60 分钟
    )

    def __init__(self):
        self.sma = bt.indicators.SimpleMovingAverage(self.data.close, period=self.p.boll_len)
        self.atr = bt.indicators.ATR(self.data, period=self.p.atr_len)
        self.macd = bt.indicators.MACD(self.data.close, period_me1=12, period_me2=26, period_signal=9)
        self.trades_log = []
        self.entry_info = None
        self._risk_q = []

    def _flat(self):
        return not self.position

    def next(self):
        d = self.data
        i = len(d) - 1
        if i < 30:
            return
        A = self.atr[0]
        if A <= 0:
            return
        c, m = d.close[0], self.sma[0]
        slope = m - self.sma[-2]
        hist, hist_p = self.macd.macd[0], self.macd.macd[-1]
        prior3h = max(d.high[-1], d.high[-2], d.high[-3])
        prior3l = min(d.low[-1], d.low[-2], d.low[-3])
        vols = [d.volume[-k] for k in range(1, 9)]
        med = sorted(vols)[len(vols) // 2] if vols else 0
        rvol = (d.volume[0] / med) if med else None

        if self._flat():
            long_ok = (slope >= self.p.slope_thr and c >= m - 0.5 * A
                       and c >= prior3h + 0.1 * A
                       and abs(c - m) <= self.p.ext_thr * A
                       and (d.high[0] - d.low[0]) <= self.p.range_thr * A
                       and hist > 0 and hist >= hist_p and self.macd.macd[0] > self.macd.signal[0]
                       and (rvol is None or rvol >= self.p.rvol_thr))
            short_ok = (slope <= -self.p.slope_thr and c <= m + 0.5 * A
                        and c <= prior3l - 0.1 * A
                        and abs(c - m) <= self.p.ext_thr * A
                        and (d.high[0] - d.low[0]) <= self.p.range_thr * A
                        and hist < 0 and hist <= hist_p and self.macd.macd[0] < self.macd.signal[0]
                        and (rvol is None or rvol >= self.p.rvol_thr))
            if long_ok or short_ok:
                d0 = 1 if long_ok else -1
                swing = (prior3l - 1.0) if d0 == 1 else (prior3h + 1.0)
                risk = min(max(0.7 * A, abs(c - swing)), 1.2 * A)
                risk = max(risk, 0.6 * A)
                self.buy() if d0 == 1 else self.sell()
                self._risk_q.append(risk)
                self.entry_info = dict(dir=d0, entry=c, risk=risk, atr=A,
                                       stop=c - d0 * risk, be=False, tp1=False,
                                       hi=c, lo=c, bar=len(self))
            return

        # ---- 持仓管理（按 bar 收盘判定）
        e = self.entry_info
        d0 = e["dir"]
        c = d.close[0]
        e["hi"] = max(e["hi"], d.high[0])
        e["lo"] = min(e["lo"], d.low[0])
        R = (c - e["entry"]) * d0 / e["risk"]
        if R >= self.p.be_r and not e["be"]:
            e["stop"] = e["entry"] if d0 == 1 else e["entry"]
            e["be"] = True
        if R >= self.p.tp1_r and not e["tp1"]:
            e["tp1"] = True
            self.close()  # 1 手时等价于保本平仓
        if R >= self.p.tp2_r:
            self.close()
            return
        if R >= self.p.tp1_r:
            trail = (e["hi"] - self.p.trail_mult * e["atr"]) if d0 == 1 else (e["lo"] + self.p.trail_mult * e["atr"])
            e["stop"] = max(e["stop"], trail) if d0 == 1 else min(e["stop"], trail)
        stop_hit = (d.low[0] <= e["stop"]) if d0 == 1 else (d.high[0] >= e["stop"])
        if stop_hit:
            self.close()
            return
        if (len(self) - e["bar"]) >= self.p.time_stop_bars and R < 0.5:
            self.close()

    def notify_trade(self, trade):
        if trade.isclosed and self._risk_q:
            risk = self._risk_q.pop(0)
            self.trades_log.append(dict(dir=1 if trade.long else -1,
                                        entry=trade.price, exit=trade.price,
                                        pnl=trade.pnlcomm, risk=risk,
                                        r=trade.pnlcomm / (risk * POINT_VALUE)))
        return

    def notify_order(self, order):
        if order.status in (order.Completed, order.Canceled, order.Margin):
            if order.status == order.Completed and self.entry_info is not None:
                self.entry_info["fill"] = order.executed.price


def main(path=CSV, cash=100000.0, plot=False):
    df = pd.read_csv(path, parse_dates=["dt"])
    df = df.set_index("dt").sort_index()
    df = df[~df.index.duplicated()]
    print(f"数据 {len(df)} 根  {df.index.min()} → {df.index.max()}")

    cerebro = bt.Cerebro()
    cerebro.adddata(bt.feeds.PandasData(dataname=df), name="MNQ15")
    cerebro.addstrategy(V31)
    cerebro.broker.setcash(cash)
    cerebro.broker.setcommission(commission=COMMISSION, mult=POINT_VALUE,
                                 commtype=bt.CommInfoBase.COMM_FIXED)  # 固定 $/手/边
    cerebro.addsizer(bt.sizers.FixedSize, stake=1)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    cerebro.addanalyzer(bt.analyzers.SQN, _name="sqn")

    res = cerebro.run()[0]
    ta, dd = res.analyzers.ta.get_analysis(), res.analyzers.dd.get_analysis()
    total = ta.get("total", {}).get("closed", 0)
    won = ta.get("won", {}).get("total", 0)
    lost = ta.get("lost", {}).get("total", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    print(f"\n交易 {total} 笔（盈 {won} / 亏 {lost}）  胜率 {(won/total*100 if total else 0):.1f}%")
    print(f"净盈亏 ${pnl:,.0f}   最终净值 ${res.broker.getvalue():,.0f}   最大回撤 {dd.get('max',{}).get('drawdown',0):.2f}%")
    print(f"平均每笔 ${(pnl/total if total else 0):,.0f}   SQN {res.analyzers.sqn.get_analysis().get('sqn',0):.2f}")
    if plot:
        cerebro.plot()
    return res


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else CSV)
