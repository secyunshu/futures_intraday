"""Deflated Sharpe Ratio（Bailey & Lopez de Prado 2014），按 v1.1 收益序列重算。

原 P0-3 用的是 v1.0 的日收益（年化 SR 1.20）与 N=200 的试验数假设。
这里改为：
  - 收益序列：v1.1 隔夜版（换月复权后的日权益）；
  - 试验数 N：按仓库里实际提交的扫描结果规模取 200 / 500 / 1000 / 2100 四档；
  - Var(SR) 沿用 P0-3 的锚点（由 N=200 时 SR0=0.0600 反解），以便与原文可比。

用法：python dsr.py [--adjusted]
"""
from __future__ import annotations
import sys
import numpy as np
import pandas as pd
import math


def _cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _ppf(p: float) -> float:
    """Acklam 有理逼近，绝对误差 < 1.15e-9。"""
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02,
         1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02,
         6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00,
         -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00,
         3.754408661907416e+00]
    plow, phigh = 0.02425, 1 - 0.02425
    if p < plow:
        q = math.sqrt(-2 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    if p > phigh:
        q = math.sqrt(-2 * math.log(1 - p))
        return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1)
    q = p - 0.5
    r = q * q
    return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1)


class norm:
    cdf = staticmethod(_cdf)
    ppf = staticmethod(_ppf)


import tl_data as D
import tl_run as R
import tl_signals as S
import tl_structure_b as SB
import tl_engine as ENG
import tl_metrics as M

GAMMA = 0.5772156649
EULER = np.e
SR0_ANCHOR, N_ANCHOR = 0.0600, 200          # P0_REVIEW 表格中的锚点（日频）


def var_sr() -> float:
    n = N_ANCHOR
    z1 = norm.ppf(1 - 1 / n)
    z2 = norm.ppf(1 - 1 / (n * EULER))
    bracket = (1 - GAMMA) * z1 + GAMMA * z2
    return (SR0_ANCHOR / bracket) ** 2


def sr0(n: int, v: float) -> float:
    z1 = norm.ppf(1 - 1 / n)
    z2 = norm.ppf(1 - 1 / (n * EULER))
    return np.sqrt(v) * ((1 - GAMMA) * z1 + GAMMA * z2)


def daily_returns(adjusted: bool) -> pd.Series:
    orig = D.load_mnq
    if adjusted:
        base = orig()
        adj = pd.read_csv("../../data/mnq_15m_rolladj.csv", parse_dates=["dt"]).set_index("dt")
        for c in ("open", "high", "low", "close"):
            base[c] = adj[c].reindex(base.dt).values
        D.load_mnq = lambda clean=True: base.copy()
    try:
        f = R.load_features(cache=not adjusted)
    finally:
        D.load_mnq = orig
    orb = S.orb_signals(f, 60, first_only=True)
    orb = orb.where((f["close"] > f["ema50"]) & f["is_valid_day"].fillna(False).astype(bool), 0.0)
    ost = R.build_stop_px(f, "ORB60", orb)
    fb = SB.build_b(f, 78, tol_atr=0.4)
    bl = SB.signals_b(fb, "stb78_40", "B")
    bst = SB.stop_ref_b(fb, "stb78_40", bl)
    sig = pd.Series(0.0, index=f.index); px = pd.Series(np.nan, index=f.index)
    sig = sig.where(orb <= 0, 1.0); px = px.where(orb <= 0, ost)
    t = (sig == 0) & (bl > 0); sig = sig.where(~t, 1.0); px = px.where(~t, bst)
    d = R.merge_sig(f, sig, px)
    r = ENG.run_backtest(d, start="2020-04-27", end="2026-12-04", stop_mode="ref", exit_mode="stop",
                         eod_flat=False, exit_next_open=True, max_entries_per_day=1,
                         cash=50000, size_mode="fixed", fixed_size=1)
    eq = M.equity_daily(r["equity"])
    return eq.pct_change().dropna(), r


def main() -> None:
    adjusted = "--adjusted" in sys.argv
    ret, r = daily_returns(adjusted)
    sr = ret.mean() / ret.std(ddof=1)
    skew = float(ret.skew())
    kurt = float(ret.kurtosis() + 3.0)      # 原始峰度（非超额）
    T = len(ret)
    v = var_sr()
    print(f"口径: {'换月复权' if adjusted else '未复权'} | 交易 {len(r['trades'])} 笔")
    print(f"T={T} 日, 日 SR={sr:.4f} (年化 {sr*np.sqrt(252):.2f}), 偏度 {skew:.2f}, 峰度 {kurt:.2f}")
    print(f"Var(SR)={v:.3e}（由 N=200、SR0=0.0600 反解）\n")
    print(f"{'试验数 N':>8}{'SR0':>9}{'DSR':>9}{'Bonferroni p':>14}")
    tstat = sr / (1 / np.sqrt(T))
    for n in (200, 500, 1000, 1700):
        s0 = sr0(n, v)
        denom = np.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr ** 2))
        dsr = norm.cdf((sr - s0) * np.sqrt(T - 1) / denom)
        print(f"{n:>8}{s0:>9.4f}{dsr:>9.3f}{min(1.0, 2*(1-norm.cdf(tstat))*n):>14.3f}")
    print(f"\n单次 t = {tstat:.2f} (p={2*(1-norm.cdf(tstat)):.4f})")


if __name__ == "__main__":
    main()
