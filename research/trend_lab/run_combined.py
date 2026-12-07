#!/usr/bin/env python3
"""组合策略：ORB60（开盘策略，只做多） + 情况 B（盘中结构突破，多空双向）同账户。

用户设计：
  - 开盘 60 分钟（09:30–10:30）只构建 ORB 区间；ORB 条件满足则执行；
  - 10:30 之后，ORB 与情况 B 同时生效；
  - 一次只持一仓：ORB 占仓时 B 不叠加；ORB 止损/平仓后 B 可接管；
  - 情况 B 多空双向（阻力多次测试→做多；支撑多次测试→做空）；
  - 16:00 EOD 全部平仓。

实现要点：
  - 情况 B 空头用「价格镜像」：把 high/low/close 取负并交换高低，跑同一套
    多头结构特征，再把信号/止损映射回真实价格（严格等价）。
  - 同 bar 优先级：ORB > B 多 > B 空。
  - B 只在 bar_no >= 4（10:30 之后）开仓。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import tl_bench as BENCH
import tl_engine as ENG
import tl_metrics as M
import tl_run as R
import tl_signals as S
import tl_structure_b as SB
import run_final as F

FULL = ("2020-04-26", "2026-12-02")
IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")
N_B = 78
TOL_B = 0.4


def build_both_directions(f):
    """返回 (B多头信号, B空头信号, 多头结构止损, 空头结构止损)。"""
    pref = f"stb{N_B}_{int(TOL_B*100)}"
    # 多头
    fb = SB.build_b(f, N_B, tol_atr=TOL_B)
    bl = SB.signals_b(fb, pref, "B")
    sl = SB.stop_ref_b(fb, pref, bl)
    # 空头：价格镜像
    flip = f.copy()
    flip["open"] = -f["open"]
    flip["high"] = -f["low"]
    flip["low"] = -f["high"]
    flip["close"] = -f["close"]
    fbf = SB.build_b(flip, N_B, tol_atr=TOL_B)
    bs = -SB.signals_b(fbf, pref, "B")         # flipped 多头 = 真实空头（取负）
    ss = -SB.stop_ref_b(fbf, pref, -bs)        # flipped 止损取负 = 真实空头止损
    return bl, bs, sl, ss


def main():
    f = R.load_features()
    # ORB 多头
    orb_sig = R.build_signal(f, "ORB60", dict(trend_align=True), "long")
    orb_stop = R.build_stop_px(f, "ORB60", orb_sig)
    # 情况 B 双向
    bl, bs, sl, ss = build_both_directions(f)

    # B 只允许 10:30 之后（bar_no >= 4）
    late = f["bar_no"].fillna(-1) >= 4
    bl_late = bl.where(late, 0.0)
    bs_late = bs.where(late, 0.0)

    print(f"信号数：ORB60 多 {int((orb_sig>0).sum())} | B多(全天) {int((bl>0).sum())} | B空(全天) {int((bs<0).sum())} "
          f"| B多(10:30后) {int((bl_late>0).sum())} | B空(10:30后) {int((bs_late<0).sum())}")

    # ---- 各策略单独 + 组合 ----
    def make_px(lb, sb):
        px = pd.Series(np.nan, index=f.index)
        px = px.where(lb <= 0, sl)
        px = px.where(sb >= 0, ss)
        return px
    b_both_px = make_px(bl_late, bs_late)
    b_both_px_full = make_px(bl, bs)
    variants = {
        "ORB60_only": (orb_sig.clip(lower=0), orb_stop),
        "B_both_late": ((bl_late + bs_late).clip(-1, 1), b_both_px),
        "B_both_full": ((bl + bs).clip(-1, 1), b_both_px_full),
        "COMBO_late": (None, None),
        "COMBO_full": (None, None),
    }

    def combo_sig_stop(lb, sb):
        sig = pd.Series(0.0, index=f.index)
        spx = pd.Series(np.nan, index=f.index)
        # 优先级：ORB > B多 > B空
        sig = sig.where(orb_sig <= 0, 1.0)
        spx = spx.where(orb_sig <= 0, orb_stop)
        take_bl = (sig == 0) & (lb > 0)
        sig = sig.where(~take_bl, 1.0)
        spx = spx.where(~take_bl, sl)
        take_bs = (sig == 0) & (sb < 0)
        sig = sig.where(~take_bs, -1.0)
        spx = spx.where(~take_bs, ss)
        return sig, spx

    variants["COMBO_late"] = combo_sig_stop(bl_late, bs_late)
    variants["COMBO_full"] = combo_sig_stop(bl, bs)

    spy = BENCH.bench_series("SPY", FULL[0], FULL[1], div=0.013)
    results = {}
    rows = []
    for name, (sig, spx) in variants.items():
        if sig is None:
            continue
        df = R.merge_sig(f, sig, spx if spx is not None else pd.Series(np.nan, index=f.index))
        for tag, sizing in (("1手", dict(size_mode="fixed", fixed_size=1)),
                            ("2.5x", dict(size_mode="notional", notional_frac=2.5, max_size=80))):
            bt = dict(stop_mode="ref", exit_mode="stop", eod_flat=True,
                      max_entries_per_day=3)
            bt.update(sizing)
            out = {}
            for lab, (a, b) in (("IS", IS), ("OOS", OOS), ("FULL", FULL)):
                r = ENG.run_backtest(df, start=a, end=b, **bt)
                ed = M.equity_daily(r["equity"])
                out[lab] = dict(st=M.stats(ed), ts=M.trade_stats(r["trades"]),
                                net=r["final"] - 100000, eq=ed, trades=r["trades"])
            fu = out["FULL"]
            sr = fu["eq"].pct_change().dropna()
            ab = M.alpha_beta(sr, spy.pct_change().dropna())
            y = fu["eq"].groupby(fu["eq"].index.year).apply(
                lambda x: x.iloc[-1] / x.iloc[0] - 1)
            rec = dict(strategy=name, sizing=tag, n=fu["ts"]["n"], net=round(fu["net"]),
                       cagr=round(fu["st"]["cagr"] * 100, 2),
                       dd=round(fu["st"]["max_dd"] * 100, 2),
                       sharpe=round(fu["st"]["sharpe"], 2),
                       calmar=round(fu["st"]["calmar"], 2),
                       pf=round(fu["ts"]["pf"], 2), win=round(fu["ts"]["win"] * 100, 1),
                       is_sh=round(out["IS"]["st"]["sharpe"], 2),
                       oos_sh=round(out["OOS"]["st"]["sharpe"], 2),
                       alpha=round(ab["alpha_annual"] * 100, 2),
                       beta=round(ab["beta"], 2),
                       corr=round(float(sr.corr(spy.pct_change())), 3),
                       **{f"y{k}": round(float(v) * 100, 1) for k, v in y.items()})
            rows.append(rec)
            if tag == "2.5x":
                results[name] = fu["eq"]
            print(f"{name:<11}{tag:<5} n={rec['n']:>4} net={rec['net']:>8.0f} "
                  f"CAGR={rec['cagr']:>6.2f}% DD={rec['dd']:>6.2f}% Sharpe={rec['sharpe']:>5.2f} "
                  f"IS={rec['is_sh']:>5.2f} OOS={rec['oos_sh']:>5.2f} "
                  f"alpha={rec['alpha']:>6.2f}% beta={rec['beta']:>5.2f} corr={rec['corr']:>5.3f}", flush=True)

    df = pd.DataFrame(rows)
    df.to_csv("results/combo_orb_b.csv", index=False)
    ycols = [c for c in df.columns if c.startswith("y")]
    print("\n=== 逐年（2.5x 名义，%）===")
    print(df[df.sizing == "2.5x"][["strategy"] + ycols].to_string(index=False))
    if len(results) >= 2:
        rets = pd.DataFrame({k: v.pct_change() for k, v in results.items()}).dropna()
        print("\n=== 2.5x 日收益相关 ===")
        print(rets.corr().round(3).to_string())
    print("\nwrote results/combo_orb_b.csv")


if __name__ == "__main__":
    main()
