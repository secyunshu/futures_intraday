#!/usr/bin/env python3
"""ORB 稳健性：参数网格 + 逐年表现（Backtrader 原生）。"""
import itertools
import os

import backtrader as bt
import pandas as pd

import families as FAM

CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m_full.csv")


def run(df, params, start=None, end=None):
    sub = df.loc[start:end] if start else df
    cerebro = bt.Cerebro(stdstats=False)
    cerebro.adddata(bt.feeds.PandasData(dataname=sub))
    cerebro.addstrategy(FAM.ORB, **params)
    cerebro.broker.setcash(100000.0)
    cerebro.broker.setcommission(commission=FAM.COMM, mult=FAM.MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    cerebro.broker.set_slippage_fixed(FAM.TICK)
    cerebro.addsizer(bt.sizers.FixedSize, stake=1)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    st = cerebro.run()[0]
    ta = st.analyzers.ta.get_analysis()
    dd = st.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    won = ta.get("won", {}).get("total", 0)
    return dict(n=n, pnl=pnl, win=won / n * 100 if n else 0,
                dd=dd.get("max", {}).get("drawdown", 0.0))


def main():
    df = pd.read_csv(CSV, parse_dates=["dt"]).set_index("dt").sort_index()
    rows = []
    for stop, tpmode, endh in itertools.product((0.75, 1.0, 1.5), ("tp2", "trail"), (13, 15, 16)):
        P = dict(stop_atr=stop, end_hour=endh)
        if tpmode == "tp2":
            P.update(tp_r=2.0)
        else:
            P.update(trail_atr=2.0)
        isr = run(df, P, "2020-04-01", "2024-12-31")
        oos = run(df, P, "2025-01-01", "2026-12-03")
        rows.append(dict(stop=stop, mode=tpmode, end_hour=endh,
                         is_pnl=round(isr["pnl"]), is_n=isr["n"], is_win=round(isr["win"], 1), is_dd=round(isr["dd"], 1),
                         oos_pnl=round(oos["pnl"]), oos_n=oos["n"], oos_win=round(oos["win"], 1), oos_dd=round(oos["dd"], 1)))
        print(f"stop {stop} {tpmode:5s} end {endh:2d} | IS {isr['pnl']:>8.0f} ({isr['n']:>4}) | "
              f"OOS {oos['pnl']:>8.0f} ({oos['n']:>4})", flush=True)
    pd.DataFrame(rows).to_csv("research/orb_grid.csv", index=False)
    print("\n写入 research/orb_grid.csv")


if __name__ == "__main__":
    main()
