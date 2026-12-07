#!/usr/bin/env python3
"""机制全覆盖测试：9 个策略家族的 Backtrader 原生实现（原生账户 = 最终口径）。

统一出场框架（可由各家族覆盖）：ATR 止损 + 可选 ATR 移动止损 + 可选 R 倍数止盈 + 可选时间止损。
入场由各家族定义；全部只在指定 ET 时段内开仓。
"""
import backtrader as bt

MULT = 2.0
TICK = 0.25
COMM = 1.25


class Base(bt.Strategy):
    params = dict(
        session=(9, 17),          # ET 开仓时段 [start, end)
        atr_n=14,
        stop_atr=1.0,             # 初始止损 ×ATR
        trail_atr=0.0,            # >0 启用移动止损（×ATR）
        tp_r=0.0,                 # >0 启用 R 倍数止盈
        time_bars=0,              # >0 启用时间止损
        allow_short=True,
        eod_flat=False,           # 收盘前强平（避免隔夜）
        eod_hour=16,
    )

    def __init__(self):
        self.atr = bt.indicators.ATR(self.data, period=self.p.atr_n)
        self.entry_px = self.stop_px = self.tp_px = None
        self.dir = 0
        self.bar_in = 0
        self.hi = self.lo = 0.0

    # ---- 子类实现
    def long_signal(self):
        return False

    def short_signal(self):
        return False

    def in_session(self):
        h = self.data.datetime.datetime(0).hour
        return self.p.session[0] <= h < self.p.session[1]

    def next(self):
        d = self.data
        if len(d) < 60 or self.atr[0] <= 0:
            return
        if self.p.eod_flat and self.position.size != 0 and d.datetime.datetime(0).hour >= self.p.eod_hour:
            self.close()
            return
        if self.position.size != 0:
            self._manage()
            return
        if not self.in_session():
            return
        A = self.atr[0]
        if self.long_signal():
            self.buy()
            self._arm(1, A)
        elif self.p.allow_short and self.short_signal():
            self.sell()
            self._arm(-1, A)

    def _arm(self, d, A):
        px = self.data.close[0]
        self.dir = d
        self.entry_px = px
        self.stop_px = px - d * self.p.stop_atr * A
        self.tp_px = px + d * self.p.tp_r * self.p.stop_atr * A if self.p.tp_r > 0 else None
        self.hi = self.lo = px
        self.bar_in = len(self)
        self.A0 = A

    def _manage(self):
        d = self.data
        dr = self.dir
        self.hi = max(self.hi, d.high[0]) if dr == 1 else self.hi
        self.lo = min(self.lo, d.low[0]) if dr == -1 else self.lo
        # 止损（盘中）
        if (dr == 1 and d.low[0] <= self.stop_px) or (dr == -1 and d.high[0] >= self.stop_px):
            self.close(); return
        if self.tp_px and ((dr == 1 and d.high[0] >= self.tp_px) or (dr == -1 and d.low[0] <= self.tp_px)):
            self.close(); return
        R = (d.close[0] - self.entry_px) * dr / (self.p.stop_atr * self.A0)
        if self.p.trail_atr > 0 and R >= 0.5:
            t = (self.hi - self.p.trail_atr * self.A0) if dr == 1 else (self.lo + self.p.trail_atr * self.A0)
            self.stop_px = max(self.stop_px, t) if dr == 1 else min(self.stop_px, t)
        if self.p.time_bars > 0 and len(self) - self.bar_in >= self.p.time_bars:
            self.close()


# ---------------- 家族 1：唐奇安通道突破
class Donchian(Base):
    params = dict(look=20)

    def __init__(self):
        super().__init__()
        self.hh = bt.indicators.Highest(self.data.high, period=self.p.look)
        self.ll = bt.indicators.Lowest(self.data.low, period=self.p.look)

    def long_signal(self):
        return self.data.close[0] > self.hh[-1]

    def short_signal(self):
        return self.data.close[0] < self.ll[-1]


# ---------------- 家族 2：布林带均值回归
class BollMR(Base):
    params = dict(sma_n=20, dev=2.0)

    def __init__(self):
        super().__init__()
        self.boll = bt.indicators.BollingerBands(self.data.close, period=self.p.sma_n, devfactor=self.p.dev)

    def long_signal(self):
        return self.data.close[0] < self.boll.lines.bot[0]

    def short_signal(self):
        return self.data.close[0] > self.boll.lines.top[0]

    def _manage(self):
        # 回到中轨即止盈
        m = self.boll.lines.mid[0]
        if (self.dir == 1 and self.data.close[0] >= m) or (self.dir == -1 and self.data.close[0] <= m):
            self.close(); return
        super()._manage()


# ---------------- 家族 3：RSI 反转
class RsiMR(Base):
    params = dict(rsi_n=14, lo=30.0, hi=70.0)

    def __init__(self):
        super().__init__()
        self._gain = None
        self._loss = None

    def _rsi(self):
        n = self.p.rsi_n
        d = self.data.close[0] - self.data.close[-1]
        g, l = max(d, 0.0), max(-d, 0.0)
        if self._gain is None:
            self._gain, self._loss = g, l
        else:
            self._gain = (self._gain * (n - 1) + g) / n
            self._loss = (self._loss * (n - 1) + l) / n
        if self._loss == 0:
            return 100.0 if self._gain > 0 else 50.0
        rs = self._gain / self._loss
        return 100 - 100 / (1 + rs)

    def long_signal(self):
        return self._rsi() < self.p.lo

    def short_signal(self):
        return self._rsi() > self.p.hi


# ---------------- 家族 4：开盘区间突破（09:30-10:00 定区间）
class ORB(Base):
    """真·开盘区间突破。

    富途 K 线时间戳是 bar **结束**时间，所以 09:30 开盘的第一根 RTH bar 标为 09:45。
    开盘区间 = 标号 09:45 与 10:00 两根（即 09:30-10:00）的高/低；10:00 之后才允许入场。
    """
    params = dict(end_hour=15, range_bars=2, long_only=False, short_only=False)

    def __init__(self):
        super().__init__()
        self.or_hi = self.or_lo = None
        self.or_ready_at = None
        self.range_end = (10, 0) if self.p.range_bars == 2 else (10, 30)

    def next(self):
        t = self.data.datetime.datetime(0)
        if (t.hour, t.minute) == self.range_end and len(self) > self.p.range_bars:
            n = self.p.range_bars
            self.or_hi = max(self.data.high[-k] for k in range(n))
            self.or_lo = min(self.data.low[-k] for k in range(n))
            self.or_ready_at = t
        super().next()

    def long_signal(self):
        return (not self.p.short_only) and self.data.close[0] > self.or_hi

    def short_signal(self):
        return (not self.p.long_only) and self.data.close[0] < self.or_lo

    def in_session(self):
        t = self.data.datetime.datetime(0)
        if self.or_ready_at is None or t <= self.or_ready_at:
            return False
        return 10 <= t.hour < self.p.end_hour

# ---------------- 家族 5：ATR 压缩后突破
class Squeeze(Base):
    params = dict(look=50, pct=0.9, brk=10)

    def __init__(self):
        super().__init__()
        self.atrm = bt.indicators.SimpleMovingAverage(self.atr, period=self.p.look)
        self.hh = bt.indicators.Highest(self.data.high, period=self.p.brk)
        self.ll = bt.indicators.Lowest(self.data.low, period=self.p.brk)

    def long_signal(self):
        return self.atr[0] < self.atrm[0] * self.p.pct and self.data.close[0] > self.hh[-1]

    def short_signal(self):
        return self.atr[0] < self.atrm[0] * self.p.pct and self.data.close[0] < self.ll[-1]


# ---------------- 家族 6：均线交叉趋势
class MaCross(Base):
    params = dict(fast=9, slow=30)

    def __init__(self):
        super().__init__()
        self.f = bt.indicators.SMA(self.data.close, period=self.p.fast)
        self.s = bt.indicators.SMA(self.data.close, period=self.p.slow)

    def long_signal(self):
        return self.f[0] > self.s[0] and self.f[-1] <= self.s[-1]

    def short_signal(self):
        return self.f[0] < self.s[0] and self.f[-1] >= self.s[-1]


# ---------------- 家族 7：VWAP 偏离回归
class VwapMR(Base):
    params = dict(dev_atr=1.0)

    def __init__(self):
        super().__init__()
        self.cum_pv = 0.0
        self.cum_v = 0.0
        self.cur_day = None

    def _vwap(self):
        t = self.data.datetime.datetime(0)
        if t.date() != self.cur_day:
            self.cur_day = t.date(); self.cum_pv = 0.0; self.cum_v = 0.0
        tp = (self.data.high[0] + self.data.low[0] + self.data.close[0]) / 3
        v = max(self.data.volume[0], 1.0)
        self.cum_pv += tp * v; self.cum_v += v
        return self.cum_pv / self.cum_v

    def next(self):
        self._vwap()
        super().next()

    def long_signal(self):
        return self.data.close[0] < self._vwap() - self.p.dev_atr * self.atr[0]

    def short_signal(self):
        return self.data.close[0] > self._vwap() + self.p.dev_atr * self.atr[0]


# ---------------- 家族 8：时段动量（14:00 后顺势）
class TimeMom(Base):
    params = dict(session=(14, 16), look=4)

    def long_signal(self):
        return self.data.close[0] > self.data.close[-self.p.look]

    def short_signal(self):
        return self.data.close[0] < self.data.close[-self.p.look]


# ---------------- 家族 9：缺口回补
class GapFade(Base):
    params = dict()

    def __init__(self):
        super().__init__()
        self.prev_close = None
        self.today = None

    def next(self):
        t = self.data.datetime.datetime(0)
        if self.today != t.date():
            self.today = t.date()
            self.gap_open = self.data.open[0]
        super().next()

    def in_session(self):
        h = self.data.datetime.datetime(0).hour
        return 9 <= h < 12

    def long_signal(self):
        return self.data.close[0] < self.gap_open - self.atr[0] * 0.5

    def short_signal(self):
        return self.data.close[0] > self.gap_open + self.atr[0] * 0.5
