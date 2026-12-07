#!/usr/bin/env python3
"""检验 3：参数邻域热力图（2024-2025 样本内）。

目的：看最优点周围是"高原"还是"孤峰"。报告邻域中位数，而不是只报最优点。
"""
import itertools

import pandas as pd

import in_sample_2024_2025 as S

IS = ("2024-01-01", "2025-12-31")


def run(df, P):
    S.IS = IS
    return S.run(df, P, stake=4)


def main():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    rows = []
    print("切片 A：range_bars × end_hour × stop_atr（trail=2.5, gap=T, 只多）")
    for rb, eh, st in itertools.product((2, 3, 4, 5, 6), (12, 13, 14, 15, 16), (0.5, 0.75, 1.0, 1.5, 2.0)):
        P = dict(range_bars=rb, end_hour=eh, stop_atr=st, trail_atr=2.5, tp_r=0.0,
                 time_bars=0, gap_filter=True, eod_flat=False, long_only=True)
        r = run(df, P)
        rows.append(dict(rb=rb, eh=eh, st=st, ret=r["ret"] * 100, dd=r["dd"], n=r["n"]))
    a = pd.DataFrame(rows)
    a.to_csv("research/heatmap_a.csv", index=False)
    print(f"  组合 {len(a)}，最优点 {a.ret.max():.1f}%，邻域(前20)中位 {a.ret.nlargest(20).median():.1f}%，全体中位 {a.ret.median():.1f}%")
    print("\n  range_bars × end_hour 的收益矩阵（stop=1.0 切面）：")
    piv = a[a.st == 1.0].pivot(index="rb", columns="eh", values="ret")
    print(piv.round(1).to_string())

    print("\n切片 B：trail_atr × stop_atr（range=4, end=15, gap=T, 只多）")
    rows = []
    for tr, st in itertools.product((0.0, 1.5, 2.0, 2.5, 3.0, 3.5), (0.5, 0.75, 1.0, 1.5, 2.0)):
        P = dict(range_bars=4, end_hour=15, stop_atr=st, trail_atr=tr, tp_r=0.0,
                 time_bars=0, gap_filter=True, eod_flat=False, long_only=True)
        r = run(df, P)
        rows.append(dict(tr=tr, st=st, ret=r["ret"] * 100, dd=r["dd"], n=r["n"]))
    b = pd.DataFrame(rows)
    b.to_csv("research/heatmap_b.csv", index=False)
    print(f"  组合 {len(b)}，最优 {b.ret.max():.1f}%，邻域(前10)中位 {b.ret.nlargest(10).median():.1f}%，全体中位 {b.ret.median():.1f}%")
    piv2 = b.pivot(index="tr", columns="st", values="ret")
    print(piv2.round(1).to_string())


if __name__ == "__main__":
    main()
