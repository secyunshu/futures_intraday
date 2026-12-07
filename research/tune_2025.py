#!/usr/bin/env python3
"""日内趋势跟踪：**只用 2025 年**调参，2026 做样本外。

纪律：选参代码只读 2025 数据；2026 结果在最后一次性输出，不参与任何选择。
预筛用 fastsim（非最终口径），最终 3 名用 Backtrader 原生复现。
"""
import itertools
import json

import pandas as pd

import fastsim as F

IS = ("2025-01-01", "2025-12-31")
OOS = ("2026-01-01", "2026-12-31")


def load():
    df = pd.read_csv("data/mnq_15m_full.csv", parse_dates=["dt"]).set_index("dt").sort_index()
    return F.prep(df), df


def run(P, data, arr, win):
    tr = F.simulate(P, data, start=win[0], end=win[1], arr=arr)
    return F.summarize(tr), tr


def main():
    data, df = load()
    base = dict(atr_n=14, vol_look=8, be_r=1.0, trail_start=1.5,
                stop_atr=1.0, trail_mult=2.0, tp_r=99.0, time_bars=999)
    hours = {"US": list(range(9, 17)), "ALL": None, "PRETH": list(range(4, 17))}

    # ---------- 阶段 1：入场过滤器（固定默认出场）
    stage1 = []
    for sma, slope, ext, rng, macd, vol, sess in itertools.product(
            (20, 30, 50), (0.0, 2.0, 5.0), (2.5, 99.0), (2.0, 99.0),
            (True, False), (True, False), ("US", "ALL")):
        P = dict(base, sma_n=sma, slope_abs=slope, ext_cap=ext, range_cap=rng,
                 use_macd=macd, use_vol=vol, vol_mult=1.1, hour_mask=hours[sess],
                 brk_buf=0.1)
        arr = F.build_arrays(P, data)
        s, tr = run(P, data, arr, IS)
        if s["n"] < 120 or s["net"] <= 0:
            continue
        stage1.append(dict(par=P, n=s["n"], net=s["net"], pf=s["pf"], dd=s["dd"], win=s["win"]))
    stage1.sort(key=lambda r: -r["net"])
    print(f"阶段1：{len(stage1)} 组在 2025 为正（≥120 笔），取前 12 组进阶段2\n")
    for r in stage1[:12]:
        P = r["par"]
        print(f"  sma{P['sma_n']} slope{P['slope_abs']} ext{P['ext_cap']} rng{P['range_cap']} "
              f"macd{int(P['use_macd'])} vol{int(P['use_vol'])} | 2025 净 ${r['net']:7,.0f} "
              f"({r['n']:4d}笔 PF{r['pf']:.2f} DD{r['dd']:.1f}%)")

    # ---------- 阶段 2：出场参数
    stage2 = []
    for r in stage1[:12]:
        for stop, trail, tp, tb in itertools.product((0.7, 1.0, 1.5), (2.0, 2.5, 0.0), (99.0, 3.0, 2.0), (999, 8, 4)):
            P = dict(r["par"], stop_atr=stop, trail_mult=trail, tp_r=tp, time_bars=tb)
            arr = F.build_arrays(P, data)
            s, tr = run(P, data, arr, IS)
            if s["n"] < 120 or s["net"] <= 0:
                continue
            stage2.append(dict(P_raw={k: v for k, v in P.items() if not isinstance(v, list)},
                               n=s["n"], net=s["net"], pf=s["pf"], dd=s["dd"], win=s["win"],
                               stop=stop, trail=trail, tp=tp, tb=tb, hour_mask=P["hour_mask"]))
    stage2.sort(key=lambda r: -r["net"])
    print(f"\n阶段2：{len(stage2)} 组在 2025 为正，取前 10 组做样本外\n")
    kept = stage2[:10]
    with open("research/tune_2025_selected.json", "w") as f:
        json.dump([{k: v for k, v in r.items() if k != "hour_mask"} |
                   {"hour_mask": r["hour_mask"]} for r in kept], f, ensure_ascii=False, indent=1)

    # ---------- 一次性样本外
    print(f"{'sm':>4}{'slope':>6}{'ext':>5}{'rng':>5}{'macd':>5}{'vol':>4}{'stop':>5}{'trail':>6}{'tp':>5}{'tb':>5}"
          f"{'2025净$':>9}{'2026净$':>9}{'2026笔':>7}{'2026PF':>7}{'2026DD':>7}")
    oos_ok = 0
    for r in kept:
        P = dict(r["P_raw"])
        P["hour_mask"] = r["hour_mask"]
        P.update(stop_atr=r["stop"], trail_mult=r["trail"], tp_r=r["tp"], time_bars=r["tb"])
        arr = F.build_arrays(P, data)
        o, _ = run(P, data, arr, OOS)
        flag = "OK" if o["net"] > 0 else "XX"
        if o["net"] > 0:
            oos_ok += 1
        print(f"{P['sma_n']:>4}{P['slope_abs']:>6.1f}{P['ext_cap']:>5.1f}{P['range_cap']:>5.1f}"
              f"{int(P['use_macd']):>5}{int(P['use_vol']):>4}{r['stop']:>5.1f}{r['trail']:>6.1f}"
              f"{r['tp']:>5.1f}{r['tb']:>5}{r['net']:>9.0f}{o['net']:>9.0f}{o['n']:>7}{o['pf']:>7.2f}{o['dd']:>7.1f} {flag}")
    print(f"\n样本外为正: {oos_ok}/10")


if __name__ == "__main__":
    main()
