#!/usr/bin/env python3
"""时段无关的滚动通道（Donchian）vs 时段锚定的 ORB：正面对比。

三个问题：
  1. 滚动通道信号在一天中的真实分布（按实际成交，非"每日首信号"）；
  2. 滚动通道允许再入场 / 更长窗口 / 24 小时序列时，OOS 能否追上 ORB60；
  3. Donchian 的边际是否集中在某些时段。

用法：python run_rolling.py
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_data as D
import tl_engine as ENG
import tl_metrics as M
import tl_run as R

IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")
FULL = ("2020-04-26", "2026-12-02")


def rolling_channels(f: pd.DataFrame, source: str = "rth") -> pd.DataFrame:
    """在 RTH 或全量 24h 序列上计算滚动 Donchian（严格 shift(1)）。"""
    out = f.copy()
    if source == "rth":
        base = f["is_rth"]
        seq = f[base]
        for N in (13, 20, 26, 40, 52, 78, 104, 130):
            hi = seq["high"].rolling(N).max().shift(1)
            lo = seq["low"].rolling(N).min().shift(1)
            out[f"rch_hi_{N}"] = hi.reindex(f.index)
            out[f"rch_lo_{N}"] = lo.reindex(f.index)
    else:
        seq = f
        for N in (26, 52, 78, 104, 130):
            hi = seq["high"].rolling(N).max().shift(1)
            lo = seq["low"].rolling(N).min().shift(1)
            out[f"rch_hi_{N}"] = hi
            out[f"rch_lo_{N}"] = lo
    return out


def run_channel(f: pd.DataFrame, N: int, filt: dict, bt: dict, source="rth",
                start=FULL[0], end=FULL[1]):
    sig = pd.Series(0.0, index=f.index)
    valid = f["is_valid_day"].fillna(False).astype(bool) & f["is_rth"].fillna(False)
    up = (f["close"] > f[f"rch_hi_{N}"]) & valid
    dn = (f["close"] < f[f"rch_lo_{N}"]) & valid
    if filt.get("trend_align"):
        up &= f["close"] > f["ema50"]
        dn &= f["close"] < f["ema50"]
    sig[up] = 1.0
    sig[dn & ~up] = -1.0
    # 只做多 / 多空
    side = filt.get("side", "long")
    if side == "long":
        sig = sig.where(sig > 0, 0)
    elif side == "short":
        sig = sig.where(sig < 0, 0)
    # 止损参考：通道另一侧
    spx = pd.Series(np.nan, index=f.index)
    spx = spx.where(sig <= 0, f[f"rch_lo_{N}"])
    spx = spx.where(sig >= 0, f[f"rch_hi_{N}"])
    df = R.merge_sig(f, sig, spx)
    r = ENG.run_backtest(df, start=start, end=end, **bt)
    ed = M.equity_daily(r["equity"])
    return dict(st=M.stats(ed), ts=M.trade_stats(r["trades"]), trades=r["trades"],
                net=r["final"] - 100000)


def line(tag, o):
    return (f"{tag:<34} n={o['ts']['n']:>4} net={o['net']:>8.0f} "
            f"Sharpe={o['st']['sharpe']:>5.2f} DD={o['st']['max_dd']*100:>6.1f}% "
            f"PF={o['ts']['pf']:>4.2f} win={o['ts']['win']*100:>5.1f}%")


def main():
    f0 = R.load_features()
    print("building channels (rth + all-session) ...", flush=True)
    fr = rolling_channels(f0, "rth")
    fa = rolling_channels(f0, "all")

    base = dict(size_mode="fixed", fixed_size=1, max_entries_per_day=1)
    print("\n=== A. 滚动通道（RTH 序列）多头 + EMA50 + 1.5ATR 止损 + EOD ===")
    for N in (20, 26, 40, 52, 78, 104, 130):
        o1 = run_channel(fr, N, dict(trend_align=True, side="long"),
                         dict(base, stop_atr=1.5, exit_mode="stop"))
        o3 = run_channel(fr, N, dict(trend_align=True, side="long"),
                         dict(base, stop_atr=1.5, exit_mode="stop", max_entries_per_day=3))
        oref = run_channel(fr, N, dict(trend_align=True, side="long"),
                           dict(base, stop_mode="ref", exit_mode="stop"))
        print(line(f"D{N} 1/day", o1))
        print(line(f"D{N} 3/day", o3))
        print(line(f"D{N} ref-stop 1/day", oref))

    print("\n=== B. 滚动通道（全量 24h 序列）多头 + EMA50 + 1.5ATR 止损 + EOD ===")
    for N in (26, 52, 78, 104, 130):
        o = run_channel(fa, N, dict(trend_align=True, side="long"),
                        dict(base, stop_atr=1.5, exit_mode="stop"))
        print(line(f"A{N} (24h channel)", o))

    print("\n=== C. ORB60 基准（对照）===")
    import run_final as F
    cfg = F.FINALS["L_ORB60_REF"]
    o = F.run_cfg(f0, cfg, *FULL)
    print(line("ORB60 ref-stop EOD", dict(st=o["stats"], ts=o["tstats"],
                                          net=o["res"]["final"] - 100000)))

    # D. 最佳 Donchian 的入场时段分布（用交易表）
    print("\n=== D. 时段分布：D52（3/day, 1.5ATR）与 ORB60 的实际入场 ===")
    o52 = run_channel(fr, 52, dict(trend_align=True, side="long"),
                      dict(base, stop_atr=1.5, exit_mode="stop", max_entries_per_day=3))
    for name, tr in (("D52", o52["trades"]), ("ORB60", o["trades"])):
        if len(tr) == 0:
            continue
        t = tr.copy()
        t["entry_dt"] = pd.to_datetime(t["entry_dt"])
        t["hour"] = t.entry_dt.dt.hour
        t["pnl"] = t["pnl"].astype(float)
        print(f"\n{name}: {len(t)} 笔，按入场小时")
        g = t.groupby("hour").agg(n=("pnl", "size"), mean=("pnl", "mean"),
                                  total=("pnl", "sum"))
        g["share_%"] = (g["total"] / g["total"].sum() * 100).round(1)
        print(g.round(1).to_string())


if __name__ == "__main__":
    main()
