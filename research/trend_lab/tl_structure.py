#!/usr/bin/env python3
"""结构突破特征：前高被多次测试 + 低点逐步抬高（ascending structure / coil）。

对应分享对话「情况 B：多次测试阻力后的突破」：
  - 前高被多次测试（不是只形成一次）
  - 测试过程中低点逐步抬高
  - （可选）突破前波动率收缩
  - （可选）突破时成交量放大

严格因果：所有结构特征只用 bar t 及之前的已收线数据；信号在 bar t 收盘成立，
成交在 bar t+1 开盘。

特征定义
--------
对每根 RTH bar t，回看 L 根（t-L .. t-1）：
  R          = 回看窗口内最高价（前高）
  tests      = 窗口内「局部高点且触及 R - tol」的次数（tol = tol_atr × ATR）
  swing_lows = 窗口内的摆动低点（局部低点）
  hl_up      = 最近 m 个摆动低点严格抬高（每个至少高 min_rise_atr × ATR）
  test_lows_up = 最近若干个测试高点之后 3 根内的最低点依次抬高
  squeeze    = (R - 最近5根最低) / (R - 窗口最低) < squeeze_ratio（区间收敛）
  vol_ok     = 突破 bar 的量能 >= rvol_min × 过去20根中位
"""
from __future__ import annotations

import numpy as np
import pandas as pd

ATR_COL = "atr"


def _local_peaks(x: np.ndarray, thr: float) -> np.ndarray:
    """局部高点（>= 左右邻居）且值 >= thr。返回布尔数组。"""
    n = len(x)
    out = np.zeros(n, bool)
    if n < 3:
        return out
    out[1:-1] = (x[1:-1] >= x[:-2]) & (x[1:-1] >= x[2:]) & (x[1:-1] >= thr)
    return out


def _local_troughs(x: np.ndarray) -> np.ndarray:
    n = len(x)
    out = np.zeros(n, bool)
    if n < 3:
        return out
    out[1:-1] = (x[1:-1] <= x[:-2]) & (x[1:-1] <= x[2:])
    return out


def build_structure(f: pd.DataFrame, L: int, tol_atr: float = 0.15,
                    min_rise_atr: float = 0.05, m_swing: int = 2,
                    squeeze_ratio: float = 0.6) -> pd.DataFrame:
    """在 RTH 序列上计算结构特征，返回带 `st_*` 列的 DataFrame（RTH 行有值）。"""
    r = f[f["is_rth"]].copy().reset_index(drop=True)
    H = r["high"].to_numpy(float)
    Lo = r["low"].to_numpy(float)
    C = r["close"].to_numpy(float)
    A = r[ATR_COL].to_numpy(float)
    n = len(r)

    R = np.full(n, np.nan)          # 前高
    ntests = np.full(n, np.nan)     # 测试次数
    nswing = np.full(n, np.nan)     # 摆动低点数
    hl_up = np.full(n, np.nan)      # 最近摆动低点抬高
    testlows_up = np.full(n, np.nan)
    squeeze = np.full(n, np.nan)
    last_swing_low = np.full(n, np.nan)   # 最近摆动低点（用于止损）
    window_lo = np.full(n, np.nan)

    for i in range(L + 1, n):
        a = A[i]
        if not np.isfinite(a) or a <= 0:
            continue
        hs = H[i - L:i]
        ls = Lo[i - L:i]
        level = hs.max()
        R[i] = level
        tol = tol_atr * a
        peaks = _local_peaks(hs, level - tol)
        ntests[i] = peaks.sum()

        # 摆动低点
        tr = _local_troughs(ls)
        lows = ls[tr]
        nswing[i] = len(lows)
        if len(lows) >= m_swing:
            last = lows[-m_swing:]
            diffs = np.diff(last)
            hl_up[i] = float(np.all(diffs >= min_rise_atr * a))
            last_swing_low[i] = float(last[-1])
        elif len(lows) >= 1:
            last_swing_low[i] = float(lows[-1])

        # 测试高点之后 3 根内的最低点是否抬高
        pidx = np.where(peaks)[0]
        if len(pidx) >= 2:
            tl = []
            for j in pidx[-3:]:
                seg = ls[j + 1:min(j + 4, L)]
                if len(seg) == 0:
                    seg = ls[max(0, j - 1):j + 1]
                tl.append(seg.min())
            tl = np.array(tl)
            testlows_up[i] = float(np.all(np.diff(tl) >= 0))
        else:
            testlows_up[i] = 0.0

        # 收敛：最近 5 根最低距前高的距离 / 窗口最低距前高的距离
        wlo = ls.min()
        window_lo[i] = float(wlo)
        recent_lo = ls[-5:].min()
        denom = level - wlo
        squeeze[i] = float((level - recent_lo) / denom) if denom > 1e-9 else np.nan

    for name, arr in (("st_R", R), ("st_tests", ntests), ("st_nswing", nswing),
                      ("st_hl_up", hl_up), ("st_testlows_up", testlows_up),
                      ("st_squeeze", squeeze), ("st_last_swing_low", last_swing_low),
                      ("st_window_lo", window_lo)):
        r[name] = arr

    cols = ["dt"] + [c for c in r.columns if c.startswith("st_")]
    return f.merge(r[cols], on="dt", how="left")


def structure_signal(f: pd.DataFrame, L: int, min_tests: int = 2,
                     require_hl: bool = True, require_testlows: bool = False,
                     require_squeeze: bool = False, squeeze_ratio: float = 0.6,
                     buf_atr: float = 0.0, trend_align: bool = False,
                     rvol_min: float = 0.0, side: str = "long") -> pd.Series:
    """结构突破信号（+1 做多 / -1 做空）。"""
    valid = f["is_valid_day"].fillna(False).astype(bool) & f["is_rth"].fillna(False)
    R = f[f"st_R_{L}"]

    if side in ("long", "both"):
        up = (f["close"] > R + buf_atr * f["atr"]) & valid
    else:
        up = pd.Series(False, index=f.index)
    if side in ("short", "both"):
        dn = (f["close"] < f[f"st_window_lo_{L}"] - buf_atr * f["atr"]) & valid
    else:
        dn = pd.Series(False, index=f.index)

    m = pd.Series(True, index=f.index)
    m &= f[f"st_tests_{L}"].fillna(0) >= min_tests
    if require_hl:
        m &= f[f"st_hl_up_{L}"].fillna(0) > 0.5
    if require_testlows:
        m &= f[f"st_testlows_up_{L}"].fillna(0) > 0.5
    if require_squeeze:
        m &= f[f"st_squeeze_{L}"].fillna(1) <= squeeze_ratio
    if trend_align:
        m &= f["close"] > f["ema50"]
    if rvol_min > 0:
        m &= f["rvol"] >= rvol_min

    sig = pd.Series(0.0, index=f.index)
    sig[up & m] = 1.0
    sig[dn & m & (sig == 0)] = -1.0
    return sig


def build_all_structures(f: pd.DataFrame, windows=(20, 26, 40, 52),
                         tol_atr=0.15) -> pd.DataFrame:
    out = f.copy()
    for L in windows:
        s = build_structure(out, L, tol_atr=tol_atr)
        for c in s.columns:
            if c.startswith("st_"):
                out[f"{c}_{L}"] = s[c].values
    return out


def stop_ref(f: pd.DataFrame, L: int, sig: pd.Series) -> pd.Series:
    """结构止损：最近摆动低点（多头）/ 窗口高点（空头）。"""
    px = pd.Series(np.nan, index=f.index)
    px = px.where(sig <= 0, f[f"st_last_swing_low_{L}"])
    px = px.where(sig >= 0, f[f"st_R_{L}"])
    return px


if __name__ == "__main__":
    import tl_run as R
    f = R.load_features()
    print("building structures ...", flush=True)
    fs = build_all_structures(f)
    print(fs.shape)
    for L in (20, 26, 40, 52):
        base = fs["close"] > fs[f"st_R_{L}"]
        print(f"L={L}: 结构特征非空 {fs[f'st_tests_{L}'].notna().sum()}, "
              f"前高突破 bar {int(base.fillna(False).sum())}, "
              f"tests>=2 {int((fs[f'st_tests_{L}']>=2).sum())}, "
              f"hl_up {int((fs[f'st_hl_up_{L}']>0.5).sum())}")
