"""日线体制 + 15 分钟方向镜像（新想法验证）。

思路：先用同一套趋势模型在**日线**上判断当天是多头还是空头体制，
   - 日线上升 → 沿用 v1.1（ORB+B，只做多）
   - 日线下降 → 镜像（15 分钟破位做空，只做空）

关键：日线体制只用**前一日收盘**的数据，当天开盘前就已确定，无前视。

对照组：
  A  纯多头（v1.1 原样）
  B  多空都做、不加日线过滤（用来隔离"日线过滤"本身的价值）
  C  日线体制切换（本想法）

用法：python daily_regime.py [--lev 2.85]
"""
from __future__ import annotations
import sys
import numpy as np
import pandas as pd

import tl_data as D
import tl_run as R
import tl_signals as S
import tl_structure_b as SB
import tl_engine as ENG
import tl_metrics as M

START, END = "2020-04-27", "2026-12-04"


def features() -> pd.DataFrame:
    base = D.load_mnq()
    adj = pd.read_csv("../../data/mnq_15m_rolladj.csv", parse_dates=["dt"]).set_index("dt")
    for c in ("open", "high", "low", "close"):
        base[c] = adj[c].reindex(base.dt).values
    D.load_mnq = lambda clean=True: base.copy()
    try:
        return R.load_features(cache=False)
    finally:
        D.load_mnq = D.load_mnq


def daily_regime(f: pd.DataFrame, span: int = 50) -> pd.Series:
    """每个 RTH 日的日线多空体制：用前一日收盘 vs 前一日日线 EMA。"""
    rth = f[f["is_rth"].fillna(False).astype(bool)]
    close = rth.groupby("rth_day")["close"].last().sort_index()
    ema = close.ewm(span=span, adjust=False).mean()
    up = (close > ema).shift(1)          # 前一日判断，当日可用
    regime = pd.Series(np.where(up.fillna(False), 1, -1), index=up.index)
    return regime


def build(f: pd.DataFrame, mode: str):
    valid = f["is_valid_day"].fillna(False).astype(bool)
    orb = S.orb_signals(f, 60, first_only=True)
    orb = orb.where(valid, 0)
    up = f["close"] > f["ema50"]
    dn = f["close"] < f["ema50"]

    fb = SB.build_b(f, 78, tol_atr=0.4)
    bl = SB.signals_b(fb, "stb78_40", "B")
    bst = SB.stop_ref_b(fb, "stb78_40", bl)
    ost = R.build_stop_px(f, "ORB60", orb)
    sst = R.build_stop_px(f, "ORB60", -orb.abs())       # 空头止损 = 区间上沿

    reg = daily_regime(f).reindex(f["rth_day"]).values
    up_day = reg > 0

    long_orb = (orb > 0) & up
    long_b = bl > 0
    short_orb = (orb < 0) & dn

    sig = pd.Series(0.0, index=f.index)
    px = pd.Series(np.nan, index=f.index)

    # D：只用日线过滤掉"下坡日"的多头，不做空（隔离过滤本身的价值）
    filter_long = mode in ("C", "D")
    if mode in ("A", "B", "C", "D"):
        sel = long_orb if not filter_long else (long_orb & up_day)
        sig = sig.where(~sel, 1.0)
        px = px.where(~sel, ost)
        selb = long_b if not filter_long else (long_b & up_day)
        take = selb & (sig == 0)
        sig = sig.where(~take, 1.0)
        px = px.where(~take, bst)
    if mode in ("B", "C"):
        s = short_orb if mode == "B" else (short_orb & ~up_day)
        s = s & (sig == 0)
        sig = sig.where(~s, -1.0)
        px = px.where(~s, f.loc[s, "orb60_hi"])

    return R.merge_sig(f, sig, px)


def run(f: pd.DataFrame, mode: str, lev: float | None):
    d = build(f, mode)
    kw = dict(start=START, end=END, stop_mode="ref", exit_mode="stop", eod_flat=False,
              exit_next_open=True, max_entries_per_day=1, cash=50000)
    if lev:
        kw.update(size_mode="notional", notional_frac=lev, max_size=80)
    else:
        kw.update(size_mode="fixed", fixed_size=1)
    r = ENG.run_backtest(d, **kw)
    eq = M.equity_daily(r["equity"])
    return r, eq, M.stats(eq)


def main() -> None:
    lev = None
    if "--lev" in sys.argv:
        lev = float(sys.argv[sys.argv.index("--lev") + 1])
    f = features()
    print(f"口径: 换月复权, {'名义 %.2fx' % lev if lev else '1 手 / $50k'}, 2020-04~2026-12\n")
    print(f"{'变体':<34}{'笔数':>6}{'多/空':>9}{'CAGR':>8}{'最大回撤':>10}{'Sharpe':>8}")
    out = {}
    for mode, tag in (("A", "A 纯多头（v1.1 原样）"),
                      ("D", "D 仅用日线过滤多头（不做空）"),
                      ("B", "B 多空都做（无日线过滤）"),
                      ("C", "C 日线体制切换（本想法）")):
        r, eq, st = run(f, mode, lev)
        tr = r["trades"]
        nl = int((tr["dir"] > 0).sum()); ns = int((tr["dir"] < 0).sum())
        print(f"{tag:<34}{len(tr):>6}{f'{nl}/{ns}':>9}{st['cagr']*100:>7.2f}%{st['max_dd']*100:>9.2f}%{st['sharpe']:>8.2f}")
        out[mode] = (r, eq, st)

    print("\n逐年收益 / 年内回撤")
    years = [y for y in sorted(out["A"][1].index.year.unique()) if len(out["A"][1][out["A"][1].index.year == y]) > 20]
    print(f"{'年份':<6}" + "".join(f"{m:>18}" for m in ("A", "D", "B", "C")))
    for y in years:
        row = f"{y:<6}"
        for m in ("A", "D", "B", "C"):
            e = out[m][1][out[m][1].index.year == y]
            ret = (e.iloc[-1] / e.iloc[0] - 1) * 100
            dd = ((e / e.cummax() - 1).min()) * 100
            row += f"{ret:>9.1f}%/{dd:>6.1f}%"
        print(row)


if __name__ == "__main__":
    main()
