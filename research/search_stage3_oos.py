#!/usr/bin/env python3
"""阶段三：把阶段二的优胜组合拿到样本外（2025-01-01 ~ 2026-12-02）检验。"""
import json
import statistics

import pandas as pd

import fastsim as F

BASE = dict(atr_n=14, brk_buf=0.1, ext_cap=99.0, range_cap=2.0, use_macd=True,
            use_vol=True, vol_mult=1.1, vol_look=8, hour_mask=list(range(9, 17)))


def run(df, data, P, start=None, end=None):
    tr = F.simulate(P, data, start=start, end=end, arr=F.build_arrays(P, data))
    return F.summarize(tr)


def main():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    data = F.prep(df)
    rows = json.load(open("research/stage2_results.json"))
    cands = [r for r in rows if r["n"] >= 400][:12]
    print(f"{'入场':<15}{'trS':>5}{'trM':>5}{'time':>5} | {'IS净$':>8}{'IS PF':>6} | {'OOS净$':>8}{'OOS PF':>7}{'OOS笔数':>7}{'OOS回撤%':>8}")
    for c in cands:
        e = next(x for x in (
            dict(sma_n=30, slope_abs=0.0), dict(sma_n=20, slope_abs=2.0), dict(sma_n=50, slope_abs=5.0))
            if x["sma_n"] == int(c["entry"].split("sma")[1][:2]))
        P = dict(BASE, **e, stop_atr=c["stop_atr"], be_r=1.0, trail_start=c["trail_start"],
                 trail_mult=c["trail_mult"], tp_r=c["tp_r"], time_bars=c["time_bars"])
        oos = run(df, data, P, start="2025-01-01")
        print(f"{c['entry']:<15}{c['trail_start']:>5}{c['trail_mult']:>5}{c['time_bars']:>5} | "
              f"{c['net']:>8.0f}{c['pf']:>6.2f} | {oos['net']:>8.0f}{oos['pf']:>7.2f}"
              f"{oos['n']:>7}{oos['dd']:>8.1f}")


if __name__ == "__main__":
    main()
