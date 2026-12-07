#!/usr/bin/env python3
"""随机入场安慰剂（修正版）。

零假设 1（day-shuffle）：保留入场 bar_no 与方向分布，把交易日换成随机交易日。
  → 检验「突破选出的日子」是否比随机日子更有信息。
零假设 2（direction-flip）：同样的日子与时刻，但方向反过来。
  → 检验多空不对称 / 是否只是 beta。

注意：**不做 time-shuffle**——在"已发生突破"的日子上随机提前入场等于用了未来信息
（会系统性优于真实信号），见本次研究的踩坑记录。

用法：
  python run_placebo.py <family> <side> '<json filt>' '<json bt_params>' [n_iter] [mode]
"""
from __future__ import annotations

import json
import sys

import numpy as np
import pandas as pd

import tl_engine as ENG
import tl_metrics as M
import tl_run as R

IS = ("2020-04-26", "2023-12-31")


def lookup(f):
    x = f[f["is_rth"] & f["is_valid_day"]].copy()
    return {(d, int(b)): i for i, (d, b) in
            zip(x.index, zip(x["rth_day"].dt.date, x["bar_no"].astype(int)))}


def random_day_sig(f, entries, rng, idx):
    days = sorted(set(d for d, _, _ in entries))
    bars = np.array([b for _, b, _ in entries])
    sides = np.array([s for _, _, s in entries])
    valid = sorted(set(f.loc[f["is_rth"] & f["is_valid_day"], "rth_day"].dt.date))
    chosen = rng.choice(valid, size=min(len(days), len(valid)), replace=False)
    sig = pd.Series(0.0, index=f.index)
    for d in chosen:
        b = int(rng.choice(bars))
        s = int(rng.choice(sides))
        i = idx.get((d, b))
        if i is None:
            cand = [j for (dd, bb), j in idx.items() if dd == d]
            if not cand:
                continue
            i = cand[len(cand) // 2]
        sig.iat[i] = s
    return sig


def flip_sig(f, sig):
    return (-sig).astype(float)


def run(f, df, bt):
    r = ENG.run_backtest(df, start=IS[0], end=IS[1], **bt)
    st = M.stats(M.equity_daily(r["equity"]))
    ts = M.trade_stats(r["trades"])
    return dict(net=r["final"] - 100000, sharpe=st["sharpe"], dd=st["max_dd"], n=ts["n"])


def main(family, side, filt, bt, n_iter=60, modes=("day", "flip")):
    f = R.load_features()
    sig = R.build_signal(f, family, filt, side)
    g = f[sig.ne(0)]
    entries = list(zip(g["rth_day"].dt.date, g["bar_no"].astype(int),
                       np.sign(sig.loc[g.index]).astype(int)))
    idx = lookup(f)
    df = R.merge_sig(f, sig, R.build_stop_px(f, family, sig))
    actual = run(f, df, bt)
    print("ACTUAL", {k: round(v, 2) for k, v in actual.items()})

    if "flip" in modes:
        fs = flip_sig(f, sig)
        fd = R.merge_sig(f, fs, R.build_stop_px(f, family, fs))
        r = run(f, fd, bt)
        print("FLIP  ", {k: round(v, 2) for k, v in r.items()})

    if "day" in modes:
        rng = np.random.default_rng(42)
        rows = []
        for i in range(n_iter):
            rs = random_day_sig(f, entries, rng, idx)
            d2 = R.merge_sig(f, rs, R.build_stop_px(f, family, rs))
            rows.append(run(f, d2, bt))
            if (i + 1) % 20 == 0:
                print(f"  day-shuffle {i+1}/{n_iter}", flush=True)
        dfr = pd.DataFrame(rows)
        print(f"\n[day-shuffle n={n_iter}]")
        print(dfr.describe(percentiles=[.05, .5, .95]).round(0).to_string())
        print(f"actual net percentile: {(dfr.net < actual['net']).mean()*100:.0f}%  "
              f"sharpe percentile: {(dfr.sharpe < actual['sharpe']).mean()*100:.0f}%")
        dfr.to_csv("results/placebo_day_shuffle.csv", index=False)


if __name__ == "__main__":
    fam, side = sys.argv[1], sys.argv[2]
    filt = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
    bt = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
    n = int(sys.argv[5]) if len(sys.argv) > 5 else 60
    main(fam, side, filt, bt, n)
