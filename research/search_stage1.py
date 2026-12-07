#!/usr/bin/env python3
"""阶段一：入场过滤器粗筛（固定默认出场）。**预筛用，非最终结论**。

IS = 2020-01-01 ~ 2024-12-31；OOS 暂不参与筛选，只记录。
评判：交易数、净盈亏、PF、胜率、最大回撤、逐年正收益年数。
"""
import itertools
import json
import sys
from collections import defaultdict

import pandas as pd

import fastsim as F

IS_END = "2024-12-31"


def load():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    return df


def year_stats(trades):
    by = defaultdict(float)
    for d, en, px, rk, why, t in trades:
        by[t.year] += (px - en) * d * F.MULT - 2 * F.COMM
    return dict(by)


def main():
    df = load()
    data = F.prep(df)
    base = dict(atr_n=14, brk_buf=0.1, ext_cap=2.5, range_cap=2.0,
                use_macd=True, use_vol=True, vol_mult=1.1, vol_look=8,
                stop_atr=0.7, be_r=1.0, trail_start=1.5, trail_mult=1.5,
                tp_r=3.0, time_bars=4, hour_mask=None)
    hours = {"全天": None, "美股时段": list(range(9, 17)), "盘前+美股": list(range(4, 17)),
             "排除午盘": [h for h in range(24) if not 11 <= h <= 13]}
    rows = []
    cache = {}
    for sma_n, slope, ext, rmask in itertools.product(
            (20, 30, 50), (0.0, 2.0, 5.0), (1.5, 2.5, 99.0), hours):
        P = dict(base, sma_n=sma_n, slope_abs=slope, ext_cap=ext, hour_mask=hours[rmask])
        k = (sma_n,)
        if k not in cache:
            cache[k] = F.build_arrays(P, data)
        tr = F.simulate(P, data, end=IS_END, arr=cache[k])
        s = F.summarize(tr)
        ys = year_stats(tr)
        pos_years = sum(1 for y, v in ys.items() if v > 0 and len(str(y)) == 4)
        n_years = len([y for y in ys])
        s.update(dict(sma=sma_n, slope=slope, ext=ext, mask=rmask,
                      pos_years=pos_years, years=n_years, yearly={str(k2): round(v) for k2, v in ys.items()}))
        rows.append(s)
    rows.sort(key=lambda r: -r["net"])
    with open("research/stage1_results.json", "w") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    print(f"{'sma':>4} {'slope':>5} {'ext':>5} {'时段':<8} {'笔数':>5} {'净$':>9} {'胜%':>5} {'PF':>5} {'回撤%':>6} {'正年':>5}")
    for r in rows[:20]:
        print(f"{r['sma']:>4} {r['slope']:>5} {r['ext']:>5} {r['mask']:<8} {r['n']:>5} "
              f"{r['net']:>9.0f} {r['win']:>5.1f} {r['pf']:>5.2f} {r['dd']:>6.1f} {r['pos_years']:>2}/{r['years']}")
    print("\n最差 5 组：")
    for r in rows[-5:]:
        print(f"{r['sma']:>4} {r['slope']:>5} {r['ext']:>5} {r['mask']:<8} {r['n']:>5} {r['net']:>9.0f}")


if __name__ == "__main__":
    main()
