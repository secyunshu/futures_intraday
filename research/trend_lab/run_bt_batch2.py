#!/usr/bin/env python3
"""第二批回测：区间另一侧宽止损、波动率 regime 过滤、ORB30/60、空头独立记账。"""
from __future__ import annotations

import os
import time

import numpy as np
import pandas as pd

import tl_run as R

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results", "bt_batch2.csv")
IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")

CONFIGS = []


def add(name, family, side, filt=None, fam_params=None, **bt_params):
    CONFIGS.append(dict(name=name, family=family, side=side, filt=filt or {},
                        fam_params=fam_params or {}, bt_params=bt_params))


base = dict(size_mode="fixed", fixed_size=1, max_entries_per_day=1)

# ---------- A. ORB60/ORB30 多头 + 区间另一侧宽止损 ----------
for fam in ("ORB15", "ORB30", "ORB60"):
    for trend in (False, True):
        tag = "trend" if trend else "all"
        add(f"{fam}L_{tag}_RefStop_EOD", fam, "long", dict(trend_align=trend), {},
            stop_mode="ref", exit_mode="stop", **base)
        add(f"{fam}L_{tag}_RefStop_TP2", fam, "long", dict(trend_align=trend), {},
            stop_mode="ref", exit_mode="stop", tp_r=2.0, **base)
        add(f"{fam}L_{tag}_RefStop_Time8", fam, "long", dict(trend_align=trend), {},
            stop_mode="ref", exit_mode="stop", time_bars=8, **base)

# ---------- B. ORB60 多头 + 区间宽度 / 波动率 / 跳空过滤 ----------
for wmin, wmax in ((0.0, 2.5), (2.5, 4.0), (4.0, 99.0), (2.0, 4.5)):
    add(f"ORB60L_trend_Ref_W{wmin}-{wmax}", "ORB60", "long",
        dict(trend_align=True, orb_width_min=wmin, orb_width_max=wmax), {},
        stop_mode="ref", exit_mode="stop", **base)
for pmin, pmax in ((0.5, 1.0), (0.0, 0.4), (0.4, 0.8)):
    add(f"ORB60L_trend_Ref_ATRpct{pmin}-{pmax}", "ORB60", "long",
        dict(trend_align=True, prev_atr_pct_min=pmin, prev_atr_pct_max=pmax), {},
        stop_mode="ref", exit_mode="stop", **base)
for g in (0.5, 1.0, 2.0):
    add(f"ORB60L_trend_Ref_gap{g}", "ORB60", "long",
        dict(trend_align=True, gap_abs_min=g), {},
        stop_mode="ref", exit_mode="stop", **base)

# ---------- C. ORB60 多头 + 成交量 / 区间宽度组合 ----------
add("ORB60L_trend_Ref_W2.5-4_vol1.2", "ORB60", "long",
    dict(trend_align=True, orb_width_min=2.5, orb_width_max=4.0, rvol_min=1.2), {},
    stop_mode="ref", exit_mode="stop", **base)
add("ORB60L_trend_Ref_ATRpct0.5-1_vol1.2", "ORB60", "long",
    dict(trend_align=True, prev_atr_pct_min=0.5, rvol_min=1.2), {},
    stop_mode="ref", exit_mode="stop", **base)

# ---------- D. 空头独立：ORB15/HOD/ORB60 + 区间另一侧宽止损 ----------
for fam in ("ORB15", "HOD", "ORB60"):
    for early in (True, False):
        kw = dict(entry_bar_min=1, entry_bar_max=4) if early else {}
        tag = "early" if early else "all"
        add(f"{fam}S_{tag}_RefStop_EOD", fam, "short", {}, {},
            stop_mode="ref", exit_mode="stop", **base, **kw)
        add(f"{fam}S_{tag}_RefStop_Time8", fam, "short", {}, {},
            stop_mode="ref", exit_mode="stop", time_bars=8, **base, **kw)

# ---------- E. 多头 + 空头 双向：ORB60 ----------
add("ORB60_both_trend_RefStop_EOD", "ORB60", "both", dict(trend_align=True), {},
    stop_mode="ref", exit_mode="stop", max_entries_per_day=1, size_mode="fixed", fixed_size=1)
add("ORB60_both_all_RefStop_EOD", "ORB60", "both", {}, {},
    stop_mode="ref", exit_mode="stop", max_entries_per_day=1, size_mode="fixed", fixed_size=1)

# ---------- F. Donchian 长窗口 EOD + 通道另一侧宽止损 ----------
for fam in ("D26", "D40", "D52"):
    add(f"{fam}L_RefStop_EOD", fam, "long", {}, {},
        stop_mode="ref", exit_mode="stop", max_entries_per_day=3, size_mode="fixed", fixed_size=1)

# ---------- G. 组合：ORB60 多头 + ORB60 空头（同一信号反向）不适用；用 ORB30 多头作补充 ----------
add("ORB30L_trend_RefStop_Time16", "ORB30", "long", dict(trend_align=True), {},
    stop_mode="ref", exit_mode="stop", time_bars=16, **base)


def run_one(f, cfg, start, end):
    t0 = time.time()
    out = R.run(f, cfg["family"], cfg["filt"], cfg["side"], start=start, end=end,
                bt_params=cfg["bt_params"], **cfg["fam_params"])
    st, ts = out["stats"], out["trade_stats"]
    return dict(name=cfg["name"], family=cfg["family"], side=cfg["side"],
                n=ts.get("n", 0), win=round(ts.get("win", np.nan) * 100, 1),
                pf=round(ts.get("pf", np.nan), 2),
                avg_pnl=round(ts.get("avg_pnl", 0.0), 2),
                net_pnl=round(out["final"] - 100000.0, 0),
                total=round(st.get("total_return", np.nan) * 100, 2),
                cagr=round(st.get("cagr", np.nan) * 100, 2),
                maxdd=round(st.get("max_dd", np.nan) * 100, 2),
                sharpe=round(st.get("sharpe", np.nan), 2),
                calmar=round(st.get("calmar", np.nan), 2), dur=round(time.time() - t0, 1))


def main():
    f = R.load_features()
    rows = []
    for i, cfg in enumerate(CONFIGS):
        try:
            a = run_one(f, cfg, *IS)
            b = run_one(f, cfg, *OOS)
            rows.append(dict(name=cfg["name"], family=cfg["family"], side=cfg["side"],
                             **{f"is_{k}": v for k, v in a.items() if k not in ("name", "family", "side")},
                             **{f"oos_{k}": v for k, v in b.items() if k not in ("name", "family", "side")}))
            print(f"[{i+1}/{len(CONFIGS)}] {cfg['name']:<36} IS {a['net_pnl']:>7.0f} sh {a['sharpe']:>5.2f} | "
                  f"OOS {b['net_pnl']:>7.0f} sh {b['sharpe']:>5.2f}", flush=True)
        except Exception as e:
            print(f"[{i+1}/{len(CONFIGS)}] {cfg['name']:<36} ERROR {type(e).__name__}: {e}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT, index=False)
    print(f"wrote {OUT} ({len(df)})")


if __name__ == "__main__":
    main()
