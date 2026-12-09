"""匹配安慰剂：同样的入场时点分布与止损宽度，只把"哪一天"随机化。

目的：回答"v1.1 赚的是选日/选股的能力，还是隔夜多头敞口本来就有的漂移"。

构造方式：
  1. 从真实回测取出每笔交易的 (日内第几根 RTH bar, 止损距离)；
  2. 每次安慰剂：把每笔交易随机指派到一个可交易日，保留原来的 bar 序号与止损距离；
  3. 用完全相同的参数跑回测（相同止损口径、持有到次日 09:30）；
  4. 重复 N 次，得到总净利的零分布，看真实值落在第几分位。

注意：安慰剂会破坏"信号必须与结构一致"这一条件，所以它检验的不是策略本身，
而是"这套持仓时长 + 止损宽度 + 隔夜敞口，随便挑日子能不能拿到同样收益"。

用法：python placebo_matched.py [N] [--adjusted]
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
KW = dict(start=START, end=END, stop_mode="ref", exit_mode="stop", eod_flat=False,
          exit_next_open=True, max_entries_per_day=1, cash=50000, size_mode="fixed", fixed_size=1)


def features(adjusted: bool) -> pd.DataFrame:
    orig = D.load_mnq
    if adjusted:
        base = orig()
        adj = pd.read_csv("../../data/mnq_15m_rolladj.csv", parse_dates=["dt"]).set_index("dt")
        for c in ("open", "high", "low", "close"):
            base[c] = adj[c].reindex(base.dt).values
        D.load_mnq = lambda clean=True: base.copy()
    try:
        return R.load_features(cache=not adjusted)
    finally:
        D.load_mnq = orig


def real_trades(f: pd.DataFrame) -> pd.DataFrame:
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
    r = ENG.run_backtest(d, **KW)
    tr = r["trades"].copy()
    tr["entry_dt"] = pd.to_datetime(tr.entry_dt)
    # 止损价是在"信号 bar"上设的，成交发生在下一根；按时间定位信号 bar
    pos = np.searchsorted(f["dt"].values, tr["entry_dt"].values) - 1
    pos = np.clip(pos, 0, len(f) - 1)
    tr["stop_dist"] = tr["entry"].values - px.values[pos]
    return tr, r


def rth_layout(f: pd.DataFrame) -> tuple[dict, np.ndarray]:
    """每个可交易日 -> 该日 RTH bar 的 frame 索引数组。"""
    mask = f["is_rth"].fillna(False).astype(bool)
    days = f.loc[mask, "dt"].dt.date.values
    idx = np.flatnonzero(mask.values)
    valid = f.loc[mask, "is_valid_day"].fillna(False).astype(bool).values
    layout: dict = {}
    for i, d, ok in zip(idx, days, valid):
        if ok:
            layout.setdefault(d, []).append(i)
    return {k: np.array(v) for k, v in layout.items()}, f["close"].values


def one_draw(tr: pd.DataFrame, layout: dict, closes: np.ndarray, rng, n_rows: int):
    sig = np.zeros(n_rows); px = np.full(n_rows, np.nan)
    days = list(layout.keys())
    picks = rng.choice(len(days), size=len(tr), replace=False)
    order = {}
    for (_, t), p in zip(tr.iterrows(), picks):
        day = days[p]
        lo = layout[day]
        # 保留原来的日内 bar 序号（超出该日长度则跳过）
        k = int(t.get("bar_no", 0)) if "bar_no" in t else 0
        k = min(k, len(lo) - 1)
        i = lo[k]
        if i in order:
            continue
        order[i] = closes[i] - float(t.get("stop_dist", np.nan))
    for i, stop in order.items():
        sig[i] = 1.0
        px[i] = stop
    return sig, px


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 500
    adjusted = "--adjusted" in sys.argv
    f = features(adjusted)
    tr, real = real_trades(f)
    actual = float(real["final"] - 50000)
    print(f"数据口径: {'换月复权' if adjusted else '未复权'}")
    print(f"真实 v1.1: {len(tr)} 笔, 净利 ${actual:,.0f}")

    # 需要每笔的日内 bar 序号（止损距离已在 real_trades 里算好）
    if tr["stop_dist"].isna().any():
        print(f"警告：{int(tr['stop_dist'].isna().sum())} 笔缺止损价，已剔除")
        tr = tr.dropna(subset=["stop_dist"]).reset_index(drop=True)
    f_rth = f[f["is_rth"].fillna(False).astype(bool)].reset_index(drop=True)
    first_bar = f_rth.groupby(f_rth["dt"].dt.date).head(1).reset_index()
    # bar_no：用 dt 在该日 RTH bar 中的位置
    day_bars = f_rth.groupby(f_rth["dt"].dt.date).indices
    bar_no = {}
    for d, idxs in day_bars.items():
        for k, i in enumerate(idxs):
            bar_no[f_rth.loc[i, "dt"]] = k
    tr["bar_no"] = tr["entry_dt"].map(bar_no).fillna(0).astype(int)

    layout, closes = rth_layout(f)
    rng = np.random.default_rng(20261209)
    out = np.zeros(n)
    for it in range(n):
        sig, px = one_draw(tr, layout, closes, rng, len(f))
        d = R.merge_sig(f, pd.Series(sig, index=f.index), pd.Series(px, index=f.index))
        try:
            r = ENG.run_backtest(d, **KW)
            out[it] = r["final"] - 50000
        except Exception:
            out[it] = np.nan
        if (it + 1) % 50 == 0:
            print(f"  {it+1}/{n} 完成, 当前均值 ${np.nanmean(out[:it+1]):,.0f}", flush=True)
    ok = out[~np.isnan(out)]
    pct = (ok < actual).mean() * 100
    print("\n=== 匹配安慰剂结果 ===")
    print(f"次数 {len(ok)}")
    print(f"真实净利           ${actual:,.0f}")
    print(f"安慰剂均值          ${ok.mean():,.0f}")
    print(f"安慰剂 5%/50%/95%   ${np.percentile(ok,5):,.0f} / ${np.percentile(ok,50):,.0f} / ${np.percentile(ok,95):,.0f}")
    print(f"真实值分位          {pct:.1f}%")
    pd.Series(ok).to_csv("results/placebo_matched.csv", index=False, header=["pnl"])


if __name__ == "__main__":
    main()
