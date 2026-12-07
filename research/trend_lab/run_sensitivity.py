#!/usr/bin/env python3
"""参数敏感性：入场时间窗、趋势过滤、ORB 区间长度、止损方式（IS/OOS）。"""
from __future__ import annotations

import pandas as pd

import tl_engine as ENG
import tl_metrics as M
import tl_run as R

IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")


def one(f, family, filt, bt, side="long"):
    sig = R.build_signal(f, family, filt, side)
    df = R.merge_sig(f, sig, R.build_stop_px(f, family, sig))
    out = {}
    for tag, (s, e) in (("IS", IS), ("OOS", OOS)):
        r = ENG.run_backtest(df, start=s, end=e, **bt)
        st = M.stats(M.equity_daily(r["equity"]))
        ts = M.trade_stats(r["trades"])
        out[tag] = dict(n=ts["n"], net=r["final"] - 100000, sharpe=st["sharpe"],
                        cagr=st["cagr"], dd=st["max_dd"])
    return out


def main():
    f = R.load_features()
    rows = []
    base_bt = dict(stop_mode="ref", exit_mode="stop", size_mode="fixed", fixed_size=1,
                   max_entries_per_day=1)

    # A. 入场时间窗
    for bmax in (5, 6, 7, 8, 10, 12, 16, 20, 25):
        o = one(f, "ORB60", dict(trend_align=True), dict(base_bt, entry_bar_max=bmax))
        rows.append(dict(dim="entry_bar_max", value=bmax,
                         is_sharpe=o["IS"]["sharpe"], oos_sharpe=o["OOS"]["sharpe"],
                         is_net=o["IS"]["net"], oos_net=o["OOS"]["net"],
                         is_n=o["IS"]["n"], oos_n=o["OOS"]["n"]))
    # B. 趋势过滤
    for name, filt in (("none", {}), ("ema50", dict(trend_align=True)),
                       ("ema200", dict(ema200_align=True)),
                       ("dma200", dict(dma200_align=True)),
                       ("dma50", dict(dma50_align=True))):
        o = one(f, "ORB60", filt, base_bt)
        rows.append(dict(dim="trend_filter", value=name,
                         is_sharpe=o["IS"]["sharpe"], oos_sharpe=o["OOS"]["sharpe"],
                         is_net=o["IS"]["net"], oos_net=o["OOS"]["net"],
                         is_n=o["IS"]["n"], oos_n=o["OOS"]["n"]))
    # C. ORB 区间长度
    for fam in ("ORB15", "ORB30", "ORB60"):
        o = one(f, fam, dict(trend_align=True), base_bt)
        rows.append(dict(dim="orb_window", value=fam,
                         is_sharpe=o["IS"]["sharpe"], oos_sharpe=o["OOS"]["sharpe"],
                         is_net=o["IS"]["net"], oos_net=o["OOS"]["net"],
                         is_n=o["IS"]["n"], oos_n=o["OOS"]["n"]))
    # D. 止损方式
    for name, bt in (("atr1.0", dict(stop_atr=1.0, exit_mode="stop")),
                     ("atr1.5", dict(stop_atr=1.5, exit_mode="stop")),
                     ("atr2.0", dict(stop_atr=2.0, exit_mode="stop")),
                     ("stoptrail2.0/2.5", dict(stop_atr=2.0, exit_mode="stop_trail", trail_atr=2.5)),
                     ("ref(range)", dict(stop_mode="ref", exit_mode="stop"))):
        b = dict(size_mode="fixed", fixed_size=1, max_entries_per_day=1, **bt)
        o = one(f, "ORB60", dict(trend_align=True), b)
        rows.append(dict(dim="stop", value=name,
                         is_sharpe=o["IS"]["sharpe"], oos_sharpe=o["OOS"]["sharpe"],
                         is_net=o["IS"]["net"], oos_net=o["OOS"]["net"],
                         is_n=o["IS"]["n"], oos_n=o["OOS"]["n"]))
    df = pd.DataFrame(rows)
    df.to_csv("results/sensitivity.csv", index=False)
    pd.set_option("display.width", 220)
    print(df.round(2).to_string(index=False))
    return df


if __name__ == "__main__":
    main()
