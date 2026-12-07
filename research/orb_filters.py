#!/usr/bin/env python3
"""ORB 两个改进的条件化测试：
  A) 只在开盘区间偏窄时入场（or_width <= k * ATR）
  B) 只在开盘跳空与突破同向时入场
并做成本敏感性（滑点 0.25 / 0.5 / 1.0 点）。

全部 Backtrader 原生账户；IS=2020-04~2024-12，OOS=2025-01~2026-12。
"""
import itertools
import os

import backtrader as bt
import pandas as pd

import families as FAM

CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m_full.csv")


class ORBCond(FAM.ORB):
    params = dict(narrow_pct=0.0,      # >0：只在开盘区间处于近 N 日最窄的 (1-narrow_pct) 分位时才交易
                  narrow_look=20,
                  narrow_k=0.0,        # 兼容旧参数（相对 ATR），一般用 narrow_pct
                  wide_pct=0.0,        # >0：只在开盘区间处于近 N 日最宽的 wide_pct 分位时才交易
                  gap_filter=False,    # True = 只做与跳空同向的突破
                  gap_min=0.0)         # 跳空绝对值下限（点）

    def __init__(self):
        super().__init__()
        self.or_width = None
        self.gap = None
        self.prev_close = None
        self.widths = []

    def next(self):
        t = self.data.datetime.datetime(0)
        if t.hour == 10 and t.minute == 0 and len(self) > 4:
            n = self.p.range_bars
            self.or_hi = max(self.data.high[-k] for k in range(n))
            self.or_lo = min(self.data.low[-k] for k in range(n))
            self.or_ready_at = t
            self.or_width = self.or_hi - self.or_lo
            # 今日开盘 = 09:45 那根的 open；昨日收盘 = 上一交易日最后一根（16:00）close
            self.session_open = self.data.open[-1]
            pc = None
            for k in range(2, 100):
                try:
                    pt = self.data.datetime.datetime(-k)
                except Exception:
                    break
                if pt.date() != t.date() and pt.hour >= 15:
                    pc = self.data.close[-k]
                    break
            self.prev_close = pc
            self.gap = (self.session_open - pc) if pc is not None else None
            self.widths.append(self.or_width)
            if len(self.widths) > self.p.narrow_look + 1:
                self.widths.pop(0)
            prev = self.widths[:-1]
            self.width_thr = None
            self.width_wide_thr = None
            if len(prev) >= 10:
                srt = sorted(prev)
                if self.p.narrow_pct > 0:
                    idx = int(len(srt) * (1 - self.p.narrow_pct))
                    self.width_thr = srt[min(idx, len(srt) - 1)]
                if self.p.wide_pct > 0:
                    idx = int(len(srt) * (1 - self.p.wide_pct))
                    self.width_wide_thr = srt[min(idx, len(srt) - 1)]
        super().next()

    def _allow(self, d):
        if self.p.narrow_pct > 0:
            thr = getattr(self, "width_thr", None)
            if thr is None or self.or_width is None or self.or_width > thr:
                return False
        if self.p.narrow_k > 0:
            if self.or_width is None or self.or_width > self.p.narrow_k * self.atr[0]:
                return False
        if self.p.wide_pct > 0:
            thr = getattr(self, "width_wide_thr", None)
            if thr is None or self.or_width is None or self.or_width < thr:
                return False
        if self.p.gap_filter:
            if self.gap is None or abs(self.gap) < self.p.gap_min:
                return False
            if d == 1 and self.gap <= 0:
                return False
            if d == -1 and self.gap >= 0:
                return False
        return True

    def long_signal(self):
        return (not self.p.short_only) and self.data.close[0] > self.or_hi and self._allow(1)

    def short_signal(self):
        return (not self.p.long_only) and self.data.close[0] < self.or_lo and self._allow(-1)


def run(df, params, start, end, slip=0.25, comm=1.25):
    sub = df.loc[start:end]
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=sub))
    c.addstrategy(ORBCond, **params)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=comm, mult=FAM.MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(slip)
    c.addsizer(bt.sizers.FixedSize, stake=1)
    c.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    c.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    s = c.run()[0]
    ta = s.analyzers.ta.get_analysis(); dd = s.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    won = ta.get("won", {}).get("total", 0)
    return dict(n=n, pnl=pnl, win=won / n * 100 if n else 0,
                dd=dd.get("max", {}).get("drawdown", 0.0))


def main():
    df = pd.read_csv(CSV, parse_dates=["dt"]).set_index("dt").sort_index()
    base = dict(range_bars=2, end_hour=16, long_only=True, stop_atr=1.0, trail_atr=2.0)
    print(f"{'窄k':>5}{'跳空':>5}{'跳空min':>8}{'IS笔':>6}{'IS净$':>9}{'OOS笔':>6}{'OOS净$':>9}{'OOS胜率':>8}{'OOS回撤':>8}")
    out = []
    for narrow, gapf, gapmin in itertools.product((0.0, 0.2, 0.35, 0.5), (False, True), (0.0, 20.0)):
        if not gapf and gapmin > 0:
            continue
        P = dict(base, narrow_pct=narrow, gap_filter=gapf, gap_min=gapmin)
        i = run(df, P, "2020-04-01", "2024-12-31")
        o = run(df, P, "2025-01-01", "2026-12-03")
        out.append(dict(P, is_n=i["n"], is_pnl=round(i["pnl"]), oos_n=o["n"], oos_pnl=round(o["pnl"])))
        print(f"{narrow:>5}{str(gapf):>7}{gapmin:>8}{i['n']:>6}{i['pnl']:>9.0f}{o['n']:>6}{o['pnl']:>9.0f}"
              f"{o['win']:>8.1f}{o['dd']:>8.1f}", flush=True)
    pd.DataFrame(out).to_csv("research/orb_filters.csv", index=False)


if __name__ == "__main__":
    main()
