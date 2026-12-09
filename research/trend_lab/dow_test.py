"""同一套 v1.1 规则在微型道指（MYM）上的回测，与 MNQ 并列对照。

MYM 合约口径：$0.50 / 点，tick = 1.0 点（MNQ 是 $2/点、tick 0.25）。
因此把引擎的 MULT/TICK 换成 MYM 的值再跑；佣金沿用 $1.25/边（富途期货佣金另计，这里保守取同值）。
止损与滑点用"点"表达，换成 MYM 后含义不变。

流程与 MNQ 完全一致：
  1. 清洗（去空白 bar、OHLC 合法性）；
  2. RTH 掩码 09:45–16:00，rth_day 归属；
  3. 换月复权——检出季度换月周末的超额缺口（MNQ 缺口 − QQQ 缺口），按同一方法回补；
  4. 有效交易日 = 26 根 RTH bar 的完整日 − 换月日；
  5. ORB60 + 情况 B，只做多，止损结构位，持有到次日 09:30。

用法：python dow_test.py
"""
from __future__ import annotations
import os
import numpy as np
import pandas as pd

import tl_data as D
import tl_engine as ENG
import tl_signals as S
import tl_structure_b as SB
import tl_run as R
import tl_metrics as M

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "..", "data")
START, END = "2020-04-27", "2026-12-04"
CACHE = os.path.join(HERE, ".features_dow.pkl")


def _rth_mask(dt: pd.Series) -> pd.Series:
    mins = dt.dt.hour * 60 + dt.dt.minute
    return (mins >= 9 * 60 + 45) & (mins <= 16 * 60)


def load_symbol(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["dt"]).sort_values("dt").drop_duplicates("dt").reset_index(drop=True)
    df = df[df["dt"] >= pd.Timestamp(START)].copy()
    df = df.dropna(subset=["open", "high", "low", "close"])
    blank = (df["volume"] <= 0) & (df["high"] == df["low"]) & (df["open"] == df["close"])
    df = df[~blank].copy()
    df = df[(df["high"] >= df[["open", "close"]].max(axis=1)) &
            (df["low"] <= df[["open", "close"]].min(axis=1)) &
            (df["high"] >= df["low"])].copy()
    df["bar_start"] = df["dt"] - pd.Timedelta(minutes=15)
    df["is_rth"] = _rth_mask(df["dt"])
    df["hm"] = df["dt"].dt.hour * 60 + df["dt"].dt.minute
    day = df["dt"].dt.normalize()
    df["rth_day"] = day.where(df["is_rth"], day + pd.Timedelta(days=1))
    dow = df["rth_day"].dt.dayofweek
    df["rth_day"] = df["rth_day"].where(dow != 5, df["rth_day"] + pd.Timedelta(days=2))
    df["rth_day"] = df["rth_day"].where(dow != 6, df["rth_day"] + pd.Timedelta(days=1))
    return df.reset_index(drop=True)


def third_friday(y: int, m: int) -> pd.Timestamp:
    t = pd.Timestamp(year=y, month=m, day=1)
    return t + pd.Timedelta(days=(4 - t.day_of_week) % 7) + pd.Timedelta(days=14)


def roll_adjust(df: pd.DataFrame, bench: pd.DataFrame, min_pct: float = 0.3) -> tuple[pd.DataFrame, pd.DataFrame]:
    """按季度到期日锚定，检出换月周末的超额缺口并回补（与 MNQ 的 roll_adjust.py 同法）。

    基准必须选同指数族的 ETF：纳指用 QQQ，道指用 DIA——用错基准会把两个指数的真实
    背离误判成换月跳变。
    """
    x = df.copy()
    rth = x[x["is_rth"]]
    first = rth.groupby("rth_day").first()
    last = rth.groupby("rth_day").last()
    days = sorted(set(first.index) & set(last.index))
    pos = {d: i for i, d in enumerate(days)}
    q = bench.set_index(bench.dt.dt.normalize())
    rows = []
    for y in range(2020, 2027):
        for m in (3, 6, 9, 12):
            exp = third_friday(y, m)
            prior = [d for d in days if pd.Timestamp(d) <= exp]
            if not prior:
                continue
            i = pos[prior[-1]]
            best = None
            for j in range(max(1, i - 6), i):
                d, p = days[j], days[j - 1]
                if d not in q.index or p not in q.index:
                    continue
                base = float(last.loc[p, "close"])
                actual = float(first.loc[d, "open"]) - base
                expected = base * float(q.loc[d, "open"] / q.loc[p, "close"] - 1)
                excess = actual - expected
                if best is None or excess > best["excess_gap"]:
                    best = {"roll_day": d, "prev_day": p, "base_close": base, "actual_gap": actual,
                            "expected_gap": expected, "excess_gap": excess,
                            "excess_pct": excess / base * 100}
            if best:
                rows.append(best)
    info = pd.DataFrame(rows)
    rolls = info[info["excess_pct"].abs() >= min_pct].copy() if len(info) else info
    if rolls.empty:
        return x, info
    cum = np.zeros(len(x))
    for r in rolls.itertuples():
        bdt = np.datetime64(pd.Timestamp(first.loc[r.roll_day, "dt"]))
        cum += np.where(x["dt"].values < bdt, r.excess_gap, 0.0)
    for c in ("open", "high", "low", "close"):
        x[c] = x[c].astype(float) + cum
    return x, info


def valid_days(df: pd.DataFrame) -> set:
    rth = df[df["is_rth"]]
    cnt = rth.groupby("rth_day").size()
    return set(cnt[cnt == 26].index)


def run(sym: str, path: str, mult: float, tick: float, bench: pd.DataFrame):
    raw = load_symbol(path)
    adj, roll_info = roll_adjust(raw, bench)
    feat = S.build_features(adj)
    vd = valid_days(adj)
    feat["is_valid_day"] = feat["rth_day"].isin(vd)
    roll_days = set(roll_info[roll_info["excess_pct"].abs() >= 0.3]["roll_day"]) if len(roll_info) else set()
    feat.loc[feat["rth_day"].isin(roll_days), "is_valid_day"] = False
    print(f"\n=== {sym} ===")
    print(f"  bar {len(adj):,} | RTH 交易日 {len(vd)} | 检出换月 {len(roll_days)} 次"
          + (f" | 超额缺口均值 {roll_info[roll_info.excess_pct.abs()>=0.3].excess_gap.mean():+.1f} 点" if roll_days else ""))

    old_mult, old_tick = ENG.MULT, ENG.TICK
    ENG.MULT, ENG.TICK = mult, tick
    try:
        orb = S.orb_signals(feat, 60, first_only=True)
        orb = orb.where((feat["close"] > feat["ema50"]) & feat["is_valid_day"].astype(bool), 0.0)
        ost = R.build_stop_px(feat, "ORB60", orb)
        fb = SB.build_b(feat, 78, tol_atr=0.4)
        bl = SB.signals_b(fb, "stb78_40", "B")
        bst = SB.stop_ref_b(fb, "stb78_40", bl)
        sig = pd.Series(0.0, index=feat.index); px = pd.Series(np.nan, index=feat.index)
        sig = sig.where(orb <= 0, 1.0); px = px.where(orb <= 0, ost)
        t = (sig == 0) & (bl > 0)
        sig = sig.where(~t, 1.0); px = px.where(~t, bst)
        d = R.merge_sig(feat, sig, px)
        print(f"  {'规模口径':<18}{'笔数':>6}{'CAGR':>8}{'最大回撤':>10}{'Sharpe':>8}{'年化波动':>9}")
        for tag, kw in (("1 手", dict(size_mode="fixed", fixed_size=1)),
                        ("恒定 1.0× 名义", dict(size_mode="notional", notional_frac=1.0, max_size=80)),
                        ("恒定 2.0× 名义", dict(size_mode="notional", notional_frac=2.0, max_size=80))):
            rr = ENG.run_backtest(d, start=START, end=END, stop_mode="ref", exit_mode="stop", eod_flat=False,
                                  exit_next_open=True, max_entries_per_day=1, cash=50000,
                                  commission=1.25, **kw)
            ee = M.equity_daily(rr["equity"]); ss = M.stats(ee); tt = rr["trades"]
            vol = ee.pct_change().std() * (252 ** 0.5) * 100
            print(f"  {tag:<18}{len(tt):>6}{ss['cagr']*100:>7.2f}%{ss['max_dd']*100:>9.2f}%{ss['sharpe']:>8.2f}{vol:>8.1f}%")
        r = ENG.run_backtest(d, start=START, end=END, stop_mode="ref", exit_mode="stop", eod_flat=False,
                             exit_next_open=True, max_entries_per_day=1, cash=50000,
                             size_mode="notional", notional_frac=1.0, max_size=80, commission=1.25)
        eq = M.equity_daily(r["equity"]); st = M.stats(eq); tr = r["trades"]
        print(f"  净利（恒定1×）${tr.pnl.sum():,.0f}")
        # 夜间漂移占比
        rth = feat[feat["is_rth"]]
        f1 = rth.groupby("rth_day").first(); l1 = rth.groupby("rth_day").last()
        dd = sorted(set(f1.index) & set(l1.index))
        on = []; day_ = []
        for i in range(1, len(dd)):
            p, c = dd[i - 1], dd[i]
            if (c - p).days > 4: continue
            on.append(f1.loc[c, "open"] - l1.loc[p, "close"])
            day_.append(l1.loc[c, "close"] - f1.loc[c, "open"])
        on = np.array(on); day_ = np.array(day_)
        print(f"  隔夜 {on.sum():+.0f} 点 / 日内 {day_.sum():+.0f} 点 | 隔夜占比 {on.sum()/(on.sum()+day_.sum())*100:.0f}%")
        return r, eq, st
    finally:
        ENG.MULT, ENG.TICK = old_mult, old_tick


def main() -> None:
    qqq = pd.read_csv(os.path.join(DATA, "qqq_daily_ohlc.csv"), parse_dates=["dt"])
    dia = pd.read_csv(os.path.join(DATA, "dia_daily_ohlc.csv"), parse_dates=["dt"])
    print("v1.1 同一套规则，换月复权，1 手 / $50k，2020-04~2026-12")
    run("MNQ（微型纳指，基准 QQQ）", os.path.join(DATA, "mnq_15m_full.csv"), 2.0, 0.25, qqq)
    run("MYM（微型道指，基准 DIA）", os.path.join(DATA, "MYM_15m.csv"), 0.5, 1.0, dia)


if __name__ == "__main__":
    main()
