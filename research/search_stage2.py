#!/usr/bin/env python3
"""阶段二：在最优入场组合上搜索出场参数。**预筛用，非最终结论**。"""
import itertools
import json
from collections import defaultdict

import pandas as pd

import fastsim as F

IS_END = "2024-12-31"
ENTRIES = [
    dict(name="A_sma30_slope0", sma_n=30, slope_abs=0.0, ext_cap=99.0),
    dict(name="B_sma20_slope2", sma_n=20, slope_abs=2.0, ext_cap=99.0),
    dict(name="C_sma50_slope5", sma_n=50, slope_abs=5.0, ext_cap=99.0),
]


def year_stats(trades):
    by = defaultdict(float)
    for d, en, px, rk, why, t in trades:
        by[t.year] += (px - en) * d * F.MULT - 2 * F.COMM
    return by


def main():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    data = F.prep(df)
    base = dict(atr_n=14, brk_buf=0.1, range_cap=2.0, use_macd=True, use_vol=True,
                vol_mult=1.1, vol_look=8, hour_mask=list(range(9, 17)))
    rows = []
    total = len(ENTRIES) * 3 * 4 * 3 * 3 * 4
    done = 0
    for e in ENTRIES:
        cache = F.build_arrays(dict(base, **e), data)
        for stop_atr, trail_start, trail_mult, tp_r, time_bars in itertools.product(
                (0.5, 0.7, 1.0), (0.75, 1.0, 1.5, 2.0), (1.0, 1.5, 2.5),
                (2.0, 3.0, 99.0), (2, 4, 8, 999)):
            P = dict(base, **e, stop_atr=stop_atr, be_r=1.0, trail_start=trail_start,
                     trail_mult=trail_mult, tp_r=tp_r, time_bars=time_bars)
            tr = F.simulate(P, data, end=IS_END, arr=cache)
            s = F.summarize(tr)
            ys = year_stats(tr)
            s.update(dict(entry=e["name"], stop_atr=stop_atr, trail_start=trail_start,
                          trail_mult=trail_mult, tp_r=tp_r, time_bars=time_bars,
                          pos_years=sum(1 for k, v in ys.items() if v > 0), years=len(ys),
                          yearly={str(k): round(v) for k, v in ys.items()}))
            rows.append(s)
            done += 1
    rows.sort(key=lambda r: -(r["net"] if r["n"] >= 400 else -1e9))
    with open("research/stage2_results.json", "w") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    print(f"共 {done} 组，展示净盈亏前 15（要求 ≥400 笔）：\n")
    print(f"{'入场':<16}{'stop':>5}{'trailS':>7}{'trailM':>7}{'tp':>5}{'time':>5}{'笔数':>6}{'净$':>9}{'PF':>6}{'回撤%':>6}{'正年':>6}")
    for r in rows[:15]:
        print(f"{r['entry']:<16}{r['stop_atr']:>5}{r['trail_start']:>7}{r['trail_mult']:>7}"
              f"{r['tp_r']:>5}{r['time_bars']:>5}{r['n']:>6}{r['net']:>9.0f}{r['pf']:>6.2f}"
              f"{r['dd']:>6.1f}{r['pos_years']:>3}/{r['years']}")


if __name__ == "__main__":
    main()
