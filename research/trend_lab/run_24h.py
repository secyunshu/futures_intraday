#!/usr/bin/env python3
"""24 小时 / 隔夜变体诊断（Backtrader 原生账户）。

变体：
  V0 RTH 基准（ORB60 + B，09:30-16:00，EOD）
  V1 RTH 入场 + 持有到次日 RTH 开盘（exit_next_open）
  V2 夜盘 ORB：18:00 开盘后 60 分钟区间，突破做多，持有到 16:00
  V3 夜盘 ORB：同上，持有到 17:00（期货收盘）
  V4 纯夜盘 ORB：18:00-09:30，09:30 现金开盘平仓
  V5 24h 结构 B：78 根 24h bar + >=2 次测试，持有到 16:00
  V6 24h 组合：夜盘 ORB + 24h B，持有到 16:00
  V7 24h 组合，持有到 17:00

成本：RTH 0.25 点；夜盘另测 1.0 / 1.5 点滑点。
数据：MNQ 15m 全时段（2020-04 ~ 2026-12）+ NQ 15m 2019-2020（真 OOS）。
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

import tl_engine as ENG
import tl_metrics as M
import tl_run as R
import tl_signals as S
import tl_structure_b as SB

ROLLS_2020 = pd.to_datetime([
    "2022-09-12", "2022-12-12", "2023-03-13", "2023-06-12", "2023-09-11",
    "2023-12-11", "2024-03-11", "2024-06-14", "2024-09-16", "2024-12-16",
    "2025-03-17", "2025-06-16", "2025-09-15", "2025-12-15", "2026-03-16",
    "2026-06-12",
])
ROLLS_2019 = pd.to_datetime([
    "2019-03-07", "2019-06-06", "2019-09-05", "2019-12-05", "2020-03-05",
])


def wilder_atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / n, adjust=False).mean()


def prep(df: pd.DataFrame, end_hm: int, rolls, start: str, end: str) -> pd.DataFrame:
    """把全时段 bar 转成"可交易窗口 + 模拟 RTH 日"的 frame。"""
    x = df.sort_values("dt").drop_duplicates("dt").reset_index(drop=True).copy()
    x = x[~((x.volume <= 0) & (x.high == x.low) & (x.open == x.close))]
    x = x[(x.high >= x[["open", "close"]].max(axis=1)) & (x.low <= x[["open", "close"]].min(axis=1))].copy()
    x["atr"] = wilder_atr(x, 14)
    x["ema50"] = x["close"].ewm(span=50, adjust=False).mean()
    x["hm"] = x.dt.dt.hour * 60 + x.dt.dt.minute
    # session: 18:00 开盘，次日 end_hm 结束
    x["sess"] = x.dt.dt.normalize() + pd.to_timedelta((x.dt.dt.hour >= 18).astype(int), unit="D")
    trade = (x["hm"] >= 18 * 60) | (x["hm"] <= end_hm)
    x["trade"] = trade
    x["bar_no"] = np.nan
    x["bars_today"] = np.nan
    x["is_rth"] = trade.astype(bool)
    # 每个 session 的完整 bar 数（18:00-17:00）用于剔除假日/半日
    full = x.groupby("sess").size()
    valid = set(full[full >= 85].index)
    for r in rolls:
        for k in (-1, 0, 1):
            valid.discard((r + pd.Timedelta(days=k)).normalize())
    valid = {d for d in valid if pd.Timestamp(start) <= d <= pd.Timestamp(end)}
    x["is_valid_day"] = x["sess"].isin(valid)
    # bar_no 只在可交易窗口内计数
    for sess, g in x[x["trade"]].groupby("sess"):
        x.loc[g.index, "bar_no"] = np.arange(len(g))
        x.loc[g.index, "bars_today"] = len(g)
    # 平移 -18h：让每个 session 落在同一日历日，复用引擎的"按日"逻辑
    x["dt"] = x["dt"] - pd.Timedelta(hours=18)
    x["rvol"] = 1.0
    return x


def orb_signal(x: pd.DataFrame, nrange: int = 4) -> tuple[pd.Series, pd.Series]:
    t = x[x["trade"]]
    first = t[t["bar_no"] < nrange].groupby("sess").agg(rh=("high", "max"), rl=("low", "min"))
    m = x.merge(first, left_on="sess", right_index=True, how="left")
    m.index = x.index
    brk = ((m["bar_no"] >= nrange) & (m["close"] > m["rh"])
           & (m["close"] > m["ema50"]) & m["is_valid_day"])
    m["brk"] = brk
    sig = brk & (m.groupby("sess")["brk"].cumsum() == 1)
    return sig, m["rl"]


def run(df, start, end, slip, **params):
    p = dict(stop_mode="ref", exit_mode="stop", eod_flat=True, max_entries_per_day=1,
             size_mode="fixed", fixed_size=1, slippage=slip)
    p.update(params)
    r = ENG.run_backtest(df, start=start, end=end, **p)
    eq = M.equity_daily(r["equity"])
    st = M.stats(eq)
    ts = M.trade_stats(r["trades"])
    return dict(n=ts["n"], net=r["final"] - 100000, cagr=st["cagr"] * 100,
                dd=st["max_dd"] * 100, sharpe=st["sharpe"], trades=r["trades"])


def main():
    out = []
    # ---------- 2020-2026 MNQ ----------
    raw = pd.read_csv("../../data/mnq_15m_full.csv", parse_dates=["dt"])
    f_rth = R.load_features()
    orb = R.build_signal(f_rth, "ORB60", dict(trend_align=True), "long")
    ost = R.build_stop_px(f_rth, "ORB60", orb)
    fb = SB.build_b(f_rth, 78, tol_atr=0.4)
    pref = "stb78_40"
    bl = SB.signals_b(fb, pref, "B"); bst = SB.stop_ref_b(fb, pref, bl)
    sig = pd.Series(0.0, index=f_rth.index); px = pd.Series(np.nan, index=f_rth.index)
    sig = sig.where(orb <= 0, 1.0); px = px.where(orb <= 0, ost)
    t = (sig == 0) & (bl > 0); sig = sig.where(~t, 1.0); px = px.where(~t, bst)
    df_rth = R.merge_sig(f_rth, sig, px)
    for slip in (0.25, 1.0):
        out.append(dict(period="2020-26", variant="V0 RTH基准", slip=slip,
                        **run(df_rth, "2020-04-27", "2026-12-02", slip)))
    out.append(dict(period="2020-26", variant="V1 RTH+隔夜到次日开盘", slip=0.25,
                    **run(df_rth, "2020-04-27", "2026-12-02", 0.25, eod_flat=False, exit_next_open=True)))
    out.append(dict(period="2020-26", variant="V1 RTH+隔夜到次日开盘", slip=1.0,
                    **run(df_rth, "2020-04-27", "2026-12-02", 1.0, eod_flat=False, exit_next_open=True)))

    for end_hm, tag in ((16 * 60, "16:00"), (17 * 60, "17:00")):
        x = prep(raw, end_hm, ROLLS_2020, "2020-04-27", "2026-12-03")
        osig, orl = orb_signal(x)
        stp = x["stop_px"] = orl.where(osig, np.nan)
        xo = x.copy(); xo["sig"] = osig.astype(float)
        for slip in (0.25, 1.0, 1.5):
            out.append(dict(period="2020-26", variant=f"V2 夜盘ORB→{tag}", slip=slip,
                            **run(xo, "2020-04-27", "2026-12-03", slip, entry_bar_max=200)))
    # V4 纯夜盘 ORB
    x4 = prep(raw, 9 * 60 + 30, ROLLS_2020, "2020-04-27", "2026-12-03")
    osig4, orl4 = orb_signal(x4)
    x4 = x4.copy(); x4["sig"] = osig4.astype(float); x4["stop_px"] = orl4.where(osig4, np.nan)
    for slip in (0.25, 1.0, 1.5):
        out.append(dict(period="2020-26", variant="V4 纯夜盘ORB→09:30", slip=slip,
                        **run(x4, "2020-04-27", "2026-12-03", slip, entry_bar_max=200)))

    # V5/V6/V7 24h B / 组合
    x16 = prep(raw, 16 * 60, ROLLS_2020, "2020-04-27", "2026-12-03")
    fb24 = SB.build_b(x16, 78, tol_atr=0.4)
    b24 = SB.signals_b(fb24, pref, "B"); b24s = SB.stop_ref_b(fb24, pref, b24)
    xb = fb24.copy(); xb["sig"] = b24.astype(float); xb["stop_px"] = b24s
    for slip in (0.25, 1.0, 1.5):
        out.append(dict(period="2020-26", variant="V5 24h结构B(N78)→16:00", slip=slip,
                        **run(xb, "2020-04-27", "2026-12-03", slip, entry_bar_max=200)))
    osig16, orl16 = orb_signal(x16)
    xc = x16.copy()
    sigc = pd.Series(0.0, index=xc.index); pxc = pd.Series(np.nan, index=xc.index)
    sigc = sigc.where(osig16 <= 0, 1.0); pxc = pxc.where(osig16 <= 0, orl16)
    tt = (sigc == 0) & (b24 > 0); sigc = sigc.where(~tt, 1.0); pxc = pxc.where(~tt, b24s)
    xc["sig"] = sigc; xc["stop_px"] = pxc
    for slip in (0.25, 1.0, 1.5):
        out.append(dict(period="2020-26", variant="V6 24h组合(ORB+B78)→16:00", slip=slip,
                        **run(xc, "2020-04-27", "2026-12-03", slip, entry_bar_max=200)))

    # ---------- 2019-2020 OOS ----------
    raw19 = pd.read_csv("../../data/nq_15m_2019_2020.csv", parse_dates=["dt"])
    x19 = prep(raw19, 16 * 60, ROLLS_2019, "2019-01-02", "2020-04-24")
    o19, rl19 = orb_signal(x19)
    xo19 = x19.copy(); xo19["sig"] = o19.astype(float); xo19["stop_px"] = rl19.where(o19, np.nan)
    for slip in (0.25, 1.0):
        out.append(dict(period="2019-20OOS", variant="V2 夜盘ORB→16:00", slip=slip,
                        **run(xo19, "2019-01-02", "2020-04-25", slip, entry_bar_max=200)))
    fb19 = SB.build_b(x19, 78, tol_atr=0.4)
    b19 = SB.signals_b(fb19, pref, "B"); b19s = SB.stop_ref_b(fb19, pref, b19)
    xb19 = fb19.copy(); xb19["sig"] = b19.astype(float); xb19["stop_px"] = b19s
    for slip in (0.25, 1.0):
        out.append(dict(period="2019-20OOS", variant="V5 24h结构B(N78)→16:00", slip=slip,
                        **run(xb19, "2019-01-02", "2020-04-25", slip, entry_bar_max=200)))
    d = pd.DataFrame(out)
    d.to_csv("results/session24_variants.csv", index=False)
    pd.set_option("display.width", 200)
    print(d.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
