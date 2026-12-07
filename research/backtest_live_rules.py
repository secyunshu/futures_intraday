#!/usr/bin/env python3
"""v3.1 规则的 Backtrader 原生回测（复刻 live/monitor.py 的判定与出场）。

与 live 的对应关系：
  入场判定   完全一致（体制/突破/延伸/振幅/MACD/量能 六条）
  入场成交   信号 bar 收盘后的下一根开盘（live 是收盘后 1 分钟内市价追单）
  初始止损   entry ∓ risk，risk = clamp(max(0.7ATR, 距前3根摆动), 0.6ATR, 1.2ATR)
  保本       R>=1 → 止损移到入场价
  移动止损   R>=1.5 → 止损 = 最高价 − 1.5ATR（空头镜像）
  止盈       3R 限价全平
  时间止损   持满 4 根（60 分钟）且 R<0.5 → 平仓
  结构止损   连续 2 根收盘越过 MID∓0.5ATR 且 R<1 → 平仓

用法: python research/backtest_live_rules.py [csv] [--split]
"""
import os
import sys

import backtrader as bt
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
CSV = os.path.join(HERE, "..", "data", "mnq_15m_full.csv")
MULT = 2.0        # MNQ $2/点
TICK = 0.25

P = dict(slope_thr=2.0, ext_thr=2.5, range_thr=2.0, rvol_thr=1.1,
         boll_n=20, atr_n=14, be_r=1.0, tp1_r=1.5, tp2_r=3.0,
         trail_mult=1.5, time_stop_bars=4)


class LiveRules(bt.Strategy):
    params = dict(verbose=False)

    def __init__(self):
        self.mid = bt.indicators.SimpleMovingAverage(self.data.close, period=P["boll_n"])
        self.atr = bt.indicators.ATR(self.data, period=P["atr_n"])
        self.macd = bt.indicators.MACD(self.data.close, period_me1=12,
                                       period_me2=26, period_signal=9)
        self.orders = {}
        self.cur = None          # 持仓跟踪
        self.log = []

    # ---------- 工具
    def _risk(self, A, swing, price):
        r = min(max(0.7 * A, abs(price - swing)), 1.2 * A)
        return max(r, 0.6 * A)

    def _cancel_all(self):
        for o in list(self.orders.values()):
            if o and o.alive():
                self.cancel(o)
        self.orders = {}

    def _replace_stop(self, price):
        old = self.orders.get("stop")
        if old and old.alive():
            self.cancel(old)
        self.orders["stop"] = self.sell(exectype=bt.Order.Stop, price=price) \
            if self.cur["dir"] == 1 else self.buy(exectype=bt.Order.Stop, price=price)

    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return
        if order.status in (order.Canceled, order.Rejected, order.Margin, order.Expired):
            # 入场单未成交就作废 -> 必须清掉跟踪状态，否则后续所有 bar 都会早退（策略假死）
            if self.cur and not self.cur.get("filled") and getattr(order, "ref", None) == self.cur.get("entry_ref"):
                self.cur = None
                self.orders = {}
            return
        ref = getattr(order, "ref", None)
        if order.status == order.Completed:
            if self.cur and ref == self.cur.get("entry_ref") and not self.cur.get("filled"):
                self.cur["filled"] = True
                self.cur["entry"] = order.executed.price
                self.cur["risk"] = self.cur["risk0"]
                self._replace_stop(order.executed.price - self.cur["dir"] * self.cur["risk"])
                self.orders["tp"] = (
                    self.sell(exectype=bt.Order.Limit, price=order.executed.price + self.cur["dir"] * P["tp2_r"] * self.cur["risk"])
                    if self.cur["dir"] == 1 else
                    self.buy(exectype=bt.Order.Limit, price=order.executed.price + self.cur["dir"] * P["tp2_r"] * self.cur["risk"]))
            elif self.cur and self.cur.get("filled"):
                # 出场成交：用 broker 的已实现盈亏，避免手动重算与原生账户不一致
                self.cur["exit"] = order.executed.price
                self.cur["pnl"] = order.executed.pnl
                self.cur["exit_reason"] = self.cur.get("reason", "?")
                self.log.append(dict(self.cur))
                self.cur = None
                self._cancel_all()

    def next(self):
        d = self.data
        # 自愈：跟踪状态显示有仓但账户已空 -> 记账收尾（防止策略假死）
        if self.cur and self.cur.get("filled") and self.position.size == 0:
            if self.cur.get("exit") is not None:
                self.log.append(dict(self.cur))
            self.cur = None
            self.orders = {}
        if len(d) < 40:
            return
        A = self.atr[0]
        if A <= 0:
            return
        c, m = d.close[0], self.mid[0]
        hist, hist_p = self.macd.macd[0], self.macd.macd[-1]
        dif, dea = self.macd.macd[0], self.macd.signal[0]
        p3h = max(d.high[-1], d.high[-2], d.high[-3])
        p3l = min(d.low[-1], d.low[-2], d.low[-3])
        vols = [d.volume[-k] for k in range(1, 9)]
        med = sorted(vols)[len(vols) // 2]
        rvol = d.volume[0] / med if med else None
        slope = m - self.mid[-2]

        # ---------- 持仓管理
        if self.cur and self.cur.get("filled"):
            cur = self.cur
            dr = cur["dir"]
            cur["hi"] = max(cur["hi"], d.high[0]) if dr == 1 else cur["hi"]
            cur["lo"] = min(cur["lo"], d.low[0]) if dr == -1 else cur["lo"]
            R = (c - cur["entry"]) * dr / cur["risk"]
            new_stop = cur["stop"]
            if R >= P["be_r"]:
                new_stop = max(new_stop, cur["entry"]) if dr == 1 else min(new_stop, cur["entry"])
            if R >= P["tp1_r"]:
                trail = (cur["hi"] - P["trail_mult"] * A) if dr == 1 else (cur["lo"] + P["trail_mult"] * A)
                new_stop = max(new_stop, trail) if dr == 1 else min(new_stop, trail)
            if new_stop != cur["stop"]:
                cur["stop"] = new_stop
                self._replace_stop(new_stop)
            # 时间止损 / 结构止损（收盘判定，下一根开盘平仓）
            if len(self) - cur["bar"] >= P["time_stop_bars"] and R < 0.5:
                cur["reason"] = "TIME_STOP"; self._cancel_all(); self.close()
            elif R < 1.0 and len(self) > 2:
                if dr == 1 and d.close[0] < m - 0.5 * A and d.close[-1] < self.mid[-1] - 0.5 * A:
                    cur["reason"] = "EXIT_STRUCT"; self._cancel_all(); self.close()
                elif dr == -1 and d.close[0] > m + 0.5 * A and d.close[-1] > self.mid[-1] + 0.5 * A:
                    cur["reason"] = "EXIT_STRUCT"; self._cancel_all(); self.close()
            return

        if self.cur:            # 已下单未成交
            return

        # ---------- 入场判定
        def long_ok():
            return (slope >= P["slope_thr"] and c >= m - 0.5 * A
                    and c >= p3h + 0.1 * A and abs(c - m) <= P["ext_thr"] * A
                    and (d.high[0] - d.low[0]) <= P["range_thr"] * A
                    and hist > 0 and hist >= hist_p and dif > dea
                    and (rvol is None or rvol >= P["rvol_thr"]))

        def short_ok():
            return (slope <= -P["slope_thr"] and c <= m + 0.5 * A
                    and c <= p3l - 0.1 * A and abs(c - m) <= P["ext_thr"] * A
                    and (d.high[0] - d.low[0]) <= P["range_thr"] * A
                    and hist < 0 and hist <= hist_p and dif < dea
                    and (rvol is None or rvol >= P["rvol_thr"]))

        if long_ok():
            dr, swing = 1, p3l - 1.0
        elif short_ok():
            dr, swing = -1, p3h + 1.0
        else:
            return

        risk = self._risk(A, swing, c)
        o = self.buy() if dr == 1 else self.sell()
        self.cur = dict(dir=dr, risk0=risk, risk=risk, stop=c - dr * risk, hi=c, lo=c,
                        bar=len(self), entry=c, filled=False, entry_ref=o.ref,
                        signal_bar=str(d.datetime.datetime(0)), reason=None)


def run(csv=CSV, cash=100000.0, verbose=False):
    df = pd.read_csv(csv, parse_dates=["dt"]).set_index("dt").sort_index()
    df = df[~df.index.duplicated()]
    cerebro = bt.Cerebro(stdstats=False)
    cerebro.adddata(bt.feeds.PandasData(dataname=df))
    cerebro.addstrategy(LiveRules, verbose=verbose)
    cerebro.broker.setcash(cash)
    cerebro.broker.setcommission(commission=1.25, mult=MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    cerebro.broker.set_slippage_fixed(TICK)
    cerebro.addsizer(bt.sizers.FixedSize, stake=1)
    for a, n in ((bt.analyzers.TradeAnalyzer, "ta"), (bt.analyzers.DrawDown, "dd"),
                 (bt.analyzers.SQN, "sqn")):
        cerebro.addanalyzer(a, _name=n)
    cerebro.addanalyzer(bt.analyzers.TimeReturn, _name="tr_year", timeframe=bt.TimeFrame.Years)
    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", timeframe=bt.TimeFrame.Days,
                        riskfreerate=0.0)
    res = cerebro.run()[0]
    ta = res.analyzers.ta.get_analysis()
    dd = res.analyzers.dd.get_analysis()
    total = ta.get("total", {}).get("closed", 0)
    won = ta.get("won", {}).get("total", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    print(f"交易 {total} 笔  胜率 {won/total*100 if total else 0:.1f}%  净盈亏 ${pnl:,.0f}  "
          f"期末 ${res.broker.getvalue():,.0f}  最大回撤 {dd.get('max',{}).get('drawdown',0):.2f}%  "
          f"SQN {res.analyzers.sqn.get_analysis().get('sqn',0):.2f}")
    try:
        tr = res.analyzers.tr_year.get_analysis()
        print("\n按年收益率（原生账户）:")
        for k, v in sorted(tr.items()):
            print(f"  {k}: {v*100:+7.2f}%")
        sh = res.analyzers.sharpe.get_analysis()
        print(f"Sharpe(日) {sh.get('sharperatio')}")
    except Exception as e:
        print("年报分析失败:", e)
    return res


if __name__ == "__main__":
    csv = sys.argv[1] if len(sys.argv) > 1 else CSV
    print("数据:", csv)
    run(csv)
