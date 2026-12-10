#!/usr/bin/env python3
"""trend_lab 回测引擎（Backtrader 原生账户 = 最终口径）。

设计要点（均已用小样本验证）：
  1. 信号在 bar t 收盘成立；市价单在 bar t+1 开盘成交（Backtrader 默认）。
  2. 初始止损单在**发信号时与入场单一起提交**，因此入场当根 bar 内即可触发
     （Backtrader 按提交顺序撮合：先入场市价单，再止损单）。
  3. 移动止损用原生 `StopTrail`（trailamount 为 ATR 倍数换算的点数），避免
     cancel/replace 造成的一根 bar 保护真空。
  4. EOD 强平：在当日最后一根 RTH bar 收盘时撤止损 + 市价平仓，成交价 = 下一根
     bar 的开盘价（即 16:00 的价格，因为下一根是 16:15 标签、open=16:00 价）。
  5. 手续费 $1.25/边，滑点 0.25 点/边，乘数 $2/点，保证金 $2,500/手。
  6. 头寸规模：fixed（固定手数）或 risk（权益 × 风险比例 ÷ 止损金额）。

注意：Backtrader 的 `buy()`/`sell()` 返回值与 `notify_order` 回调里的对象**不是同一个
实例**（实测），必须用 `order.ref` 匹配。
"""
from __future__ import annotations

import math

import backtrader as bt
import numpy as np
import pandas as pd

MULT = 2.0
TICK = 0.25
COMM = 1.25
MARGIN = 2500.0


class TLData(bt.feeds.PandasData):
    lines = ("sig", "atr", "bar_no", "bars_today", "is_rth", "stop_px")
    params = (
        ("sig", -1), ("atr", -1), ("bar_no", -1), ("bars_today", -1), ("is_rth", -1),
        ("stop_px", -1),
        ("datetime", None), ("open", -1), ("high", -1), ("low", -1), ("close", -1),
        ("volume", -1), ("openinterest", -1),
    )


class EquityRecorder(bt.Analyzer):
    """逐 bar 记录 broker 权益与持仓；日频指标由该权益曲线派生。"""
    def start(self):
        self.rows = []

    def next(self):
        self.rows.append((self.strategy.datetime.datetime(0),
                          self.strategy.broker.getvalue(),
                          self.strategy.position.size))

    def get_analysis(self):
        return pd.DataFrame(self.rows, columns=["dt", "value", "pos"])


class TLStrategy(bt.Strategy):
    params = dict(
        allow_long=True,
        allow_short=True,
        stop_atr=1.5,
        stop_mode="atr",        # 'atr' | 'ref'（ref 用预计算的 stop_px，如 ORB 区间另一侧）
        min_stop_atr=0.5,
        max_stop_atr=6.0,
        exit_mode="stoptrail",     # 'stop' | 'stoptrail'
        trail_atr=2.5,
        tp_r=0.0,
        time_bars=0,
        be_trigger=1.0,       # stop_trail 模式下，浮盈达到 N×R 后切换为移动止损
        eod_flat=True,
        exit_next_open=False,   # True 时持仓到次日首个 RTH bar 平仓（隔夜变体）
        entry_bar_min=0,
        entry_bar_max=24,
        max_entries_per_day=1,
        size_mode="fixed",
        fixed_size=1,
        risk_frac=0.01,
        notional_frac=1.0,       # size_mode='notional' 时：目标名义敞口 = 权益 × 该倍数
        max_size=20,
        min_size=1,
        daily_loss_stop_r=0.0,
    )

    def __init__(self):
        self.entry_order = self.stop_ord = self.tp_ord = self.exit_ord = None
        self._refs = dict(entry=None, stop=None, tp=None, exit=None)
        self.entry_price = None
        self.entry_commission = 0.0
        self.entry_atr = None
        self.entry_dir = 0
        self.entry_bar_count = 0
        self.entry_dt = None
        self.stop_dist = 0.0
        self.cur_day = None
        self.day_entries = 0
        self.day_r = 0.0
        self.trade_rows = []
        self._pending = None
        self.trail_on = False
        self._close_reason = None

    # ---------- helpers ----------
    def _dt(self):
        return self.data.datetime.datetime(0)

    def _is_rth(self, i=0):
        v = self.data.is_rth[i]
        return bool(v) and not math.isnan(v)

    def _eod_bar(self, i=0):
        bn = self.data.bar_no[i]
        nt = self.data.bars_today[i]
        return (self._is_rth(i) and not math.isnan(bn) and not math.isnan(nt)
                and bn == nt - 1)

    def _size(self, stop_dist):
        if self.p.size_mode == "fixed":
            return int(self.p.fixed_size)
        if self.p.size_mode == "notional":
            px = float(self.data.close[0])
            per = px * MULT
            if per <= 0:
                return int(self.p.min_size)
            n = int(self.broker.getvalue() * self.p.notional_frac / per)
            return int(max(self.p.min_size, min(self.p.max_size, n)))
        risk_amt = self.broker.getvalue() * self.p.risk_frac
        per = stop_dist * MULT
        if per <= 0:
            return int(self.p.min_size)
        n = int(risk_amt // per)
        return int(max(self.p.min_size, min(self.p.max_size, n)))

    def _cancel(self, order):
        if order is not None and order.alive():
            self.cancel(order)

    def _cancel_protective(self):
        self._cancel(self.stop_ord)
        self._cancel(self.tp_ord)
        self.stop_ord = self.tp_ord = None
        self._refs["stop"] = self._refs["tp"] = None

    def _flat(self, reason="EOD"):
        if self.position.size != 0 or self.entry_order is not None:
            self._cancel_protective()
            self._cancel(self.entry_order)
            self.entry_order = None
            self._close_reason = reason
            self.exit_ord = self.close()
            self._refs["exit"] = self.exit_ord.ref if self.exit_ord else None

    # ---------- main loop ----------
    def next(self):
        dt = self._dt()
        day = dt.date()
        if day != self.cur_day:
            self.cur_day = day
            self.day_entries = 0
            self.day_r = 0.0

        # ---- 持仓管理
        if self.position.size != 0 and self._pending is None:
            self._maybe_switch_trail()
            if (self.p.exit_next_open and self._is_rth(0)
                    and self.data.bar_no[0] == 0
                    and self.entry_dt is not None
                    and self._dt().date() > self.entry_dt.date()):
                self._flat("NEXT_OPEN")
                return
            self.entry_bar_count += 1
            if self.p.time_bars > 0 and self.entry_bar_count >= self.p.time_bars:
                    self._flat("TIME")
                    return
            if self.p.eod_flat and self._eod_bar(0):
                self._flat("EOD")
                return
            return

        # 有挂起入场单 → 等待，不重复下单
        if self._pending is not None:
            return

        # ---- 开仓闸门
        if self.p.eod_flat and self._eod_bar(0):
            return
        if not self._is_rth(0):
            return
        bn = self.data.bar_no[0]
        if math.isnan(bn):
            return
        if not (self.p.entry_bar_min <= bn <= self.p.entry_bar_max):
            return
        if self.day_entries >= self.p.max_entries_per_day:
            return
        if self.p.daily_loss_stop_r > 0 and self.day_r <= -self.p.daily_loss_stop_r:
            return

        sig = self.data.sig[0]
        if math.isnan(sig) or sig == 0:
            return
        if sig > 0 and not self.p.allow_long:
            return
        if sig < 0 and not self.p.allow_short:
            return
        atr = self.data.atr[0]
        if math.isnan(atr) or atr <= 0:
            return
        if (self.p.stop_mode == "ref"):
            spx = self.data.stop_px[0]
            if math.isnan(spx):
                return
            stop_dist = abs(float(self.data.close[0]) - float(spx))
            stop_dist = max(min(stop_dist, self.p.max_stop_atr * atr),
                            self.p.min_stop_atr * atr)
        else:
            stop_dist = max(self.p.stop_atr * atr, 2 * TICK)
        size = self._size(stop_dist)
        if size <= 0:
            return

        self._pending = dict(dir=int(sig), atr=float(atr), stop_dist=float(stop_dist),
                             size=size, day=day, bar=len(self))
        self.day_entries += 1
        if sig > 0:
            self.entry_order = self.buy(size=size)
        else:
            self.entry_order = self.sell(size=size)
        self._refs["entry"] = self.entry_order.ref
        self._place_protection(float(self.data.close[0]), int(sig), size, stop_dist, atr)

    def _place_protection(self, ref_px, dir_, size, stop_dist, atr):
        mode = self.p.exit_mode
        if mode == "trail":
            # 纯移动止损：初始止损 = trail_atr×ATR，之后随最高价上移
            trail = self.p.trail_atr * atr
            if dir_ > 0:
                self.stop_ord = self.sell(size=size, exectype=bt.Order.StopTrail, trailamount=trail)
            else:
                self.stop_ord = self.buy(size=size, exectype=bt.Order.StopTrail, trailamount=trail)
        else:
            # 固定止损（stop / stop_trail 的初始阶段）
            if self.p.stop_mode == "ref":
                sp = float(self.data.stop_px[0])
                if dir_ > 0:
                    sp = min(sp, ref_px - 2 * TICK)
                else:
                    sp = max(sp, ref_px + 2 * TICK)
            else:
                sp = ref_px - dir_ * stop_dist
            if dir_ > 0:
                self.stop_ord = self.sell(size=size, exectype=bt.Order.Stop, price=sp)
            else:
                self.stop_ord = self.buy(size=size, exectype=bt.Order.Stop, price=sp)
        self._refs["stop"] = self.stop_ord.ref
        if self.p.tp_r > 0:
            tp = ref_px + dir_ * self.p.tp_r * stop_dist
            if dir_ > 0:
                self.tp_ord = self.sell(size=size, exectype=bt.Order.Limit, price=tp,
                                        oco=self.stop_ord)
            else:
                self.tp_ord = self.buy(size=size, exectype=bt.Order.Limit, price=tp,
                                       oco=self.stop_ord)
            self._refs["tp"] = self.tp_ord.ref

    def _maybe_switch_trail(self):
        if self.p.exit_mode != "stop_trail" or self.trail_on or self.stop_ord is None:
            return
        if self.entry_price is None or self.stop_dist <= 0:
            return
        r = (self.data.close[0] - self.entry_price) * self.entry_dir / self.stop_dist
        if r < self.p.be_trigger:
            return
        size = abs(self.position.size)
        if size == 0:
            return
        self._cancel(self.stop_ord)
        self.stop_ord = None
        self._refs["stop"] = None
        trail = self.p.trail_atr * self.entry_atr
        if self.entry_dir > 0:
            self.stop_ord = self.sell(size=size, exectype=bt.Order.StopTrail, trailamount=trail)
        else:
            self.stop_ord = self.buy(size=size, exectype=bt.Order.StopTrail, trailamount=trail)
        self._refs["stop"] = self.stop_ord.ref
        self.trail_on = True

    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return
        r = order.ref
        if order.status == order.Completed:
            if r == self._refs["entry"]:
                self._refs["entry"] = None
                self.entry_order = None
                if self._pending is None:
                    return
                p = self._pending
                self.entry_price = order.executed.price
                self.entry_commission = order.executed.comm
                self.entry_atr = p["atr"]
                self.entry_dir = p["dir"]
                self.stop_dist = p["stop_dist"]
                self.entry_bar_count = 0
                self.entry_dt = self._dt()
                self._pending = None
                self.trail_on = False
            elif r == self._refs["stop"]:
                self._refs["stop"] = None
                self.stop_ord = None
                self._on_exit(order, "STOP")
            elif r == self._refs["tp"]:
                self._refs["tp"] = None
                self.tp_ord = None
                self._on_exit(order, "TP")
            elif r == self._refs["exit"]:
                self._refs["exit"] = None
                self.exit_ord = None
                self._on_exit(order, self._close_reason or "CLOSE")
        elif order.status in (order.Canceled, order.Margin, order.Rejected):
            if r == self._refs["entry"]:
                self.entry_order = None
                self._refs["entry"] = None
                self._pending = None
                self._cancel_protective()
            elif r == self._refs["stop"]:
                self._refs["stop"] = None
                self.stop_ord = None
            elif r == self._refs["tp"]:
                self._refs["tp"] = None
                self.tp_ord = None

    def _on_exit(self, order, reason):
        if self.entry_price is None:
            return
        sz = abs(order.executed.size) or abs(self.position.size)
        pnl = (order.executed.price - self.entry_price) * self.entry_dir * MULT * sz
        r = ((order.executed.price - self.entry_price) * self.entry_dir / self.stop_dist
             if self.stop_dist else np.nan)
        self.day_r += r
        self.trade_rows.append(dict(
            entry_dt=self.entry_dt, exit_dt=self._dt(), dir=self.entry_dir,
            entry=self.entry_price, exit=order.executed.price,
            size=sz, pnl=pnl, pnl_net=pnl - self.entry_commission - order.executed.comm, r=r, reason=reason,
            bars=self.entry_bar_count, atr=self.entry_atr))
        self.entry_price = None


def make_feed(df: pd.DataFrame) -> TLData:
    x = df.set_index("dt").copy()
    x["is_rth"] = x["is_rth"].astype(float)
    x["sig"] = x["sig"].astype(float)
    if "stop_px" not in x.columns:
        x["stop_px"] = np.nan
    x["stop_px"] = x["stop_px"].astype(float)
    return TLData(dataname=x)


def run_backtest(df: pd.DataFrame, start=None, end=None, cash=100_000.0,
                 slippage=TICK, commission=COMM, margin=MARGIN, **params):
    sub = df
    if start is not None:
        sub = sub[sub["dt"] >= pd.Timestamp(start)]
    if end is not None:
        sub = sub[sub["dt"] <= pd.Timestamp(end)]
    sub = sub.reset_index(drop=True)
    cerebro = bt.Cerebro(stdstats=False)
    cerebro.adddata(make_feed(sub))
    cerebro.addstrategy(TLStrategy, **params)
    cerebro.broker.setcash(cash)
    cerebro.broker.setcommission(commission=commission, mult=MULT, margin=margin,
                                 commtype=bt.CommInfoBase.COMM_FIXED)
    cerebro.broker.set_slippage_fixed(slippage)
    cerebro.addanalyzer(EquityRecorder, _name="eq")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    strat = cerebro.run()[0]
    return dict(strat=strat, equity=strat.analyzers.eq.get_analysis(),
                final=cerebro.broker.getvalue(),
                trades=pd.DataFrame(getattr(strat, "trade_rows", [])))
