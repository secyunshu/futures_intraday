#!/usr/bin/env python3
"""情况 B 的连续质量分检验（对话最后建议）。

对所有纯唐奇安突破（A），用结构特征构造 0–100 质量分：
  tests        阻力独立测试次数
  hl_slope     测试间低点抬升斜率（/ATR）
  contraction  回撤深度收缩 (1 - depth_last/depth_first)
  rvol         突破 bar 相对量能
分数 = 各特征在全样本中的分位排名均值。
按分数分 5 组，比较前向收益/假突破/MFE-MAE；若单调递增则结构携带信息。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_event as E
import tl_run as R
import tl_structure_b as SB

OUT = "results/quality_score.csv"


def qrank(x: pd.Series) -> pd.Series:
    return x.rank(pct=True, na_option="bottom")


def summarize_group(g: pd.DataFrame, pref: str, close: np.ndarray) -> dict:
    Rcol = g[f"{pref}_R"].to_numpy(float)
    fb = 0
    for j0, nr, Rv in zip(g["sig_i"].to_numpy(int) + 1, g["n_remain"].to_numpy(int), Rcol):
        k = int(min(j0 + 8, j0 + nr - 1))
        if k >= j0 and np.any(close[j0:k + 1] < Rv):
            fb += 1
    byday = g.groupby("day")["excess_eod"].mean().dropna()
    t = byday.mean() / (byday.std(ddof=1) / np.sqrt(len(byday))) if len(byday) > 2 else np.nan
    return dict(n=len(g),
                net_h4=round(float(g["net_h4"].mean()), 2),
                net_eod=round(float(g["net_eod"].mean()), 2),
                exc_eod=round(float(g["excess_eod"].mean()), 2),
                t_exc=round(float(t), 2) if np.isfinite(t) else np.nan,
                mfe8=round(float(g["mfe_h8"].mean()), 2),
                mae8=round(float(g["mae_h8"].mean()), 2),
                fb_pct=round(fb / len(g) * 100, 1),
                hit_pct=round(float((g["net_eod"] > 0).mean() * 100), 1))


def main():
    f = R.load_features()
    print("building ...", flush=True)
    rows = []
    for N, tol in ((26, 0.3), (52, 0.3)):
        fb = SB.build_b(f, N, tol_atr=tol)
        pref = f"stb{N}_{int(tol*100)}"
        sig = SB.signals_b(fb, pref, "A")
        sig = E.daily_first(sig, fb["rth_day"])
        base = E.baseline_by_bar(fb)
        ev = E.event_table(fb, sig, horizons=(1, 2, 4, 8), base=base,
                           extra_ctx=(f"{pref}_R", f"{pref}_tests", f"{pref}_hl",
                                      f"{pref}_vcp", f"{pref}_depthratio",
                                      f"{pref}_hlslope"))
        rth = fb[fb["is_rth"]].reset_index(drop=True)
        close = rth["close"].to_numpy(float)
        ev = ev[ev.sig > 0].copy()
        ev["tests"] = ev[f"{pref}_tests"].fillna(0)
        ev["hl_slope"] = ev[f"{pref}_hlslope"].fillna(0)
        ev["contraction"] = 1 - ev[f"{pref}_depthratio"].clip(0, 1).fillna(1)
        ev["rvol"] = ev["rvol"].fillna(1) if "rvol" in ev else 1.0
        ev["score"] = (qrank(ev["tests"].clip(0, 5)) + qrank(ev["hl_slope"]) +
                       qrank(ev["contraction"]) + qrank(ev["rvol"])) / 4 * 100
        ev["quintile"] = pd.qcut(ev["score"], 5, labels=[1, 2, 3, 4, 5])
        print(f"\n=== N={N} tol={tol}: A 突破 {len(ev)} 个（每日首信号）===")
        print(f"score vs net_eod 相关: {np.corrcoef(ev.score, ev.net_eod)[0,1]:.3f}")
        recs = []
        for q, g in ev.groupby("quintile"):
            s = summarize_group(g, pref, close)
            s.update(N=N, tol=tol, group=f"Q{q}")
            recs.append(s)
            print(f"Q{q} n={s['n']:>4} score范围={g.score.min():>4.0f}-{g.score.max():>4.0f} "
                  f"netH4={s['net_h4']:>7.1f} netEOD={s['net_eod']:>7.1f} "
                  f"exc={s['exc_eod']:>7.1f} t={s['t_exc']:>5.1f} MFE/MAE={s['mfe8']:.2f}/{s['mae8']:.2f} "
                  f"假突破={s['fb_pct']:>4.1f}%")
        # 头尾对比
        top = ev[ev.score >= ev.score.quantile(0.9)]
        bot = ev[ev.score <= ev.score.quantile(0.5)]
        print(f"Top10% (n={len(top)}) netEOD={top.net_eod.mean():.1f} | "
              f"Bottom50% (n={len(bot)}) netEOD={bot.net_eod.mean():.1f}")
        rows += recs
    pd.DataFrame(rows).to_csv(OUT, index=False)
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
