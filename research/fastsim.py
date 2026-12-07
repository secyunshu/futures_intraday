#!/usr/bin/env python3
"""快速事件驱动模拟器（用于参数预筛，**非最终结论**）。

按项目约定：向量化/自写代码只能用于数据门禁与参数预筛，
任何收益结论最终必须由 Backtrader 原生账户复现（research/backtest_live_rules.py）。

与 live 口径一致：
  信号在 bar i 收盘产生，bar i+1 开盘成交（含滑点）
  风险 = clamp(max(0.7*ATR, |close-前3根摆动|), 0.6*ATR, 1.2*ATR)
  止损/止盈按盘中 high/low 判定；同一根内同时触发时保守假设**先止损**
"""
import numpy as np
import pandas as pd

MULT = 2.0
TICK = 0.25
COMM = 1.25          # 每边


def ema(x, n):
    a = 2 / (n + 1)
    out = np.empty_like(x)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = x[i] * a + out[i - 1] * (1 - a)
    return out


def atr_wilder(h, l, c, n=14):
    prev = np.roll(c, 1); prev[0] = c[0]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    out = np.empty_like(tr)
    if len(tr) < n:
        return np.full_like(tr, tr.mean())
    out[:n] = np.nan
    a = tr[:n].mean()
    out[n - 1] = a
    for i in range(n, len(tr)):
        a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out


def sma(x, n):
    s = pd.Series(x).rolling(n).mean().to_numpy()
    return s


def prep(df):
    c = df.close.to_numpy(float); h = df.high.to_numpy(float)
    l = df.low.to_numpy(float); v = df.volume.to_numpy(float)
    return dict(df=df, o=df.open.to_numpy(float), h=h, l=l, c=c, v=v,
                t=df.index, d0=None)


def simulate(P, data, start=None, end=None, arr=None):
    """跑一遍，返回 trade 列表与账户曲线。"""
    o, h, l, c, v = data["o"], data["h"], data["l"], data["c"], data["v"]
    n = len(c)
    cache = arr if arr is not None else build_arrays(P, data)
    mid, atr, hist, histp, dif, dea, medv = cache

    i0 = 60
    i1 = n - 1
    mask = np.ones(n, bool)
    if P.get("hour_mask") is not None:
        hours = data["t"].hour.to_numpy()
        mask = np.isin(hours, P["hour_mask"])
    if start is not None:
        i0 = max(i0, int(np.searchsorted(data["t"], start)))
    if end is not None:
        i1 = min(i1, int(np.searchsorted(data["t"], end)) - 1)

    pos = 0
    entry = stop = tp = risk = A0 = 0.0
    hi = lo = 0.0
    bar_in = 0
    trades = []
    for i in range(i0, i1 + 1):
        if pos != 0:
            # 盘中判定止损/止盈
            if pos == 1:
                hi = max(hi, h[i])
                if l[i] <= stop:
                    px = min(o[i], stop) - TICK
                    trades.append((pos, entry, px, risk, "STOP", data["t"][i]))
                    pos = 0; continue
                if tp and h[i] >= tp:
                    px = max(o[i], tp) - TICK
                    trades.append((pos, entry, px, risk, "TP", data["t"][i]))
                    pos = 0; continue
            else:
                lo = min(lo, l[i])
                if h[i] >= stop:
                    px = max(o[i], stop) + TICK
                    trades.append((pos, entry, px, risk, "STOP", data["t"][i]))
                    pos = 0; continue
                if tp and l[i] <= tp:
                    px = min(o[i], tp) + TICK
                    trades.append((pos, entry, px, risk, "TP", data["t"][i]))
                    pos = 0; continue
            # 收盘后的规则动作
            R = (c[i] - entry) * pos / risk
            newstop = stop
            if R >= P["be_r"]:
                newstop = max(newstop, entry) if pos == 1 else min(newstop, entry)
            if P["trail_mult"] > 0 and R >= P["trail_start"]:
                t = (hi - P["trail_mult"] * A0) if pos == 1 else (lo + P["trail_mult"] * A0)
                newstop = max(newstop, t) if pos == 1 else min(newstop, t)
            stop = newstop
            held = i - bar_in
            if held >= P["time_bars"] and R < 0.5:
                px = o[i + 1] - pos * TICK if i + 1 < n else c[i]
                trades.append((pos, entry, px, risk, "TIME", data["t"][i]))
                pos = 0; continue
            continue

        # 空仓：判定信号（用 i 的信号，i+1 开盘入场）
        if i + 1 > i1 or not mask[i]:
            continue
        a = atr[i]
        if not np.isfinite(a) or a <= 0:
            continue
        m = mid[i]
        if not np.isfinite(m) or not np.isfinite(mid[i - 2]):
            continue
        slope = m - mid[i - 2]
        if mid[i] is np.nan:
            continue
        p3h = max(h[i - 1], h[i - 2], h[i - 3])
        p3l = min(l[i - 1], l[i - 2], l[i - 3])
        rv = v[i] / medv[i] if medv[i] > 0 else np.nan
        hi_ = hist[i]; hip = hist[i - 1]
        rng = h[i] - l[i]
        dev = abs(c[i] - m)

        slope_thr = P.get("slope_abs")
        if slope_thr is None:
            slope_thr = P["slope_atr"] * a
        d = 0
        if (slope >= slope_thr and c[i] >= m - 0.5 * a
                and c[i] >= p3h + P["brk_buf"] * a and dev <= P["ext_cap"] * a
                and rng <= P["range_cap"] * a
                and (not P["use_macd"] or (hi_ > 0 and hi_ >= hip and dif[i] > dea[i]))
                and (not P["use_vol"] or (np.isfinite(rv) and rv >= P["vol_mult"]))):
            d = 1
        elif (slope <= -slope_thr and c[i] <= m + 0.5 * a
              and c[i] <= p3l - P["brk_buf"] * a and dev <= P["ext_cap"] * a
              and rng <= P["range_cap"] * a
              and (not P["use_macd"] or (hi_ < 0 and hi_ <= hip and dif[i] < dea[i]))
              and (not P["use_vol"] or (np.isfinite(rv) and rv >= P["vol_mult"]))):
            d = -1
        if d == 0:
            continue
        # 建仓
        swing = (p3l - 1.0) if d == 1 else (p3h + 1.0)
        risk = min(max(P["stop_atr"] * a, abs(c[i] - swing)), 1.2 * a)
        risk = max(risk, 0.6 * a)
        entry = o[i + 1] + d * TICK
        stop = entry - d * risk
        tp = entry + d * P["tp_r"] * risk
        A0 = a
        hi = lo = entry
        bar_in = i + 1
        pos = d
    return trades


def build_arrays(P, data):
    c, h, l, v = data["c"], data["h"], data["l"], data["v"]
    mid = sma(c, P["sma_n"])
    atr = atr_wilder(h, l, c, P["atr_n"])
    e12, e26 = ema(c, 12), ema(c, 26)
    dif = e12 - e26
    dea = ema(dif, 9)
    hist = dif - dea
    histp = np.roll(hist, 1)
    medv = pd.Series(v).rolling(P["vol_look"]).median().shift(1).to_numpy()
    return mid, atr, hist, histp, dif, dea, medv


def summarize(trades, start_equity=100000.0):
    if not trades:
        return dict(n=0, net=0.0, win=0.0, dd=0.0, pf=0.0, exp=0.0, sharpe=0.0)
    pnl = np.array([(px - en) * d * MULT - 2 * COMM for d, en, px, rk, why, t in trades])
    eq = start_equity + np.cumsum(pnl)
    peak = np.maximum.accumulate(eq)
    dd = ((peak - eq) / peak).max() * 100
    wins = pnl[pnl > 0]; losses = pnl[pnl <= 0]
    pf = wins.sum() / abs(losses.sum()) if len(losses) and losses.sum() != 0 else float("inf")
    Rs = np.array([(px - en) * d / rk for d, en, px, rk, why, t in trades])
    # 日频 Sharpe 近似：按交易日汇总
    days = pd.Series(pnl, index=pd.to_datetime([t for *_, t in trades])).groupby(level=0).sum()
    sharpe = (days.mean() / days.std() * np.sqrt(252)) if len(days) > 2 and days.std() > 0 else 0.0
    return dict(n=len(trades), net=pnl.sum(), win=(pnl > 0).mean() * 100, dd=dd, pf=pf,
                exp=Rs.mean(), sharpe=sharpe)
