#!/usr/bin/env python3
"""ORB 细化（预登记 ≤30 组）+ 5 万美元资金可行性。

IS = 2020-04~2024-12；OOS = 2025-01~2026-12。全部 Backtrader 原生账户。
"""
import itertools
import os

import backtrader as bt
import pandas as pd

import families as FAM

CSV = os.path.join(os.path.dirname(__file__), "..", "data", "mnq_15m_full.csv")
CASH = 50000.0
MARGIN = 4270.0          # 富途期货模拟盘 long 保证金/手（实测）


def run(df, params, start, end, cash=CASH):
    sub = df.loc[start:end]
    cerebro = bt.Cerebro(stdstats=False)
    cerebro.adddata(bt.feeds.PandasData(dataname=sub))
    cerebro.addstrategy(FAM.ORB, **params)
    cerebro.broker.setcash(cash)
    cerebro.broker.setcommission(commission=FAM.COMM, mult=FAM.MULT, commtype=bt.CommInfoBase.COMM_FIXED)
    cerebro.broker.set_slippage_fixed(FAM.TICK)
    cerebro.addsizer(bt.sizers.FixedSize, stake=1)
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="ta")
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="dd")
    st = cerebro.run()[0]
    ta = st.analyzers.ta.get_analysis(); dd = st.analyzers.dd.get_analysis()
    n = ta.get("total", {}).get("closed", 0)
    pnl = ta.get("pnl", {}).get("net", {}).get("total", 0.0)
    won = ta.get("won", {}).get("total", 0)
    avg_win = ta.get("won", {}).get("pnl", {}).get("average", 0.0) or 0.0
    avg_loss = ta.get("lost", {}).get("pnl", {}).get("average", 0.0) or 0.0
    return dict(n=n, pnl=pnl, win=won / n * 100 if n else 0,
                dd_pct=dd.get("max", {}).get("drawdown", 0.0),
                dd_usd=dd.get("max", {}).get("moneydown", 0.0),
                avg_win=avg_win, avg_loss=avg_loss)


def main():
    df = pd.read_csv(CSV, parse_dates=["dt"]).set_index("dt").sort_index()
    grid = []
    for rng, endh, side, stop in itertools.product((2, 4), (13, 15, 16), ("both", "long", "short"), (1.0, 1.5)):
        grid.append(dict(range_bars=rng, end_hour=endh,
                         long_only=(side == "long"), short_only=(side == "short"),
                         stop_atr=stop, trail_atr=2.0))
    print(f"共 {len(grid)} 组，资金 ${CASH:,.0f}，保证金/手 ${MARGIN:,.0f}（最多 {int(CASH//MARGIN)} 手）\n")
    rows = []
    for P in grid:
        i = run(df, P, "2020-04-01", "2024-12-31")
        o = run(df, P, "2025-01-01", "2026-12-03")
        rows.append(dict(**P, is_pnl=round(i["pnl"]), is_n=i["n"], is_win=round(i["win"], 1),
                         is_dd=round(i["dd_pct"], 1), is_dd_usd=round(i["dd_usd"]),
                         oos_pnl=round(o["pnl"]), oos_n=o["n"], oos_win=round(o["win"], 1),
                         oos_dd=round(o["dd_pct"], 1), oos_dd_usd=round(o["dd_usd"]),
                         avg_win=round(o["avg_win"]), avg_loss=round(o["avg_loss"])))
        tag = "OK " if (i["pnl"] > 0 and o["pnl"] > 0) else "XX "
        print(f"{tag}rng{P['range_bars']} end{P['end_hour']:2d} {('L' if P['long_only'] else ('S' if P['short_only'] else 'LS'))} "
              f"stop{P['stop_atr']} | IS {i['pnl']:>7.0f} ({i['n']:>4}) | OOS {o['pnl']:>7.0f} ({o['n']:>4}) "
              f"DD ${o['dd_usd']:>5.0f}", flush=True)
    pd.DataFrame(rows).to_csv("research/orb_refine.csv", index=False)
    print("\n写入 research/orb_refine.csv")


if __name__ == "__main__":
    main()
