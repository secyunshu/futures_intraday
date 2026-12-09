"""隔夜漂移压力测试：把隔夜收益按比例缩放后重跑 v1.1。

做法（不加人工跳变，保持序列连续）：
  1. 每个 RTH 日 d 的隔夜缺口 g_d = 当日首个 RTH bar 开盘 − 前一日 16:00 收盘；
  2. 目标缺口 f × g_d，于是需要给"d 日及以后"的所有 bar 加累计偏移
     C_d = (f−1) × Σ_{e≤d} g_e；
  3. 夜盘 bar 按所处夜晚的时间比例在 C_{d−1} 与 C_d 之间线性过渡，
     使 16:00 处连续、09:30 处恰好落在 C_d —— 这样只改隔夜幅度，不改日内路径。

f=1.0 为原始数据；f=0.5 表示隔夜漂移只剩一半；f=0 表示隔夜漂移完全消失。

用法：python overnight_stress.py
"""
from __future__ import annotations
import numpy as np
import pandas as pd

import tl_data as D
import tl_run as R
import tl_signals as S
import tl_structure_b as SB
import tl_engine as ENG
import tl_metrics as M

START, END = "2020-04-27", "2026-12-04"


def load_base() -> pd.DataFrame:
    """换月复权后的基座序列（与 P0-1 口径一致）。"""
    base = D.load_mnq()
    adj = pd.read_csv("../../data/mnq_15m_rolladj.csv", parse_dates=["dt"]).set_index("dt")
    for c in ("open", "high", "low", "close"):
        base[c] = adj[c].reindex(base.dt).values
    return base


def stress_frame(base: pd.DataFrame, f: float) -> pd.DataFrame:
    x = base.copy()
    x["day"] = x["dt"].dt.date
    rth = x[x["is_rth"]]
    first = rth.groupby("day").first()
    last = rth.groupby("day").last()
    days = sorted(set(first.index) & set(last.index))
    # 每个 RTH 日的隔夜缺口
    gap = {}
    for i in range(1, len(days)):
        d, p = days[i], days[i - 1]
        gap[d] = float(first.loc[d, "open"]) - float(last.loc[p, "close"])
    # 累计偏移
    cum = {}
    total = 0.0
    for i, d in enumerate(days):
        if i > 0:
            total += gap.get(d, 0.0)
        cum[d] = (f - 1.0) * total
    # 映射：RTH bar 用 C_d；夜盘 bar 按夜晚进度线性过渡
    out = x.copy()
    out["_adj"] = 0.0
    rth_idx = out.index[out["is_rth"]]
    day_of = out.loc[rth_idx, "day"]
    out.loc[rth_idx, "_adj"] = day_of.map(cum).fillna(0.0).values

    # 夜盘：属于下一个 RTH 日，从上一日 16:00 到本日 09:30 线性插值
    night = out[~out["is_rth"]]
    for d in days:
        prev_days = [q for q in days if q < d]
        if not prev_days:
            continue
        p = prev_days[-1]
        t0 = pd.Timestamp(f"{p} 16:00:00", tz=night["dt"].dt.tz)
        t1 = pd.Timestamp(f"{d} 09:30:00", tz=night["dt"].dt.tz)
        seg = night[(night["rth_day"].astype(str) == str(d)) & (night["dt"] > t0) & (night["dt"] <= t1)]
        if len(seg) == 0:
            continue
        frac = (seg["dt"] - t0) / (t1 - t0)
        adj = cum.get(p, 0.0) + (cum.get(d, 0.0) - cum.get(p, 0.0)) * frac
        out.loc[seg.index, "_adj"] = adj.values
    for c in ("open", "high", "low", "close"):
        out[c] = out[c].astype(float) + out["_adj"]
    return out.drop(columns=["_adj", "day"])


def run(f: pd.DataFrame, tag: str):
    orb = S.orb_signals(f, 60, first_only=True)
    orb = orb.where((f["close"] > f["ema50"]) & f["is_valid_day"].fillna(False).astype(bool), 0.0)
    ost = R.build_stop_px(f, "ORB60", orb)
    fb = SB.build_b(f, 78, tol_atr=0.4)
    bl = SB.signals_b(fb, "stb78_40", "B")
    bst = SB.stop_ref_b(fb, "stb78_40", bl)
    sig = pd.Series(0.0, index=f.index); px = pd.Series(np.nan, index=f.index)
    sig = sig.where(orb <= 0, 1.0); px = px.where(orb <= 0, ost)
    t = (sig == 0) & (bl > 0); sig = sig.where(~t, 1.0); px = px.where(~t, bst)
    d = R.merge_sig(f, sig, px)
    r = ENG.run_backtest(d, start=START, end=END, stop_mode="ref", exit_mode="stop", eod_flat=False,
                         exit_next_open=True, max_entries_per_day=1, cash=50000,
                         size_mode="fixed", fixed_size=1)
    eq = M.equity_daily(r["equity"]); st = M.stats(eq); tr = r["trades"]
    print(f"{tag:<28}{len(tr):>6}{tr.pnl.sum():>12,.0f}{st['cagr']*100:>9.2f}%{st['max_dd']*100:>10.2f}%{st['sharpe']:>8.2f}")
    return eq


def main() -> None:
    base = load_base()
    print("v1.1 在隔夜漂移被削弱后的表现（1 手 / $50k，换月复权）\n")
    print(f"{'隔夜漂移保留比例':<28}{'笔数':>6}{'净利$':>12}{'CAGR':>10}{'最大回撤':>11}{'Sharpe':>8}")
    for f in (1.0, 0.75, 0.5, 0.25, 0.0):
        fr = stress_frame(base, f)
        D.load_mnq = lambda clean=True: fr
        try:
            x = R.load_features(cache=False)
        finally:
            D.load_mnq = load_base
        run(x, f"{f*100:.0f}%")


if __name__ == "__main__":
    main()
