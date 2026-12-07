#!/usr/bin/env python3
"""广谱事件扫描：突破家族 × 方向 × 过滤器，输出超额收益与 t 值。

仅用于研究/预筛；最终收益结论一律由 Backtrader 原生账户复现。
"""
from __future__ import annotations

import itertools

import numpy as np
import pandas as pd

import tl_data as D
import tl_event as E
import tl_signals as S

OUT = "results/event_scan.csv"

FAMILIES = {}
for N in S.RTH_WINDOWS:
    FAMILIES[f"D{N}"] = ("donchian", N)
for m in (15, 30, 60):
    FAMILIES[f"ORB{m}"] = ("orb", m)
FAMILIES["PDH"] = ("pdh", None)
FAMILIES["HOD"] = ("hod", None)


def make_sig(f, kind, p):
    if kind == "donchian":
        return S.donchian_signals(f, p)
    if kind == "orb":
        return S.orb_signals(f, p)
    if kind == "pdh":
        return S.pdh_signals(f)
    if kind == "hod":
        return S.hod_signals(f)
    raise ValueError(kind)


# (name, predicate) —— 返回布尔 Series（在事件表上评估）
def filters_for(fam: str) -> dict:
    out = {"all": lambda e: pd.Series(True, index=e.index)}
    out["vol>=1.2"] = lambda e: e["rvol"] >= 1.2
    out["vol>=1.5"] = lambda e: e["rvol"] >= 1.5
    out["vol<=0.8"] = lambda e: e["rvol"] <= 0.8
    out["atr_hi(>=0.5)"] = lambda e: e["atr_pct"] >= 0.5
    out["atr_lo(<=0.3)"] = lambda e: e["atr_pct"] <= 0.3
    out["morning(<=8)"] = lambda e: e["bar_no"] <= 8
    out["early(<=4)"] = lambda e: e["bar_no"] <= 4
    out["midday(6-14)"] = lambda e: (e["bar_no"] >= 6) & (e["bar_no"] <= 14)
    out["late(>=16)"] = lambda e: e["bar_no"] >= 16
    out["trend_align"] = lambda e: (e["sig"] > 0) == (e["above_ema50"] > 0.5)
    out["gap_align"] = lambda e: (e["sig"] > 0) == (e["gap"] > 0)
    # 结构质量（仅 N>=20 家族有 tests/depth）
    out["tests>=2"] = lambda e: e[["tests_20", "tests_26", "tests_40", "tests_52", "tests_78"]].max(axis=1) >= 2
    out["depth>=1"] = lambda e: e[["depth_20", "depth_26", "depth_40", "depth_52", "depth_78"]].max(axis=1) >= 1.0
    # 组合
    out["vol>=1.2 & morning"] = lambda e: (e["rvol"] >= 1.2) & (e["bar_no"] <= 8)
    out["atr_hi & morning"] = lambda e: (e["atr_pct"] >= 0.5) & (e["bar_no"] <= 8)
    out["trend & vol>=1.2"] = lambda e: ((e["sig"] > 0) == (e["above_ema50"] > 0.5)) & (e["rvol"] >= 1.2)
    return out


def eval_filter(ev, mask, keys=("h1", "h4", "h8", "eod")):
    g = ev[mask]
    rows = []
    for k in keys:
        col = f"excess_{k}"
        if col not in g or g[col].notna().sum() < 20:
            continue
        x = g[f"net_{k}"].dropna()
        ex = g[col].dropna()
        rows.append(dict(horizon=k, n=len(x),
                         net_pts=round(x.mean(), 2),
                         t_net=round(E._t_dayclust(g, f"net_{k}"), 2),
                         excess_pts=round(ex.mean(), 2),
                         t_excess=round(E._t_dayclust(g, col), 2),
                         hit=round(float((x > 0).mean() * 100), 1)))
    return rows


def main():
    f = S.build_all()
    base = E.baseline_by_bar(f)
    print("features + baseline ready", flush=True)
    records = []
    for fam, (kind, p) in FAMILIES.items():
        sig = make_sig(f, kind, p)
        sig = sig.where(f["is_valid_day"].fillna(False), 0)
        ev = E.event_table(f, E.daily_first(sig, f["rth_day"]), base=base)
        ev["family"] = fam
        print(f"{fam:<8} events {len(ev):>5}", flush=True)
        fl = filters_for(fam)
        for sname, (side, g) in itertools.product(fl, [("LONG", ev[ev.sig > 0]), ("SHORT", ev[ev.sig < 0])]):
            if len(g) == 0:
                continue
            try:
                m = fl[sname](g).fillna(False)
            except Exception:
                continue
            if m.sum() < 20:
                continue
            for r in eval_filter(g, m):
                records.append(dict(family=fam, side=side, filter=sname, **r))
        ev.to_csv(f"results/events_{fam}.csv", index=False)

    res = pd.DataFrame(records)
    res.to_csv(OUT, index=False)
    print(f"\nwrote {OUT}: {len(res)} rows")
    print("\n=== TOP by t_excess at h4 (n>=30) ===")
    top = res[(res.horizon == "h4") & (res.n >= 30)].sort_values("t_excess", ascending=False)
    print(top.head(30).to_string(index=False))
    print("\n=== TOP by t_excess at eod (n>=30) ===")
    top2 = res[(res.horizon == "eod") & (res.n >= 30)].sort_values("t_excess", ascending=False)
    print(top2.head(20).to_string(index=False))


if __name__ == "__main__":
    main()
