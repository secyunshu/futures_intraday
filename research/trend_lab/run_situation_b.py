#!/usr/bin/env python3
"""情况 B（多次测试阻力 + 低点抬高）完整回测：IS/OOS、参数敏感性、逐年、尾部。

时间无关：滚动回看 L 根，任意一根 RTH bar 收盘突破前高即可触发。
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

import tl_engine as ENG
import tl_metrics as M
import tl_run as R
import tl_structure as ST

IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")
FULL = ("2020-04-26", "2026-12-02")
OUT = "results/situation_b.csv"

FEAT = "results/features_structure.pkl"


def load_struct(force=False):
    if not force and os.path.exists(FEAT):
        return pd.read_pickle(FEAT)
    f = R.load_features()
    fs = ST.build_all_structures(f, windows=(13, 20, 26, 40, 52), tol_atr=0.15)
    fs.to_pickle(FEAT)
    return fs


def bt_signal(fs, sig, bt, start, end):
    spx = ST.stop_ref(fs, bt.pop("_L"), sig)
    df = R.merge_sig(fs, sig, spx)
    r = ENG.run_backtest(df, start=start, end=end, **bt)
    ed = M.equity_daily(r["equity"])
    return dict(st=M.stats(ed), ts=M.trade_stats(r["trades"]),
                net=r["final"] - 100000, trades=r["trades"], equity=ed)


def run_variant(fs, L, min_tests, require_hl, trend, stop_kind, entries,
                min_rise=0.05, m_swing=2, tol_buf=0.0):
    sig = ST.structure_signal(fs, L, min_tests=min_tests, require_hl=require_hl,
                              trend_align=trend, side="long", buf_atr=tol_buf)
    base_bt = dict(size_mode="fixed", fixed_size=1, max_entries_per_day=entries,
                   exit_mode="stop", _L=L)
    if stop_kind == "atr":
        base_bt["stop_atr"] = 1.5
    else:
        base_bt["stop_mode"] = "ref"
    res = {}
    for tag, (a, b) in (("IS", IS), ("OOS", OOS), ("FULL", FULL)):
        res[tag] = bt_signal(fs, sig, dict(base_bt), a, b)
    return res


def main():
    fs = load_struct()
    print("structures ready", fs.shape, flush=True)
    rows = []
    # 主网格：L × 结构 × 趋势 × 止损 × 每日笔数
    for L in (13, 20, 26, 40):
        for trend in (False, True):
            for stop_kind in ("atr", "swing"):
                for entries in (1, 3):
                    name = f"L{L}_B{'T' if trend else ''}_{stop_kind}_{entries}x"
                    try:
                        res = run_variant(fs, L, 2, True, trend, stop_kind, entries)
                    except Exception as e:
                        print(name, "ERR", e); continue
                    a, b, fu = res["IS"], res["OOS"], res["FULL"]
                    rows.append(dict(name=name, L=L, trend=trend, stop=stop_kind, entries=entries,
                                     is_n=a["ts"]["n"], is_net=a["net"], is_sh=a["st"]["sharpe"],
                                     oos_n=b["ts"]["n"], oos_net=b["net"], oos_sh=b["st"]["sharpe"],
                                     full_net=fu["net"], full_sh=fu["st"]["sharpe"],
                                     full_dd=fu["st"]["max_dd"], full_pf=fu["ts"]["pf"],
                                     full_win=fu["ts"]["win"]))
                    print(f"{name:<22} IS {a['net']:>7.0f}/{a['st']['sharpe']:>4.2f} "
                          f"OOS {b['net']:>7.0f}/{b['st']['sharpe']:>4.2f} "
                          f"FULL {fu['net']:>7.0f}/{fu['st']['sharpe']:>4.2f} DD {fu['st']['max_dd']*100:>5.1f}%", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    print("\nwrote", OUT)

    # 基准对照：普通 Donchian（无结构过滤）
    print("\n=== 基准对照（普通前高突破，无结构过滤）===")
    for L in (13, 20, 26, 40):
        res = run_variant(fs, L, 0, False, False, "atr", 1)
        print(f"baseline L{L:<3} IS {res['IS']['net']:>7.0f}/{res['IS']['st']['sharpe']:>4.2f} "
              f"OOS {res['OOS']['net']:>7.0f}/{res['OOS']['st']['sharpe']:>4.2f} "
              f"FULL {res['FULL']['net']:>7.0f}/{res['FULL']['st']['sharpe']:>4.2f}")


if __name__ == "__main__":
    main()
