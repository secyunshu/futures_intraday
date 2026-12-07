#!/usr/bin/env python3
"""Step 3：情况 B（B = 唐奇安 + ≥2 次独立阻力测试）的 Backtrader 原生回测。

对比 A（纯唐奇安）与 B，固定其他条件：
  - 多头，信号 bar 收盘成立，次 bar 开盘入场
  - 止损：1.5×ATR 或 结构止损（最近两次测试之间的低点 L_last）
  - 16:00 EOD 平仓；每日最多 1 笔
  - IS 2020-04~2023-12 / OOS 2024-01~2026-12 / 全期逐年
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_engine as ENG
import tl_metrics as M
import tl_run as R
import tl_structure_b as SB

IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")
FULL = ("2020-04-26", "2026-12-02")
OUT = "results/b_backtest.csv"


def run_one(fb, pref, variant, stop_kind, entries=1):
    sig = SB.signals_b(fb, pref, variant)
    if stop_kind == "ref":
        spx = SB.stop_ref_b(fb, pref, sig)
    else:
        spx = pd.Series(np.nan, index=fb.index)
    df = R.merge_sig(fb, sig, spx)
    bt = dict(size_mode="fixed", fixed_size=1, max_entries_per_day=entries,
              exit_mode="stop", eod_flat=True)
    if stop_kind == "atr":
        bt["stop_atr"] = 1.5
    else:
        bt["stop_mode"] = "ref"
    out = {}
    for tag, (a, b) in (("IS", IS), ("OOS", OOS), ("FULL", FULL)):
        r = ENG.run_backtest(df, start=a, end=b, **bt)
        ed = M.equity_daily(r["equity"])
        out[tag] = dict(st=M.stats(ed), ts=M.trade_stats(r["trades"]),
                        net=r["final"] - 100000, trades=r["trades"], equity=ed)
    return out


def yearly(eq: pd.Series) -> dict:
    y = eq.groupby(eq.index.year).apply(lambda x: x.iloc[-1] / x.iloc[0] - 1)
    return {int(k): round(float(v) * 100, 1) for k, v in y.items()}


def main():
    f = R.load_features()
    rows = []
    for N, tol in ((78, 0.4), (78, 0.3), (104, 0.4)):
        print(f"\nbuilding N={N} tol={tol} ...", flush=True)
        fb = SB.build_b(f, N, tol_atr=tol)
        pref = f"stb{N}_{int(tol*100)}"
        for variant in ("A", "B"):
            for stop_kind in ("atr", "ref") if variant == "B" else ("atr",):
                for entries in (1, 3):
                    try:
                        o = run_one(fb, pref, variant, stop_kind, entries)
                    except Exception as e:
                        print("ERR", N, tol, variant, stop_kind, entries, e); continue
                    fu, is_, oo = o["FULL"], o["IS"], o["OOS"]
                    rec = dict(N=N, tol=tol, variant=variant, stop=stop_kind, entries=entries,
                               full_net=round(fu["net"]), full_sh=round(fu["st"]["sharpe"], 2),
                               full_dd=round(fu["st"]["max_dd"] * 100, 1),
                               full_pf=round(fu["ts"]["pf"], 2), full_win=round(fu["ts"]["win"] * 100, 1),
                               is_net=round(is_["net"]), is_sh=round(is_["st"]["sharpe"], 2),
                               oos_net=round(oo["net"]), oos_sh=round(oo["st"]["sharpe"], 2),
                               n=fu["ts"]["n"], **{f"y{k}": v for k, v in yearly(fu["equity"]).items()})
                    rows.append(rec)
                    print(f"N={N} tol={tol} {variant} {stop_kind} {entries}/day: "
                          f"FULL {rec['full_net']:>7.0f}/{rec['full_sh']:>4.2f} "
                          f"DD {rec['full_dd']:>5.1f}% | IS {rec['is_net']:>7.0f}/{rec['is_sh']:>4.2f} "
                          f"| OOS {rec['oos_net']:>7.0f}/{rec['oos_sh']:>4.2f} | n={rec['n']}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    print("\nwrote", OUT)
    print("\n=== 逐年对比（FULL, 1/day）===")
    sub = df[df.entries == 1]
    ycols = [c for c in df.columns if c.startswith("y")]
    print(sub[["N", "tol", "variant", "stop", "full_net", "full_sh", "oos_sh"] + ycols].to_string(index=False))


if __name__ == "__main__":
    main()
