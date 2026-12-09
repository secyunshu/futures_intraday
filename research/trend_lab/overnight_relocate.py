"""把隔夜涨幅挪到日内、保持每日收盘价不变，用来检验"策略到底在赚什么"。

动机：压力测试（把隔夜缺口按比例缩小）会同时改变整条价格路径——漂移被拿掉后指数
本身就少涨一大截，任何多头策略都会变差，因此它无法区分"策略依赖隔夜时段"和
"策略依赖上涨行情"。本脚本保持**总涨幅完全不变**，只把收益发生的时间从隔夜搬到日内：

  - 每个 RTH 日的开盘价改为"前一日 16:00 收盘"（隔夜缺口 = 0）
  - 该日 26 根 RTH bar 线性过渡到原收盘价（日内涨幅 = 原来的日内 + 原来的隔夜）
  - 夜盘 bar 全部压平在前收盘水平（夜间价格不动）
  - 每日 16:00 收盘价与原序列完全一致

若策略仍然赚钱 → 它依赖的是上涨行情；若几乎归零 → 它依赖的是"涨幅发生在隔夜"。

用法：python overnight_relocate.py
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
    base = D.load_mnq()
    adj = pd.read_csv("../../data/mnq_15m_rolladj.csv", parse_dates=["dt"]).set_index("dt")
    for c in ("open", "high", "low", "close"):
        base[c] = adj[c].reindex(base.dt).values
    return base


def relocate(base: pd.DataFrame) -> pd.DataFrame:
    x = base.copy()
    x["day"] = x.dt.dt.date
    x["hms"] = x.dt.dt.strftime("%H:%M")
    rth = x[x["is_rth"]]
    first = rth.groupby("day").first()
    last = rth.groupby("day").last()
    days = sorted(set(first.index) & set(last.index))
    prev_close = {days[i]: float(last.loc[days[i - 1], "close"])
                  for i in range(1, len(days)) if (days[i] - days[i - 1]).days <= 4}

    out = x.copy()
    out["_adj"] = 0.0
    for d in days:
        if d not in prev_close:
            continue
        idx = out.index[(out["day"] == d) & (out["is_rth"])]
        n = len(idx)
        if n < 26:
            continue
        gap = prev_close[d] - float(first.loc[d, "open"])
        out.loc[idx, "_adj"] = gap * (1 - np.arange(n) / (n - 1))
    night = out.index[~out["is_rth"]]
    for d in days:
        if d not in prev_close:
            continue
        t0 = pd.Timestamp(first.loc[d, "dt"])
        mask = (out.loc[night, "rth_day"] == pd.Timestamp(d)) & (out.loc[night, "dt"] <= t0)
        idx = night[mask]
        if len(idx):
            out.loc[idx, "_adj"] = prev_close[d] - out.loc[idx, "close"]
    for c in ("open", "high", "low", "close"):
        out[c] = out[c].astype(float) + out["_adj"]
    return out.drop(columns=["_adj", "day", "hms"])


def run(f: pd.DataFrame) -> tuple[int, float, float, float, float]:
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
    eq = M.equity_daily(r["equity"]); st = M.stats(eq)
    return len(r["trades"]), float(r["trades"].pnl.sum()), st["cagr"], st["max_dd"], st["sharpe"]


def main() -> None:
    base = load_base()
    moved = relocate(base)

    # 校验：收盘价不变、隔夜缺口归零
    v = moved[moved["is_rth"]].copy(); v["hms"] = v.dt.dt.strftime("%H:%M")
    o = v[v.hms == "09:45"].set_index(v[v.hms == "09:45"].dt.dt.date)["open"]
    rth = base[base["is_rth"]]
    first = rth.groupby(rth.dt.dt.date).first(); last = rth.groupby(rth.dt.dt.date).last()
    days = sorted(set(first.index) & set(last.index))
    gaps = [o[d] - float(last.loc[days[i - 1], "close"]) for i, d in enumerate(days)
            if i > 0 and (d - days[i - 1]).days <= 4 and d in o.index]
    orig = [float(first.loc[days[i], "open"]) - float(last.loc[days[i - 1], "close"])
            for i in range(1, len(days)) if (days[i] - days[i - 1]).days <= 4]
    print(f"校验：隔夜缺口 {np.mean(gaps):+.2f} 点（原 {np.mean(orig):+.2f}）")

    print(f"\n{'情形':<26}{'笔数':>6}{'净利$':>12}{'CAGR':>9}{'最大回撤':>10}{'Sharpe':>8}")
    D.load_mnq = lambda clean=True: base
    try:
        f0 = R.load_features(cache=False)
    finally:
        D.load_mnq = load_base
    n, pnl, cagr, dd, sh = run(f0)
    print(f"{'实际（涨幅在隔夜）':<26}{n:>6}{pnl:>12,.0f}{cagr*100:>8.2f}%{dd*100:>9.2f}%{sh:>8.2f}")

    D.load_mnq = lambda clean=True: moved
    try:
        f1 = R.load_features(cache=False)
    finally:
        D.load_mnq = load_base
    n, pnl, cagr, dd, sh = run(f1)
    print(f"{'涨幅挪到日内（总涨幅不变）':<26}{n:>6}{pnl:>12,.0f}{cagr*100:>8.2f}%{dd*100:>9.2f}%{sh:>8.2f}")


if __name__ == "__main__":
    main()
