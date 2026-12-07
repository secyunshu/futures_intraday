#!/usr/bin/env python3
"""判决检验：留出段小时效应 + 无条件对照。判据见 docs/PRE_REGISTRATION_hour_effect.md。"""
import numpy as np
import pandas as pd
import backtrader as bt

import in_sample_2024_2025 as S
import decompose_pnl as D

HOLD = (("2020-04-01", "2023-12-31"), ("2026-01-01", "2026-12-02"))


def trades_for(period, params):
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    sub = df.loc[period[0]:period[1]]
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=sub))
    c.addstrategy(D.Tracker, **params)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=1.25, mult=2.0, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(2.0)
    c.addsizer(bt.sizers.FixedSize, stake=1)
    st = c.run()[0]
    rows = []
    for t in st.trades:
        d = t["dir"]; e = t["entry"]; x = t["exit"]
        rows.append(dict(hour=t["entry_dt"].hour, net=(x - e) * d * 2.0 - 2.5))
    return pd.DataFrame(rows)


def z_vs_rest(df, hour, n_boot=20000, seed=0):
    net = df.net.values
    sel = (df.hour == hour).sum()
    if sel == 0:
        return 0.0, 0.0, 0
    m = df[df.hour == hour].net.mean()
    rng = np.random.default_rng(seed)
    draws = np.array([rng.choice(net, sel, replace=False).mean() for _ in range(n_boot)])
    z = (m - draws.mean()) / draws.std() if draws.std() > 0 else 0.0
    return m, z, sel


class FixedHour(S.ORBS):
    params = dict(entry_hour=13)

    def __init__(self):
        super().__init__()
        self.done = None

    def next(self):
        d = self.data
        t = d.datetime.datetime(0)
        if len(d) < 60 or self.atr[0] <= 0:
            return
        A = self.atr[0]
        if self.position.size != 0:
            super().next()
            return
        if t.hour == self.p.entry_hour and t.minute == 0 and self.done != t.date():
            self.done = t.date()
            self.dir = 1
            self.buy()
            px = d.close[0]
            self.entry_px = px; self.stop_px = px - 1.0 * A; self.tp_px = None
            self.A0 = A; self.hi = self.lo = px; self.bar_in = len(self)


def unconditional(period, hour):
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    c = bt.Cerebro(stdstats=False)
    c.adddata(bt.feeds.PandasData(dataname=df.loc[period[0]:period[1]]))
    c.addstrategy(FixedHour, entry_hour=hour, range_bars=4, end_hour=16, stop_atr=1.0,
                  trail_atr=2.5, tp_r=0.0, time_bars=0, gap_filter=False, long_only=True)
    c.broker.setcash(50000.0)
    c.broker.setcommission(commission=1.25, mult=2.0, commtype=bt.CommInfoBase.COMM_FIXED)
    c.broker.set_slippage_fixed(2.0)
    c.addsizer(bt.sizers.FixedSize, stake=1)
    c.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    st = c.run()[0]
    ta = st.analyzers.ta.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    return n, pnl, (pnl / n if n else 0.0)


def main():
    P = dict(range_bars=4, end_hour=15, stop_atr=1.0, trail_atr=2.5, tp_r=0.0,
             time_bars=0, gap_filter=True, eod_flat=False, long_only=True)
    allt = []
    for per in HOLD:
        t = trades_for(per, P)
        t["seg"] = per[0][:4] + "-" + per[1][:4]
        allt.append(t)
    d = pd.concat(allt, ignore_index=True)
    print(f"留出段交易 {len(d)} 笔（2020-2023 + 2026）\n")
    print(f"{'小时':>4}{'笔数':>6}{'每笔均值':>10}{'z':>7}{'去最好3笔':>10}")
    stats = {}
    for h in sorted(d.hour.unique()):
        sub = d[d.hour == h]
        m, z, n = z_vs_rest(d, h)
        trimmed = sub.net.sort_values(ascending=False).iloc[3:]
        tm = trimmed.mean() if len(trimmed) else 0
        stats[int(h)] = (m, z, n, tm)
        print(f"{h:>4}{n:>6}{m:>10.0f}{z:>7.2f}{tm:>10.0f}")

    others = [v[0] for k, v in stats.items() if k != 13]
    m13, z13, n13, tm13 = stats.get(13, (0, 0, 0, 0))
    c1 = m13 >= 1.5 * (np.mean(others) if others else 0)
    c2 = z13 >= 1.5
    c3 = tm13 > 0
    print(f"\n条件1 13:00均值 ≥ 1.5×其余: {m13:.0f} vs {1.5*np.mean(others):.0f} → {'过' if c1 else '不过'}")
    print(f"条件2 z ≥ 1.5: {z13:.2f} → {'过' if c2 else '不过'}")
    print(f"条件3 去最好3笔仍>0: {tm13:.0f} → {'过' if c3 else '不过'}")

    print("\n无条件对照（每天固定小时入场，不看跳空/突破）：")
    unc = {}
    for h in range(10, 16):
        n, pnl, per = unconditional(("2020-04-01", "2026-12-02"), h)
        unc[h] = per
        print(f"  {h}:00  {n:4d} 笔  每笔 ${per:+.1f}")
    c4 = m13 >= 2 * unc.get(13, 0) if unc.get(13, 0) > 0 else True
    print(f"\n条件4 策略13:00 ≥ 2× 无条件13:00({unc.get(13,0):.1f}): {m13:.0f} vs {2*unc.get(13,0):.0f} → {'过' if c4 else '不过'}")
    print(f"\n===== 判决: {'保留，可前向' if all([c1,c2,c3,c4]) else '归档'} =====")


if __name__ == "__main__":
    main()
