#!/usr/bin/env python3
"""A–F 消融事件研究（严格按对话定义）。

A: 纯唐奇安突破
B: A + 至少 2 次独立阻力测试
C: A + 至少 3 次独立阻力测试
D: C + 回调低点抬高 (L1<L2<L3)
E: D + 波动率收缩 (回撤深度缩小)
F: E + 突破时成交量放大

指标：15/30/60/120 分钟（1/2/4/8 根）前向收益、EOD、假突破率、MFE/MAE、
扣成本期望、时间点基线超额、按年稳定性、信号数量。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_event as E
import tl_run as R
import tl_structure_b as SB

OUT = "results/ablation_event_ext.csv"
NS = (20, 40, 78, 104)
TOLS = (0.3, 0.4)
VARIANTS = ("A", "B", "C", "D", "E", "F")
HORIZ = (1, 2, 4, 8)


def summarize(ev: pd.DataFrame, pref: str, close: np.ndarray, last_idx: np.ndarray) -> dict:
    if len(ev) == 0:
        return {}
    rec = dict(n=len(ev))
    for h in HORIZ + ("eod",):
        key = "eod" if h == "eod" else f"h{h}"
        net = ev[f"net_{key}"].dropna()
        exc = ev[f"excess_{key}"].dropna()
        byday = ev.groupby("day")[f"excess_{key}"].mean().dropna()
        t = (byday.mean() / (byday.std(ddof=1) / np.sqrt(len(byday)))
             if len(byday) > 2 else np.nan)
        rec[f"net_{key}"] = round(float(net.mean()), 2) if len(net) else np.nan
        rec[f"exc_{key}"] = round(float(exc.mean()), 2) if len(exc) else np.nan
        rec[f"t_{key}"] = round(float(t), 2) if np.isfinite(t) else np.nan
    # 假突破：入场后 8 根内任一根收盘跌回阻力位下方
    Rcol = ev[f"{pref}_R"].to_numpy(float)
    fb = 0
    for row_i, (j0, nr, Rv) in enumerate(zip(ev["sig_i"].to_numpy(int) + 1,
                                             ev["n_remain"].to_numpy(int), Rcol)):
        k = int(min(j0 + 8, j0 + nr - 1))
        if k >= j0 and np.any(close[j0:k + 1] < Rv):
            fb += 1
    rec["false_break_pct"] = round(fb / len(ev) * 100, 1)
    rec["mfe8"] = round(float(ev["mfe_h8"].mean()), 2)
    rec["mae8"] = round(float(ev["mae_h8"].mean()), 2)
    rec["mfe_mae"] = round(rec["mfe8"] / rec["mae8"], 2) if rec["mae8"] else np.nan
    rec["hit_pct"] = round(float((ev["net_eod"] > 0).mean() * 100), 1)
    ev["year"] = pd.to_datetime(ev["day"]).dt.year
    for y, g in ev.groupby("year"):
        rec[f"y{y}"] = round(float(g["net_eod"].mean()), 1)
    return rec


def main():
    f = R.load_features()
    print("building features ...", flush=True)
    fb = SB.build_all_b(f, Ns=NS, tols=TOLS)
    base = E.baseline_by_bar(fb)
    rth = fb[fb["is_rth"]].reset_index(drop=True)
    close = rth["close"].to_numpy(float)
    rows = []
    for N in NS:
        for tol in TOLS:
            pref = f"stb{N}_{int(tol*100)}"
            for v in VARIANTS:
                sig = SB.signals_b(fb, pref, v)
                n_all = int((sig > 0).sum())
                sig_d = E.daily_first(sig, fb["rth_day"])
                ev = E.event_table(fb, sig_d, horizons=(1, 2, 4, 8), base=base,
                                   extra_ctx=(f"{pref}_R", f"{pref}_tests",
                                              f"{pref}_hl", f"{pref}_vcp"))
                rec = summarize(ev, pref, close, None)
                rec.update(N=N, tol=tol, variant=v, n_signals_raw=n_all)
                rows.append(rec)
                print(f"N={N} tol={tol} {v}: raw={n_all:>5} events={rec.get('n',0):>4} "
                      f"netEOD={rec.get('net_eod')} excEOD={rec.get('exc_eod')} "
                      f"t={rec.get('t_eod')} fb={rec.get('false_break_pct')}% "
                      f"MFE/MAE={rec.get('mfe_mae')}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
