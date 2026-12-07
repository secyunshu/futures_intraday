#!/usr/bin/env python3
"""trend_lab 策略构建与单次回测入口。

把「家族 + 过滤器」构造成逐 bar 信号列（严格因果），再交给 Backtrader 原生账户回测。
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import tl_data as D
import tl_engine as ENG
import tl_event as E
import tl_metrics as M
import tl_signals as S

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "results", "features.pkl")


def load_features(cache: bool = True) -> pd.DataFrame:
    if cache and os.path.exists(CACHE):
        try:
            x = pd.read_pickle(CACHE)
            x["is_valid_day"] = x["is_valid_day"].fillna(False).astype(bool)
            return x
        except Exception:
            pass
    f = S.build_all()
    if cache:
        f.to_pickle(CACHE)
    return f


def family_signal(f: pd.DataFrame, family: str, **params) -> pd.Series:
    fam = family.upper()
    if fam.startswith("D"):
        return S.donchian_signals(f, int(fam[1:]), buf_atr=params.get("buf_atr", 0.0))
    if fam.startswith("ORB"):
        return S.orb_signals(f, int(fam[3:]), buf_atr=params.get("buf_atr", 0.0),
                             first_only=params.get("first_only", True))
    if fam == "PDH":
        return S.pdh_signals(f, buf_atr=params.get("buf_atr", 0.0))
    if fam == "HOD":
        return S.hod_signals(f)
    raise ValueError(family)


def struct_N_for(family: str) -> int:
    fam = family.upper()
    if fam.startswith("D"):
        return int(fam[1:])
    if fam.startswith("ORB"):
        return 26
    return 26


def apply_filters(f: pd.DataFrame, sig: pd.Series, filt: dict | None,
                  struct_N: int = 26, orb_w: str = "60") -> pd.Series:
    """对多空信号分别应用过滤器；filt 为空则原样返回。"""
    ORBW = orb_w
    long_m = pd.Series(True, index=f.index)
    short_m = pd.Series(True, index=f.index)
    # 数据门禁：非有效交易日一律不出信号（45 假日 + 13 半日市 + 16 换月日）
    valid = f["is_valid_day"].fillna(False).astype(bool)
    long_m &= valid
    short_m &= valid
    if not filt:
        out0 = sig.copy()
        out0[(sig > 0) & ~valid] = 0
        out0[(sig < 0) & ~valid] = 0
        return out0
    if "rvol_min" in filt:
        both = f["rvol"] >= filt["rvol_min"]
        long_m &= both
        short_m &= both
    if "rvol_max" in filt:
        both = f["rvol"] <= filt["rvol_max"]
        long_m &= both
        short_m &= both
    if "atr_pct_min" in filt:
        both = f["atr_pct"] >= filt["atr_pct_min"]
        long_m &= both
        short_m &= both
    if "atr_pct_max" in filt:
        both = f["atr_pct"] <= filt["atr_pct_max"]
        long_m &= both
        short_m &= both
    if "tests_min" in filt:
        both = f[f"tests_{struct_N}"] >= filt["tests_min"]
        long_m &= both
        short_m &= both
    if "depth_min" in filt:
        both = f[f"depth_{struct_N}"] >= filt["depth_min"]
        long_m &= both
        short_m &= both
    if filt.get("trend_align"):
        long_m &= (f["close"] > f["ema50"])
        short_m &= (f["close"] < f["ema50"])
    if filt.get("ema200_align"):
        long_m &= (f["close"] > f["ema200"])
        short_m &= (f["close"] < f["ema200"])
    if filt.get("dma200_align"):
        long_m &= (f["above_dma200"] > 0.5)
        short_m &= (f["above_dma200"] < 0.5)
    if filt.get("dma50_align"):
        long_m &= (f["above_dma50"] > 0.5)
        short_m &= (f["above_dma50"] < 0.5)
    if filt.get("gap_align"):
        long_m &= (f["gap"] > 0)
        short_m &= (f["gap"] < 0)
    if "prev_atr_pct_min" in filt:
        both = f["prev_atr_pct"] >= filt["prev_atr_pct_min"]; long_m &= both; short_m &= both
    if "prev_atr_pct_max" in filt:
        both = f["prev_atr_pct"] <= filt["prev_atr_pct_max"]; long_m &= both; short_m &= both
    if "gap_abs_min" in filt:
        both = f["gap_abs"] >= filt["gap_abs_min"]; long_m &= both; short_m &= both
    if "gap_abs_max" in filt:
        both = f["gap_abs"] <= filt["gap_abs_max"]; long_m &= both; short_m &= both
    if "orb_width_min" in filt or "orb_width_max" in filt:
        if "orb_width_min" in filt:
            both = f[f"orb{ORBW}_width"] >= filt["orb_width_min"]; long_m &= both; short_m &= both
        if "orb_width_max" in filt:
            both = f[f"orb{ORBW}_width"] <= filt["orb_width_max"]; long_m &= both; short_m &= both
    out = sig.copy()
    out[(sig > 0) & ~long_m.fillna(False)] = 0
    out[(sig < 0) & ~short_m.fillna(False)] = 0
    return out


def build_signal(f: pd.DataFrame, family: str, filt: dict | None = None,
                 side: str = "both", **params) -> pd.Series:
    sig = family_signal(f, family, **params)
    orb_w = family[3:] if family.upper().startswith("ORB") else "60"
    sig = apply_filters(f, sig, filt, struct_N_for(family), orb_w)
    if side == "long":
        sig = sig.where(sig > 0, 0)
    elif side == "short":
        sig = sig.where(sig < 0, 0)
    return sig.fillna(0).astype(float)


def build_stop_px(f: pd.DataFrame, family: str, sig: pd.Series) -> pd.Series:
    """区间/通道另一侧的止损参考价（用于 stop_mode='ref'）。"""
    fam = family.upper()
    px = pd.Series(np.nan, index=f.index)
    if fam.startswith("ORB"):
        m = fam[3:]
        long_side = f[f"orb{m}_lo"]
        short_side = f[f"orb{m}_hi"]
    elif fam.startswith("D"):
        n = fam[1:]
        long_side = f[f"dch_lo_{n}"]
        short_side = f[f"dch_hi_{n}"]
    elif fam == "PDH":
        long_side, short_side = f["prev_low"], f["prev_high"]
    elif fam == "HOD":
        long_side, short_side = f["day_lo_prev"], f["day_hi_prev"]
    else:
        return px
    px = px.where(sig <= 0, long_side)
    px = px.where(sig >= 0, short_side)
    return px


def build_combo(f: pd.DataFrame, long_family: str, long_filt: dict | None,
                short_family: str, short_filt: dict | None) -> tuple[pd.Series, pd.Series]:
    """多空双袖组合：多头来自 long_family，空头来自 short_family，方向各自过滤。
    返回 (sig, stop_px)，stop_px 为各自「区间另一侧」的止损参考价。"""
    ls = build_signal(f, long_family, long_filt, "long")
    ss = build_signal(f, short_family, short_filt, "short")
    sig = (ls + ss).clip(-1, 1).astype(float)
    px = pd.Series(np.nan, index=f.index)
    lpx = build_stop_px(f, long_family, ls)
    spx = build_stop_px(f, short_family, ss)
    px = px.where(sig <= 0, lpx)      # 多头
    px = px.where(sig >= 0, spx)      # 空头
    return sig, px


def merge_sig(df: pd.DataFrame, sig: pd.Series, stop_px: pd.Series | None = None) -> pd.DataFrame:
    out = df.copy()
    out["sig"] = sig.reindex(out.index).fillna(0).astype(float)
    out["stop_px"] = (stop_px.reindex(out.index) if stop_px is not None else np.nan)
    return out


def run(f: pd.DataFrame, family: str, filt: dict | None = None, side: str = "both",
        start="2020-04-26", end="2026-12-02", cash=100_000.0,
        bt_params: dict | None = None, slippage=None, commission=None, **fam_params):
    sig = build_signal(f, family, filt, side, **fam_params)
    stop_px = build_stop_px(f, family, sig)
    df = merge_sig(f, sig, stop_px)
    bp = dict(bt_params or {})
    kw = {}
    if slippage is not None:
        kw["slippage"] = slippage
    if commission is not None:
        kw["commission"] = commission
    res = ENG.run_backtest(df, start=start, end=end, cash=cash, **bp, **kw)
    eq = res["equity"]
    ed = M.equity_daily(eq)
    st = M.stats(ed)
    ts = M.trade_stats(res["trades"])
    return dict(signal=sig, res=res, equity_daily=ed, stats=st, trade_stats=ts,
                trades=res["trades"], final=res["final"])


if __name__ == "__main__":
    import time
    t0 = time.time()
    f = load_features()
    print(f"features {f.shape} in {time.time()-t0:.1f}s")
    # 冒烟测试：D26 突破，固定 1 手，1.5ATR 止损 + 2.5ATR 移动
    t0 = time.time()
    out = run(f, "D26", side="both", start="2024-01-01", end="2024-12-31",
              bt_params=dict(stop_atr=1.5, exit_mode="stoptrail", trail_atr=2.5,
                             size_mode="fixed", fixed_size=1, max_entries_per_day=3))
    print(f"backtest 2024 in {time.time()-t0:.1f}s")
    print(out["stats"])
    print(out["trade_stats"])
    print(out["trades"].head(10).to_string())
    print("n trades", len(out["trades"]))
