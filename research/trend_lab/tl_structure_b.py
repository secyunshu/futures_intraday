#!/usr/bin/env python3
"""情况 B 精确实现：按用户与 GPT 对话第二段的定义。

定义（严格对齐对话）：
  N           唐奇安周期（26 / 52，另测 13/20/40）
  R           过去 N 根（不含当前）最高价
  tol         阻力容差 = tol_atr × ATR（对话建议 0.2~0.3）
  独立测试     窗口内局部高点且 high >= R - tol；
              相邻测试间隔 >= min_sep 根，且两次测试之间出现 >= pullback_min×ATR 的回撤，
              否则合并为同一次测试
  L1..Lk      每两次独立测试之间的最低价
  hl_up       L1 < L2 < ...（回调低点不断抬高）
  vcp         回撤深度 (R-L) 逐步缩小，且末次 <= vcp_ratio × 首次
  breakout    Close > R + buf×ATR
  volume      突破 bar 的 rvol >= rvol_min
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _local_max(hs: np.ndarray) -> np.ndarray:
    n = len(hs)
    out = np.zeros(n, bool)
    if n >= 3:
        out[1:-1] = (hs[1:-1] >= hs[:-2]) & (hs[1:-1] >= hs[2:])
    if n > 0:
        out[int(np.argmax(hs))] = True
    return out


def _independent_tests(hs: np.ndarray, ls: np.ndarray, level: float, tol: float,
                       atr: float, min_sep: int, pullback_min: float) -> tuple[list[int], list[float]]:
    """返回 (独立测试的局部高点下标, 相邻测试之间的最低价列表)。"""
    cand = np.where(_local_max(hs) & (hs >= level - tol))[0]
    kept: list[int] = []
    for j in cand:
        if not kept:
            kept.append(int(j))
            continue
        last = kept[-1]
        if j - last < min_sep:
            if hs[j] > hs[last]:
                kept[-1] = int(j)
            continue
        seg = ls[last + 1:j]
        if len(seg) and seg.min() <= min(hs[last], hs[j]) - pullback_min * atr:
            kept.append(int(j))
        else:
            if hs[j] > hs[last]:
                kept[-1] = int(j)
    lows = []
    for k in range(1, len(kept)):
        seg = ls[kept[k - 1] + 1:kept[k]]
        if len(seg):
            lows.append(float(seg.min()))
    return kept, lows


def build_b(f: pd.DataFrame, N: int, tol_atr: float = 0.25,
            min_sep: int = 3, pullback_min: float = 0.3,
            vcp_ratio: float = 0.6) -> pd.DataFrame:
    r = f[f["is_rth"]].copy().reset_index(drop=True)
    H = r["high"].to_numpy(float)
    Lo = r["low"].to_numpy(float)
    A = r["atr"].to_numpy(float)
    n = len(r)

    R = np.full(n, np.nan)
    tests = np.full(n, np.nan)
    hl = np.full(n, np.nan)
    vcp = np.full(n, np.nan)
    L_last = np.full(n, np.nan)
    L_first = np.full(n, np.nan)
    depth_ratio = np.full(n, np.nan)
    hl_slope = np.zeros(n)

    for i in range(N + 1, n):
        a = A[i]
        if not np.isfinite(a) or a <= 0:
            continue
        hs = H[i - N:i]
        ls = Lo[i - N:i]
        level = float(hs.max())
        R[i] = level
        kept, lows = _independent_tests(hs, ls, level, tol_atr * a, a,
                                        min_sep, pullback_min)
        tests[i] = len(kept)
        if len(lows) >= 2:
            d = np.diff(lows)
            hl[i] = 1.0 if np.all(d > 0) else 0.0
            depth = np.array([level - x for x in lows])
            dd = np.diff(depth)
            ok = np.all(dd < 0) and depth[-1] <= vcp_ratio * depth[0]
            vcp[i] = 1.0 if ok else 0.0
            depth_ratio[i] = depth[-1] / depth[0] if depth[0] > 0 else np.nan
            L_last[i] = lows[-1]
            L_first[i] = lows[0]
            hl_slope[i] = (lows[-1] - lows[0]) / a
        elif len(lows) == 1:
            hl[i] = 0.0
            vcp[i] = 0.0
            L_last[i] = lows[0]
            L_first[i] = lows[0]
        else:
            hl[i] = 0.0
            vcp[i] = 0.0

    pref = f"stb{N}_{int(tol_atr*100)}"
    out = {f"{pref}_R": R, f"{pref}_tests": tests, f"{pref}_hl": hl,
           f"{pref}_vcp": vcp, f"{pref}_Llast": L_last,
           f"{pref}_Lfirst": L_first, f"{pref}_depthratio": depth_ratio,
           f"{pref}_hlslope": hl_slope}
    add = r[["dt"]].copy()
    for k, v in out.items():
        add[k] = v
    return f.merge(add, on="dt", how="left")


def signals_b(f: pd.DataFrame, pref: str, variant: str, buf_atr: float = 0.0,
              rvol_min: float = 1.2) -> pd.Series:
    """variant ∈ A/B/C/D/E/F。"""
    valid = f["is_valid_day"].fillna(False).astype(bool) & f["is_rth"].fillna(False)
    R = f[f"{pref}_R"]
    brk = (f["close"] > R + buf_atr * f["atr"]) & valid
    m = pd.Series(True, index=f.index)
    v = variant.upper()
    if v in ("B", "C", "D", "E", "F"):
        need = 2 if v == "B" else 3
        m &= f[f"{pref}_tests"].fillna(0) >= need
    if v in ("D", "E", "F"):
        m &= f[f"{pref}_hl"].fillna(0) > 0.5
    if v in ("E", "F"):
        m &= f[f"{pref}_vcp"].fillna(0) > 0.5
    if v == "F":
        m &= f["rvol"].fillna(0) >= rvol_min
    sig = pd.Series(0.0, index=f.index)
    sig[brk & m] = 1.0
    return sig


def stop_ref_b(f: pd.DataFrame, pref: str, sig: pd.Series) -> pd.Series:
    lp = f[f"{pref}_Llast"]
    return lp.where(sig > 0, np.nan)


def build_all_b(f: pd.DataFrame, Ns=(26, 52), tols=(0.2, 0.3)) -> pd.DataFrame:
    out = f
    for N in Ns:
        for tol in tols:
            out = build_b(out, N, tol_atr=tol)
    return out
