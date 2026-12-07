#!/usr/bin/env python3
"""trend_lab 事件研究：突破信号后的前向收益（向量化，仅用于预筛，非最终结论）。

关键设计——**时间点基线**：
  纳指长期上行，任何时点做多都有正漂移；任何时点做空都有负漂移。
  直接把「突破后收益」与 0 比较会把 beta 当成 alpha。
  因此对每个入场 bar_no（0..25）与每个 horizon，先算「全样本无条件入场」的
  平均前向收益作为基线，事件收益减基线 = **超额收益**。

口径：
  - 信号在 bar i 收盘成立；成交在 bar i+1 **开盘**
  - 前向收益：h 根 bar 后收盘 / 当日最后一根收盘（EOD）
  - 成本：佣金 $1.25/边 ÷ $2/点 = 0.625 点/边 + 滑点 0.25 点/边
    → 往返 1.75 点 = $3.50/手（net 列已扣）
  - gross 列为纯价格收益（未扣成本、未含滑点）
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_data as D

COMM_PER_SIDE_PTS = 1.25 / D.MULT      # 0.625
SLIP_PTS = 0.25
COST_RT_PTS = 2 * (COMM_PER_SIDE_PTS + SLIP_PTS)   # 1.75

HORIZONS = (1, 2, 4, 8, 16, 26)


def daily_first(sig: pd.Series, day: pd.Series) -> pd.Series:
    nz = sig != 0
    rank = nz.groupby(day).cumsum()
    return sig.where(nz & (rank == 1), 0)


def _rth_arrays(f: pd.DataFrame):
    r = f[f["is_rth"]].reset_index(drop=True)
    return r


def baseline_by_bar(f: pd.DataFrame, horizons=HORIZONS) -> dict:
    """对每根 RTH bar 计算「下一根开盘入场」到各 horizon/EOD 的价格收益，
    再按入场 bar_no 取均值，作为时间点基线。返回 {key: {bar_no: mean_pts}}。"""
    r = _rth_arrays(f)
    o = r["open"].to_numpy(float); c = r["close"].to_numpy(float)
    bar_no = r["bar_no"].to_numpy(int); bars = r["bars_today"].to_numpy(int)
    day = r["rth_day"].to_numpy()
    n = len(r)
    # 当日最后一根下标
    last_idx = np.full(n, -1)
    cur_day, cur_last = None, -1
    for i in range(n - 1, -1, -1):
        if day[i] != cur_day:
            cur_day, cur_last = day[i], i
        last_idx[i] = cur_last

    res = {}
    for H in list(horizons) + [9999]:
        key = f"h{H}" if H != 9999 else "eod"
        vals = {}
        for b in range(26):
            xs = []
            for i in np.where(bar_no == b)[0]:
                j = i + 1
                if j >= n or day[j] != day[i]:
                    continue
                k = last_idx[i] if H == 9999 else min(j + H - 1, last_idx[i])
                if k < j:
                    continue
                xs.append(c[k] - o[j])
            vals[b] = (float(np.mean(xs)), len(xs)) if xs else (np.nan, 0)
        res[key] = vals
    return res


def event_table(f: pd.DataFrame, sig: pd.Series, horizons=HORIZONS,
                cost_rt: float = COST_RT_PTS, atr_col: str = "atr",
                base: dict | None = None, extra_ctx=()) -> pd.DataFrame:
    """返回每个事件的记录：gross/net points、超额收益（扣时间点基线）、MFE/MAE。"""
    if base is None:
        base = baseline_by_bar(f, horizons)
    r = _rth_arrays(f)
    idx = f.index[f["is_rth"]].to_numpy()
    sig_r = sig.loc[idx].to_numpy()
    o = r["open"].to_numpy(float); h = r["high"].to_numpy(float)
    l = r["low"].to_numpy(float); c = r["close"].to_numpy(float)
    atr = r[atr_col].to_numpy(float)
    day = r["rth_day"].to_numpy()
    bars = r["bars_today"].to_numpy(int)
    bar_no = r["bar_no"].to_numpy(int)
    n = len(r)
    last_idx = np.full(n, -1)
    cur_day, cur_last = None, -1
    for i in range(n - 1, -1, -1):
        if day[i] != cur_day:
            cur_day, cur_last = day[i], i
        last_idx[i] = cur_last

    recs = []
    for i in range(n):
        s = int(sig_r[i]) if np.isfinite(sig_r[i]) else 0
        if s == 0 or not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        j = i + 1
        if j >= n or day[j] != day[i]:
            continue
        ent = o[j]
        last = last_idx[i]
        mb = bar_no[j]
        row = dict(sig=s, entry=ent, atr=atr[i], bar_no=bar_no[j], day=str(day[i]),
                   n_remain=int(last - j + 1), sig_i=int(i))
        # 信号 bar 的上下文（用于事后切片/过滤，非前视）
        for ctx in ("atr_pct", "rvol", "rvol8", "above_ema50", "ema50_slope",
                    "ema200_dist", "gap", "day_ret", "day_range_prev"):
            if ctx in r.columns:
                row[ctx] = r[ctx].iloc[i]
        for ctx in tuple(extra_ctx):
            if ctx in r.columns:
                row[ctx] = r[ctx].iloc[i]
        for ctx in ("tests_20", "depth_20", "tests_26", "depth_26",
                    "tests_40", "depth_40", "tests_52", "depth_52",
                    "tests_78", "depth_78"):
            if ctx in r.columns:
                row[ctx] = r[ctx].iloc[i]
        for H in list(horizons) + [9999]:
            key = f"h{H}" if H != 9999 else "eod"
            k = last if H == 9999 else min(j + H - 1, last)
            if k < j:
                continue
            raw = c[k] - ent                      # 多头毛收益（点）
            b = base.get(key, {}).get(mb, (np.nan, 0))[0]
            row[f"gross_{key}"] = s * raw
            row[f"net_{key}"] = s * raw - cost_rt
            row[f"excess_{key}"] = s * (raw - b)  # 扣掉该入场时点的无条件漂移
            row[f"netatr_{key}"] = (s * raw - cost_rt) / atr[i]
            seg_h, seg_l = h[j:k + 1], l[j:k + 1]
            if s > 0:
                row[f"mfe_{key}"] = (seg_h.max() - ent) / atr[i]
                row[f"mae_{key}"] = (ent - seg_l.min()) / atr[i]
            else:
                row[f"mfe_{key}"] = (ent - seg_l.min()) / atr[i]
                row[f"mae_{key}"] = (seg_h.max() - ent) / atr[i]
        recs.append(row)
    return pd.DataFrame(recs)


def _t_dayclust(g: pd.DataFrame, col: str) -> float:
    byday = g.groupby("day")[col].mean().dropna()
    if len(byday) < 3:
        return np.nan
    return byday.mean() / (byday.std(ddof=1) / np.sqrt(len(byday)))


def summarize(ev: pd.DataFrame, keys=("h1", "h4", "h8", "h16", "eod")) -> pd.DataFrame:
    rows = []
    for side, g in ev.groupby("sig"):
        for k in keys:
            col = f"net_{k}"
            if col not in g or g[col].notna().sum() < 10:
                continue
            x = g[col].dropna()
            ex = g[f"excess_{k}"].dropna()
            rows.append(dict(
                side="LONG" if side > 0 else "SHORT", horizon=k, n=len(x),
                mean_pts=round(x.mean(), 2), median_pts=round(x.median(), 2),
                mean_atr=round(g[f"netatr_{k}"].mean(), 4),
                t_net=round(_t_dayclust(g, col), 2),
                excess_pts=round(ex.mean(), 2),
                t_excess=round(_t_dayclust(g, f"excess_{k}"), 2),
                hit=round(float((x > 0).mean() * 100), 1),
                mfe_atr=round(g[f"mfe_{k}"].mean(), 3),
                mae_atr=round(g[f"mae_{k}"].mean(), 3)))
    return pd.DataFrame(rows)


def report_family(f: pd.DataFrame, name: str, sig: pd.Series, dedupe: bool = True,
                  horizons=HORIZONS, base: dict | None = None):
    s = daily_first(sig, f["rth_day"]) if dedupe else sig
    ev = event_table(f, s, horizons=horizons, base=base)
    ev["family"] = name
    return ev, summarize(ev)


if __name__ == "__main__":
    import tl_signals as S
    f = S.build_all()
    base = baseline_by_bar(f)
    print("baseline eod by entry bar (mean pts, n):")
    print({k: (round(v[0], 1), v[1]) for k, v in base["eod"].items() if v[1] > 0})
    sig = S.donchian_signals(f, 20)
    ev, summ = report_family(f, "Donchian20", sig, base=base)
    print("\n", summ.to_string(index=False))
    print("ev", len(ev))
