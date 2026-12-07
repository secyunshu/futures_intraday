#!/usr/bin/env python3
"""机制全覆盖测试 runner：9 个家族 × 少量参数，IS/OOS 分别用 Backtrader 原生账户跑。

选择规则：只按 IS 结果挑每个家族的最佳参数，OOS 结果仅报告、不参与选择。
"""
import csv
import os

import backtrader as bt
import pandas as pd

import families as FAM

CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m_full.csv")
IS = ("2020-04-01", "2024-12-31")
OOS = ("2025-01-01", "2026-12-03")

GRID = {
    "Donchian": [dict(look=20, stop_atr=1.0, trail_atr=2.5), dict(look=40, stop_atr=1.0, trail_atr=2.5),
                 dict(look=20, stop_atr=1.5, trail_atr=0.0, tp_r=2.0)],
    "BollMR": [dict(dev=2.0, stop_atr=1.5), dict(dev=2.5, stop_atr=1.5), dict(dev=2.0, stop_atr=1.0, time_bars=8)],
    "RsiMR": [dict(lo=30, hi=70, stop_atr=1.5), dict(lo=25, hi=75, stop_atr=1.5), dict(lo=30, hi=70, stop_atr=1.0, time_bars=8)],
    "ORB": [dict(stop_atr=1.0, trail_atr=2.0), dict(stop_atr=1.5, tp_r=2.0), dict(stop_atr=1.0, time_bars=16)],
    "Squeeze": [dict(pct=0.3, brk=10, stop_atr=1.0, trail_atr=2.0), dict(pct=0.5, brk=10, stop_atr=1.0, trail_atr=2.0),
                dict(pct=0.3, brk=20, stop_atr=1.0, tp_r=2.0)],
    "MaCross": [dict(fast=9, slow=30, stop_atr=1.5, trail_atr=2.5), dict(fast=5, slow=20, stop_atr=1.5, trail_atr=2.5),
                dict(fast=9, slow=30, stop_atr=1.0, tp_r=2.0)],
    "VwapMR": [dict(dev_atr=1.0, stop_atr=1.5), dict(dev_atr=1.5, stop_atr=1.5), dict(dev_atr=1.0, stop_atr=1.0, time_bars=8)],
    "TimeMom": [dict(look=4, stop_atr=1.0, trail_atr=2.0), dict(look=8, stop_atr=1.0, trail_atr=2.0),
                dict(look=4, stop_atr=1.5, tp_r=2.0)],
    "GapFade": [dict(stop_atr=1.5), dict(stop_atr=1.0, tp_r=2.0), dict(stop_atr=1.5, time_bars=8)],
}


def run_one(df, cls, params, start, end):
    sub = df.loc[start:end]
    if len(sub) < 500:
        return None
    cerebro = bt.Cerebro(stdstats=False)
    cerebro.adddata(bt.feeds.PandasData(dataname=sub))
    cerebro.addstrategy(cls, **params)
    cerebro.broker.setcash(100000.0)
    cerebro.broker.setcommission(commission=FAM.COMM, mult=FAM.MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    cerebro.broker.set_slippage_fixed(FAM.TICK)
    cerebro.addsizer(bt.sizers.FixedSize, stake=1)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    strat = cerebro.run()[0]
    ta = strat.analyzers.ta.get_analysis()
    dd = strat.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    won = ta.get("won", {}).get("total", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    return dict(n=n, pnl=pnl, win=(won / n * 100 if n else 0),
                dd=dd.get("max", {}).get("drawdown", 0.0))


def main():
    df = pd.read_csv(CSV, parse_dates=["dt"]).set_index("dt").sort_index()
    classmap = {c: getattr(FAM, c) for c in GRID}
    rows = []
    for fam, grid in GRID.items():
        cls = classmap[fam]
        for params in grid:
            try:
                isr = run_one(df, cls, params, *IS)
                oosr = run_one(df, cls, params, *OOS)
            except Exception as e:
                print(f"{fam:<10}{str(params)[:60]:<62} ERROR {type(e).__name__}: {e}", flush=True)
                continue
            if isr is None or oosr is None:
                continue
            rows.append(dict(family=fam, params=str(params),
                             is_n=isr["n"], is_pnl=round(isr["pnl"]), is_win=round(isr["win"], 1),
                             is_dd=round(isr["dd"], 1),
                             oos_n=oosr["n"], oos_pnl=round(oosr["pnl"]), oos_win=round(oosr["win"], 1),
                             oos_dd=round(oosr["dd"], 1)))
            print(f"{fam:<10}{str(params)[:60]:<62} IS {isr['pnl']:>8.0f} ({isr['n']:>4}) | "
                  f"OOS {oosr['pnl']:>8.0f} ({oosr['n']:>4})", flush=True)
    with open("research/families_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    print("\n写入 research/families_results.csv")


if __name__ == "__main__":
    main()
