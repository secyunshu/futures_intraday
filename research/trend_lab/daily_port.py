"""把 v1.1 的"趋势判断"移植到日 K，用日线方向决定日内做多还是做空。

v1.1 的入场由两部分组成（见 docs/trend_lab/RULES_COMBO.md §3/§4）：
  A ORB60：收盘 > 前 4 根 RTH bar 上沿 且 收盘 > EMA50
  B 情况B：收盘 > 前 78 根 RTH bar 最高价（独立测试 ≥2）
即"EMA50 对齐 + 突破"，不只是 EMA50。

移植到日 K 的两种写法：
  P1 只看 EMA50：昨日日线收盘 > 昨日日线 EMA50 → 今日只做多，否则只做空
  P2 EMA50 + 唐奇安突破：昨日收盘 > EMA50 且 > 前 N 日最高 → 今日只做多；
                        昨日收盘 < EMA50 且 < 前 N 日最低 → 今日只做空；其余日不交易

日线方向一律用**昨日已收盘**的日线判断，当日开盘前即确定，无前视。

用法：python daily_port.py
"""
from __future__ import annotations
import numpy as np
import pandas as pd

import daily_regime as DR
import tl_run as R
import tl_signals as S
import tl_structure_b as SB
import tl_engine as ENG
import tl_metrics as M

START, END = "2020-04-27", "2026-12-04"


def daily_frames(f: pd.DataFrame):
    g = f[f["is_rth"].fillna(False).astype(bool)].groupby("rth_day")
    close, hi, lo = g["close"].last(), g["high"].max(), g["low"].min()
    ema = close.ewm(span=50, adjust=False).mean()
    return close, hi, lo, ema


def run(f, sig, px):
    d = R.merge_sig(f, sig, px)
    r = ENG.run_backtest(d, start=START, end=END, stop_mode="ref", exit_mode="stop", eod_flat=False,
                         exit_next_open=True, max_entries_per_day=1, cash=50000,
                         size_mode="fixed", fixed_size=1)
    eq = M.equity_daily(r["equity"])
    return r, M.stats(eq)


def main() -> None:
    f = DR.features()
    close, hi, lo, ema = daily_frames(f)
    k = f["rth_day"]
    orb = S.orb_signals(f, 60, first_only=True)
    orb = orb.where(f["is_valid_day"].fillna(False).astype(bool), 0)
    up, dn = f["close"] > f["ema50"], f["close"] < f["ema50"]
    fb = SB.build_b(f, 78, tol_atr=0.4)
    bl = SB.signals_b(fb, "stb78_40", "B")
    bst = SB.stop_ref_b(fb, "stb78_40", bl)
    ost = R.build_stop_px(f, "ORB60", orb)

    # 基准
    sig = pd.Series(0.0, index=f.index); px = pd.Series(np.nan, index=f.index)
    s = (orb > 0) & up; sig = sig.where(~s, 1.0); px = px.where(~s, ost)
    s2 = (bl > 0) & (sig == 0); sig = sig.where(~s2, 1.0); px = px.where(~s2, bst)
    r0, st0 = run(f, sig, px)
    print(f"{'方案':<46}{'笔数':>6}{'CAGR':>8}{'回撤':>9}{'Sharpe':>8}")
    print(f"{'A 现状：纯多头（15m ORB60+B）':<46}{len(r0['trades']):>6}{st0['cagr']*100:>7.2f}%"
          f"{st0['max_dd']*100:>8.2f}%{st0['sharpe']:>8.2f}")

    # P1 只用 EMA50
    prev_c = k.map(close.shift(1)); prev_e = k.map(ema.shift(1))
    day_up = (prev_c > prev_e).fillna(False); day_dn = (prev_c < prev_e).fillna(False)
    print()
    report(f, orb, up, dn, bl, bst, ost, day_up, day_dn, "P1 日线 EMA50 → 日多做多/日空做空")

    # P2 EMA50 + 唐奇安突破（比较昨日收盘 vs 前 N 日最高/最低，不含昨日）
    for N in (20, 78):
        hiN = k.map(hi.shift(2).rolling(N).max())
        loN = k.map(lo.shift(2).rolling(N).min())
        u = ((prev_c > prev_e) & (prev_c > hiN)).fillna(False)
        d_ = ((prev_c < prev_e) & (prev_c < loN)).fillna(False)
        report(f, orb, up, dn, bl, bst, ost, u, d_, f"P2 日线 EMA50+突破{N}日高低 → 日多做多/日空做空")


def report(f, orb, up, dn, bl, bst, ost, day_up, day_dn, tag):
    sig = pd.Series(0.0, index=f.index); px = pd.Series(np.nan, index=f.index)
    s = ((orb > 0) & up) & day_up; sig = sig.where(~s, 1.0); px = px.where(~s, ost)
    s2 = (bl > 0) & day_up & (sig == 0); sig = sig.where(~s2, 1.0); px = px.where(~s2, bst)
    sh = ((orb < 0) & dn) & day_dn & (sig == 0); sig = sig.where(~sh, -1.0); px = px.where(~sh, f["orb60_hi"])
    r, st = run(f, sig, px)
    tr = r["trades"]
    print(f"{tag:<46}{len(tr):>6}{st['cagr']*100:>7.2f}%{st['max_dd']*100:>8.2f}%{st['sharpe']:>8.2f}")
    if len(tr):
        lo_ = tr[tr["dir"] > 0]; sh_ = tr[tr["dir"] < 0]
        print(f"     多头 {len(lo_):>3} 笔 ${lo_.pnl.sum():>8,.0f} | 空头 {len(sh_):>3} 笔 ${sh_.pnl.sum():>8,.0f}"
              f" | 有方向日占比 {100*(day_up|day_dn).mean():.0f}%")


if __name__ == "__main__":
    main()
