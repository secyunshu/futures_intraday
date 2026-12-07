#!/usr/bin/env python3
"""阶段四：对阶段二全部组合同时计算 IS 与 OOS，测 IS-OOS 相关性。

若相关性≈0，说明阶段二的'优胜'是噪声，参数搜索没有真实信息。
"""
import itertools
import json

import numpy as np
import pandas as pd

import fastsim as F

BASE = dict(atr_n=14, brk_buf=0.1, ext_cap=99.0, range_cap=2.0, use_macd=True,
            use_vol=True, vol_mult=1.1, vol_look=8, hour_mask=list(range(9, 17)))
ENTRIES = [dict(name="A_sma30_slope0", sma_n=30, slope_abs=0.0),
           dict(name="B_sma20_slope2", sma_n=20, slope_abs=2.0),
           dict(name="C_sma50_slope5", sma_n=50, slope_abs=5.0)]


def main():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    data = F.prep(df)
    recs = []
    for e in ENTRIES:
        cache = F.build_arrays(dict(BASE, **e), data)
        for stop_atr, trail_start, trail_mult, tp_r, time_bars in itertools.product(
                (0.5, 0.7, 1.0), (0.75, 1.0, 1.5, 2.0), (1.0, 1.5, 2.5),
                (2.0, 3.0, 99.0), (2, 4, 8, 999)):
            P = dict(BASE, **e, stop_atr=stop_atr, be_r=1.0, trail_start=trail_start,
                     trail_mult=trail_mult, tp_r=tp_r, time_bars=time_bars)
            tri = F.simulate(P, data, end="2024-12-31", arr=cache)
            tro = F.simulate(P, data, start="2025-01-01", arr=cache)
            si, so = F.summarize(tri), F.summarize(tro)
            recs.append(dict(entry=e["name"], stop=stop_atr, trS=trail_start, trM=trail_mult,
                             tp=tp_r, tb=time_bars,
                             is_net=si["net"], is_n=si["n"], is_pf=si["pf"], is_dd=si["dd"],
                             oos_net=so["net"], oos_n=so["n"], oos_pf=so["pf"], oos_dd=so["dd"]))
    a = pd.DataFrame(recs)
    a.to_csv("research/stage4_is_oos.csv", index=False)
    print("组合数", len(a))
    print("IS 净>0 的比例: %.1f%%" % ((a.is_net > 0).mean() * 100))
    print("OOS 净>0 的比例: %.1f%%" % ((a.oos_net > 0).mean() * 100))
    c = a[["is_net", "oos_net"]].corr().iloc[0, 1]
    print(f"IS-OOS 相关系数: {c:.3f}")
    both = a[(a.is_net > 0) & (a.oos_net > 0)]
    print(f"IS、OOS 同时为正: {len(both)} 组 ({len(both)/len(a)*100:.1f}%)")
    if len(both):
        print("\n同时为正且 OOS>0 的前 8 组：")
        print(both.sort_values("oos_net", ascending=False).head(8)[
            ["entry", "stop", "trS", "trM", "tp", "tb", "is_net", "oos_net", "oos_n"]].to_string(index=False))


if __name__ == "__main__":
    main()
