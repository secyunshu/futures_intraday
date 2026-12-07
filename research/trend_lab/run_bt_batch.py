#!/usr/bin/env python3
"""批量回测：候选配置 × IS/OOS × Backtrader 原生账户，输出 CSV。

选择规则：只看 IS 结果挑参数；OOS 只报告、不参与选择。
"""
from __future__ import annotations

import json
import os
import sys
import time

import numpy as np
import pandas as pd

import tl_metrics as M
import tl_run as R

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results", "bt_batch.csv")

IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")

# 每个配置: name, family, side, filt, fam_params, bt_params
CONFIGS: list[dict] = []


def add(name, family, side, filt=None, fam_params=None, **bt_params):
    CONFIGS.append(dict(name=name, family=family, side=side, filt=filt or {},
                        fam_params=fam_params or {}, bt_params=bt_params))


# ---------- A. 多头：ORB60 + 趋势过滤 ----------
for stop, trail in ((1.0, 2.0), (1.5, 2.5), (2.0, 2.5), (2.0, 4.0)):
    add(f"ORB60L_trend_S{stop}_T{trail}", "ORB60", "long", dict(trend_align=True), {},
        stop_atr=stop, exit_mode="stop_trail", trail_atr=trail, size_mode="fixed",
        fixed_size=1, max_entries_per_day=1)
for stop in (1.0, 1.5, 2.0, 2.5):
    add(f"ORB60L_trend_S{stop}_EOD", "ORB60", "long", dict(trend_align=True), {},
        stop_atr=stop, exit_mode="stop", size_mode="fixed", fixed_size=1,
        max_entries_per_day=1)
add("ORB60L_trend_S1.5_Time8", "ORB60", "long", dict(trend_align=True), {},
    stop_atr=1.5, exit_mode="stop", time_bars=8, size_mode="fixed", fixed_size=1,
    max_entries_per_day=1)
add("ORB60L_trend_S1.5_TP2", "ORB60", "long", dict(trend_align=True), {},
    stop_atr=1.5, exit_mode="stop", tp_r=2.0, size_mode="fixed", fixed_size=1,
    max_entries_per_day=1)
add("ORB60L_all_S1.5_T2.5", "ORB60", "long", {}, {},
    stop_atr=1.5, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
    fixed_size=1, max_entries_per_day=1)
add("ORB60L_all_S1.5_EOD", "ORB60", "long", {}, {},
    stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1, max_entries_per_day=1)
for mb in (30, 60):
    add(f"ORB{mb}L_trend_S1.5_T2.5", f"ORB{mb}", "long", dict(trend_align=True), {},
        stop_atr=1.5, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
        fixed_size=1, max_entries_per_day=1)
    add(f"ORB{mb}L_trend_S1.5_EOD", f"ORB{mb}", "long", dict(trend_align=True), {},
        stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1, max_entries_per_day=1)

# ---------- B. 多头：Donchian 长窗口 EOD ----------
for fam in ("D40", "D52", "D78"):
    for stop in (1.5, 2.0, 2.5):
        add(f"{fam}L_EOD_S{stop}", fam, "long", {}, {},
            stop_atr=stop, exit_mode="stop", size_mode="fixed", fixed_size=1,
            max_entries_per_day=3)
    add(f"{fam}L_T2.5_S1.5", fam, "long", {}, {},
        stop_atr=1.5, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
        fixed_size=1, max_entries_per_day=3)

# ---------- C. 多头：Donchian 短窗口 + gap/trend ----------
for fam in ("D8", "D13", "D20"):
    add(f"{fam}L_gap_S1.5_Time4", fam, "long", dict(gap_align=True), {},
        stop_atr=1.5, exit_mode="stop", time_bars=4, size_mode="fixed", fixed_size=1,
        max_entries_per_day=1)
    add(f"{fam}L_trend_S1.5_T2.5", fam, "long", dict(trend_align=True), {},
        stop_atr=1.5, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
        fixed_size=1, max_entries_per_day=1)

# ---------- D. 多头：PDH ----------
add("PDHL_EOD_S1.5", "PDH", "long", {}, {},
    stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1, max_entries_per_day=3)
add("PDHL_T2.5_S1.5", "PDH", "long", {}, {},
    stop_atr=1.5, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
    fixed_size=1, max_entries_per_day=3)

# ---------- E. 空头镜像：ORB15 / HOD 早盘破位 ----------
for fam in ("ORB15", "HOD"):
    for stop in (1.0, 1.5, 2.0):
        add(f"{fam}S_early_S{stop}_T2.5", fam, "short", {}, {},
            stop_atr=stop, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
            fixed_size=1, max_entries_per_day=1, entry_bar_min=1, entry_bar_max=4)
    add(f"{fam}S_early_S1.5_EOD", fam, "short", {}, {},
        stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1,
        max_entries_per_day=1, entry_bar_min=1, entry_bar_max=4)
    add(f"{fam}S_early_S1.5_Time4", fam, "short", {}, {},
        stop_atr=1.5, exit_mode="stop", time_bars=4, size_mode="fixed",
        fixed_size=1, max_entries_per_day=1, entry_bar_min=1, entry_bar_max=4)
    add(f"{fam}S_early_S2.0_EOD", fam, "short", {}, {},
        stop_atr=2.0, exit_mode="stop", size_mode="fixed", fixed_size=1,
        max_entries_per_day=1, entry_bar_min=1, entry_bar_max=4)

# ---------- F. 标准 Donchian 双向（含做空镜像） ----------
for fam in ("D20", "D26", "D40", "D52"):
    add(f"{fam}_both_S1.5_T2.5", fam, "both", {}, {},
        stop_atr=1.5, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
        fixed_size=1, max_entries_per_day=3)
    add(f"{fam}_both_S1.5_EOD", fam, "both", {}, {},
        stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1,
        max_entries_per_day=3)


def run_one(f, cfg, start, end):
    t0 = time.time()
    out = R.run(f, cfg["family"], cfg["filt"], cfg["side"], start=start, end=end,
                bt_params=cfg["bt_params"], **cfg["fam_params"])
    st = out["stats"]
    ts = out["trade_stats"]
    dt = time.time() - t0
    return dict(name=cfg["name"], family=cfg["family"], side=cfg["side"],
                start=start, end=end,
                n=ts.get("n", 0), win=round(ts.get("win", np.nan) * 100, 1),
                pf=round(ts.get("pf", np.nan), 2),
                avg_pnl=round(ts.get("avg_pnl", 0.0), 2),
                net_pnl=round(out["final"] - 100000.0, 0),
                total=round(st.get("total_return", np.nan) * 100, 2),
                cagr=round(st.get("cagr", np.nan) * 100, 2),
                maxdd=round(st.get("max_dd", np.nan) * 100, 2),
                sharpe=round(st.get("sharpe", np.nan), 2),
                calmar=round(st.get("calmar", np.nan), 2),
                dur=round(dt, 1))


def main(only=None):
    f = R.load_features()
    rows = []
    total = len(CONFIGS)
    for i, cfg in enumerate(CONFIGS):
        if only and cfg["name"] not in only:
            continue
        try:
            r_is = run_one(f, cfg, *IS)
            r_oos = run_one(f, cfg, *OOS)
            rows.append(dict(**{f"is_{k}": v for k, v in r_is.items() if k not in ("name", "family", "side")},
                             **{f"oos_{k}": v for k, v in r_oos.items() if k not in ("name", "family", "side")},
                             name=cfg["name"], family=cfg["family"], side=cfg["side"]))
            print(f"[{i+1}/{total}] {cfg['name']:<28} IS net {r_is['net_pnl']:>8.0f} sh {r_is['sharpe']:>5.2f} | "
                  f"OOS net {r_oos['net_pnl']:>8.0f} sh {r_oos['sharpe']:>5.2f}", flush=True)
        except Exception as e:
            print(f"[{i+1}/{total}] {cfg['name']:<28} ERROR {type(e).__name__}: {e}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    print(f"\nwrote {OUT} ({len(df)} rows)")
    return df


if __name__ == "__main__":
    main()
