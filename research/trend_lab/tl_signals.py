#!/usr/bin/env python3
"""trend_lab 特征/信号层：严格因果（只用 bar t 及之前的数据），不产生前视。

信号在 bar t 收盘后成立，成交在 bar t+1 开盘（Backtrader 默认行为亦如此）。

特征全部在 RTH（09:45…16:00 标签）序列上计算，再按时间戳映射回全量 15m 表；
非 RTH bar 的特征为 NaN，策略只在 RTH 内开仓。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_data as D

ATR_N = 14
RTH_WINDOWS = (8, 13, 20, 26, 40, 52, 78)


def _wilder_atr(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int = ATR_N) -> np.ndarray:
    prev = np.roll(c, 1)
    prev[0] = c[0]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prev), np.abs(l - prev)))
    out = np.full(len(tr), np.nan)
    if len(tr) < n + 1:
        return out
    a = tr[1:n + 1].mean()
    out[n] = a
    for i in range(n + 1, len(tr)):
        a = (a * (n - 1) + tr[i]) / n
        out[i] = a
    return out


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    a = 2.0 / (n + 1)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = x[i] * a + out[i - 1] * (1 - a)
    return out


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """输入全量 15m df（tl_data.load_mnq），返回同索引、带特征的 DataFrame。"""
    r = df[df["is_rth"]].copy().reset_index(drop=True)
    h, l, c, o, v = (r[k].to_numpy(float) for k in ("high", "low", "close", "open", "volume"))
    n = len(r)

    r["atr"] = _wilder_atr(h, l, c, ATR_N)
    atr = r["atr"].to_numpy(float)

    # ---- Donchian：过去 N 根（不含当前）的最高/最低
    for N in RTH_WINDOWS:
        r[f"dch_hi_{N}"] = pd.Series(h).rolling(N).max().shift(1).to_numpy()
        r[f"dch_lo_{N}"] = pd.Series(l).rolling(N).min().shift(1).to_numpy()

    # ---- 均线 / 斜率（RTH bar 序列）
    for N in (20, 50, 200):
        r[f"ema{N}"] = _ema(c, N)
    r["ema50_slope"] = r["ema50"].diff(10) / atr          # 10根(2.5h)斜率，ATR 归一
    r["ema200_dist"] = (r["close"] - r["ema200"]) / atr

    # ---- 成交量：相对过去 20 根中位数
    r["rvol"] = v / pd.Series(v).rolling(20).median().to_numpy()
    r["rvol8"] = v / pd.Series(v).rolling(8).median().to_numpy()

    # ---- 当日结构（按 rth_day 分组）
    g = r.groupby("rth_day")
    r["day_hi_prev"] = g["high"].transform(lambda s: s.cummax().shift(1))   # 不含当前
    r["day_lo_prev"] = g["low"].transform(lambda s: s.cummin().shift(1))
    r["day_open"] = g["open"].transform("first")
    r["day_range_prev"] = (r["day_hi_prev"] - r["day_lo_prev"]) / atr
    r["bar_no"] = g.cumcount()
    r["bars_today"] = g["dt"].transform("size")

    # ---- 前一日高低 / 收盘（PDH/PDL/PDC）
    daily = D.build_daily(df)
    daily["prev_high"] = daily["high"].shift(1)
    daily["prev_low"] = daily["low"].shift(1)
    daily["prev_close"] = daily["close"].shift(1)
    daily["prev_range"] = (daily["high"] - daily["low"]).shift(1)
    daily["prev_atr"] = (daily["high"] - daily["low"]).rolling(14).mean().shift(1)
    # 日线趋势 regime（严格 shift(1)，只用昨日及之前）
    daily["dma20"] = daily["close"].rolling(20).mean().shift(1)
    daily["dma50"] = daily["close"].rolling(50).mean().shift(1)
    daily["dma200"] = daily["close"].rolling(200).mean().shift(1)
    daily["prev_ret5"] = (daily["close"] / daily["close"].shift(5) - 1).shift(1)
    r = r.merge(daily[["day", "prev_high", "prev_low", "prev_close", "prev_range", "prev_atr",
                       "dma20", "dma50", "dma200", "prev_ret5"]],
                left_on="rth_day", right_on="day", how="left").drop(columns=["day"])

    # ---- ORB：开盘区间（前 2 根=30min，前 4 根=60min，前 1 根=15min）
    for k, name in ((1, "15"), (2, "30"), (4, "60")):
        hi = g["high"].transform(lambda s, k=k: s.iloc[:k].max())
        lo = g["low"].transform(lambda s, k=k: s.iloc[:k].min())
        r[f"orb{name}_hi"] = hi
        r[f"orb{name}_lo"] = lo
        r[f"orb{name}_done"] = r["bar_no"] >= k

    # ---- 波动率分位 / 收缩（过去 100 根 ATR 的百分位）
    r["atr_pct"] = r["atr"].rolling(100).apply(lambda s: (s.iloc[-1] > s.iloc[:-1]).mean(), raw=False)

    # ---- 结构质量：前高被测试次数、前高后的回撤深度
    for N in (20, 26, 40, 52, 78):
        hh = h
        level = r[f"dch_hi_{N}"].to_numpy()
        lo_level = r[f"dch_lo_{N}"].to_numpy()
        tests = np.full(n, np.nan)
        depth = np.full(n, np.nan)
        for i in range(N + 1, n):
            lv = level[i]
            if not np.isfinite(lv):
                continue
            win_h = h[i - N:i]
            tests[i] = np.sum(np.abs(win_h - lv) <= 0.10 * atr[i])
            # 前高形成后到当前的最小回撤（以 ATR 计）
            depth[i] = (lv - l[i - N:i].min()) / atr[i] if atr[i] > 0 else np.nan
        r[f"tests_{N}"] = tests
        r[f"depth_{N}"] = depth

    # ---- 事前波动率/区间特征（literature R4/R5：高波动日更好，须用事前代理）
    r["orb15_width"] = (r["orb15_hi"] - r["orb15_lo"]) / r["atr"]
    r["orb30_width"] = (r["orb30_hi"] - r["orb30_lo"]) / r["atr"]
    r["orb60_width"] = (r["orb60_hi"] - r["orb60_lo"]) / r["atr"]
    r["gap_abs"] = (r["day_open"] / r["prev_close"] - 1.0).abs() / (r["atr"] / r["close"])
    # 前一日 ATR 在过去 60 个交易日中的分位（严格只用 t-1 及之前）
    dtmp = daily[["day", "prev_atr"]].copy()
    dtmp["prev_atr_pct"] = dtmp["prev_atr"].rolling(60).apply(
        lambda x: (x.iloc[-1] > x.iloc[:-1]).mean() if len(x) > 1 else np.nan, raw=False)
    r = r.merge(dtmp[["day", "prev_atr_pct"]], left_on="rth_day", right_on="day",
                how="left").drop(columns=["day"])

    # ---- 动量/趋势背景
    r["ret1"] = r["close"].pct_change()
    r["ret4"] = r["close"].pct_change(4)
    r["day_ret"] = (r["close"] - r["day_open"]) / r["day_open"]
    r["above_ema50"] = (r["close"] > r["ema50"]).astype(float)
    valid = D.load_valid_days()
    r["is_valid_day"] = r["rth_day"].dt.strftime("%Y-%m-%d").isin(valid).astype(bool)
    r["above_dma20"] = (r["close"] > r["dma20"]).astype(float)
    r["above_dma50"] = (r["close"] > r["dma50"]).astype(float)
    r["above_dma200"] = (r["close"] > r["dma200"]).astype(float)
    r["gap"] = (r["day_open"] / r["prev_close"] - 1.0)

    # 映射回全量
    cols = [cc for cc in r.columns if cc not in df.columns]
    out = df.merge(r[["dt"] + cols], on="dt", how="left")
    return out


# ---------------- 信号构造 ----------------
def donchian_signals(f: pd.DataFrame, N: int, buf_atr: float = 0.0) -> pd.Series:
    """close 突破过去 N 根高点 + buf_atr*ATR。返回 +1/-1/0。"""
    up = f["close"] > f[f"dch_hi_{N}"] + buf_atr * f["atr"]
    dn = f["close"] < f[f"dch_lo_{N}"] - buf_atr * f["atr"]
    s = pd.Series(0, index=f.index, dtype=int)
    s[up] = 1
    s[dn & ~up] = -1
    return s


def orb_signals(f: pd.DataFrame, minutes: int = 30, buf_atr: float = 0.0,
                first_only: bool = True) -> pd.Series:
    """开盘区间突破。minutes ∈ {15,30,60}。first_only=True 时每日只取第一次突破。"""
    hi, lo = f[f"orb{minutes}_hi"], f[f"orb{minutes}_lo"]
    done = f[f"orb{minutes}_done"].fillna(False)
    up = (done & (f["close"] > hi + buf_atr * f["atr"])).fillna(False)
    dn = (done & (f["close"] < lo - buf_atr * f["atr"])).fillna(False)
    sig = pd.Series(0, index=f.index, dtype=int)
    sig[up] = 1
    sig[dn & ~up] = -1
    if first_only:
        first = f.groupby("rth_day")["dt"].transform("min")
        nz = sig != 0
        # 每 day 第一个非零信号的序号
        rank = nz.groupby(f["rth_day"]).cumsum()
        keep = nz & (rank == 1)
        sig = sig.where(keep, 0)
    return sig


def pdh_signals(f: pd.DataFrame, buf_atr: float = 0.0) -> pd.Series:
    """收盘突破前一交易日高/低点。"""
    up = f["close"] > f["prev_high"] + buf_atr * f["atr"]
    dn = f["close"] < f["prev_low"] - buf_atr * f["atr"]
    s = pd.Series(0, index=f.index, dtype=int)
    s[up.fillna(False)] = 1
    s[dn.fillna(False) & ~up.fillna(False)] = -1
    return s


def hod_signals(f: pd.DataFrame, N: int = 2) -> pd.Series:
    """突破当日截至上一根的最高价（日内新高），N=确认根数不需要。"""
    up = f["close"] > f["day_hi_prev"]
    dn = f["close"] < f["day_lo_prev"]
    s = pd.Series(0, index=f.index, dtype=int)
    s[up.fillna(False)] = 1
    s[dn.fillna(False) & ~up.fillna(False)] = -1
    return s


def apply_filters(f: pd.DataFrame, side: pd.Series, filters: dict) -> pd.Series:
    """对信号做过滤。filters 示例:
    dict(vol_min=1.2, atr_min_pct=0.2, atr_max_pct=1.0, test_min=2,
         bar_min=2, bar_max=20, trend_align=True, gap_dir=False)
    """
    m = pd.Series(True, index=f.index)
    if "vol_min" in filters:
        m &= f["rvol"] >= filters["vol_min"]
    if "atr_min_pct" in filters:
        m &= f["atr_pct"] >= filters["atr_min_pct"]
    if "atr_max_pct" in filters:
        m &= f["atr_pct"] <= filters["atr_max_pct"]
    if "test_min" in filters and "test_N" in filters:
        m &= f[f"tests_{filters['test_N']}"] >= filters["test_min"]
    if "depth_min" in filters and "depth_N" in filters:
        m &= f[f"depth_{filters['depth_N']}"] >= filters["depth_min"]
    if "bar_min" in filters:
        m &= f["bar_no"] >= filters["bar_min"]
    if "bar_max" in filters:
        m &= f["bar_no"] <= filters["bar_max"]
    if filters.get("trend_align"):
        align = (f["close"] > f["ema50"]) if side.iloc[0] > 0 else (f["close"] < f["ema50"])
        m &= align.fillna(False)
    if filters.get("gap_dir"):
        gapok = (f["gap"] > 0) | (f["gap"] < 0)  # 方向匹配在调用处处理
        m &= gapok.fillna(False)
    if filters.get("session_only_rth", True):
        m &= f["is_rth"].fillna(False)
    return side.where(m, 0)


def build_all(df: pd.DataFrame | None = None) -> pd.DataFrame:
    if df is None:
        df = D.load_mnq()
    return build_features(df)


if __name__ == "__main__":
    f = build_all()
    print(f.shape)
    print(f[["dt", "close", "atr", "dch_hi_20", "dch_lo_20", "ema50", "rvol",
             "orb30_hi", "prev_high", "tests_20", "depth_20", "atr_pct"]].tail(8).to_string())
    for N in RTH_WINDOWS:
        s = donchian_signals(f, N)
        print(f"Donchian N={N}: long {int((s>0).sum())} short {int((s<0).sum())}")
    for m in (15, 30, 60):
        s = orb_signals(f, m)
        print(f"ORB {m}: long {int((s>0).sum())} short {int((s<0).sum())}")
    s = pdh_signals(f)
    print("PDH/PDL:", int((s > 0).sum()), int((s < 0).sum()))
    s = hod_signals(f)
    print("HOD/LOD:", int((s > 0).sum()), int((s < 0).sum()))
