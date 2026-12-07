#!/usr/bin/env python3
"""最终候选策略的完整评估：年表、SPY 对比、仓位规模、成本阶梯、alpha/beta、图。

用法：python run_final.py <config_name>
配置在 FINALS 里定义；也可被其它脚本 import。
"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import tl_bench as BENCH
import tl_metrics as M
import tl_engine as ENG
import tl_run as R

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
FIGS = os.path.join(HERE, "figs")

FULL = ("2020-04-26", "2026-12-02")
IS = ("2020-04-26", "2023-12-31")
OOS = ("2024-01-01", "2026-12-02")

# ---------------- 候选定义（最终规则） ----------------
FINALS = {
    # 多头主策略 A：ORB60 + 趋势过滤 + 区间另一侧宽止损 + EOD 平仓
    "L_ORB60_REF": dict(
        family="ORB60", side="long", filt=dict(trend_align=True), fam_params={},
        bt=dict(stop_mode="ref", exit_mode="stop", size_mode="fixed", fixed_size=1,
                max_entries_per_day=1)),
    # 多头主策略 B：ORB30 + 趋势过滤 + 1.5 ATR 止损 + EOD
    "L_ORB30_ATR": dict(
        family="ORB30", side="long", filt=dict(trend_align=True), fam_params={},
        bt=dict(stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1,
                max_entries_per_day=1)),
    # 多头主策略 C：ORB60 + 趋势过滤 + 2.0ATR 初始止损 / 2.5ATR 移动
    "L_ORB60_TRAIL": dict(
        family="ORB60", side="long", filt=dict(trend_align=True), fam_params={},
        bt=dict(stop_atr=2.0, exit_mode="stop_trail", trail_atr=2.5, size_mode="fixed",
                fixed_size=1, max_entries_per_day=1)),
    # 镜像空头：ORB15 早盘破位 + 1.5 ATR 止损 + EOD
    "S_ORB15": dict(
        family="ORB15", side="short", filt={}, fam_params={},
        bt=dict(stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1,
                max_entries_per_day=1, entry_bar_min=1, entry_bar_max=4)),
    # 多空双袖：同一账户、一次一仓、各自区间另一侧止损
    "COMBO": dict(
        combo=dict(lf="ORB60", lfilt=dict(trend_align=True), sf="ORB15", sfilt={}),
        bt=dict(stop_mode="ref", exit_mode="stop", size_mode="fixed", fixed_size=1,
                max_entries_per_day=2)),
    # 隔夜变体（对照，不属"日内"）
    "L_ORB60_ON": dict(
        family="ORB60", side="long", filt=dict(trend_align=True), fam_params={},
        bt=dict(stop_atr=1.5, exit_mode="stop", size_mode="fixed", fixed_size=1,
                max_entries_per_day=1, eod_flat=False, exit_next_open=True)),
}


def build_df(f, cfg):
    if "combo" in cfg:
        c = cfg["combo"]
        sig, px = R.build_combo(f, c["lf"], c["lfilt"], c["sf"], c["sfilt"])
        return R.merge_sig(f, sig, px), sig
    sig = R.build_signal(f, cfg["family"], cfg["filt"], cfg["side"])
    px = R.build_stop_px(f, cfg["family"], sig)
    return R.merge_sig(f, sig, px), sig


def run_cfg(f, cfg, start=FULL[0], end=FULL[1], bt_over=None, slippage=None, commission=None):
    df, sig = build_df(f, cfg)
    bt = dict(cfg["bt"])
    if bt_over:
        bt.update(bt_over)
    res = ENG.run_backtest(df, start=start, end=end, **bt,
                           **({"slippage": slippage} if slippage is not None else {}),
                           **({"commission": commission} if commission is not None else {}))
    ed = M.equity_daily(res["equity"])
    return dict(res=res, equity=ed, stats=M.stats(ed), tstats=M.trade_stats(res["trades"]),
                trades=res["trades"], sig=sig)


def annual_vs_spy(equity: pd.Series, spy_div=0.0):
    spy = BENCH.bench_series("SPY", str(equity.index[0].date()), str(equity.index[-1].date()),
                             div=spy_div)
    return BENCH.yearly_table(equity, spy, div=spy_div), spy


def summarize_line(name, st, ts):
    return (f"{name:<22} n={ts.get('n',0):>5} net={st.get('final_value',np.nan)-100000:>9.0f} "
            f"CAGR={st.get('cagr',np.nan)*100:>6.2f}% DD={st.get('max_dd',np.nan)*100:>6.1f}% "
            f"Sharpe={st.get('sharpe',np.nan):>5.2f} PF={ts.get('pf',np.nan):>4.2f} "
            f"win={ts.get('win',np.nan)*100:>5.1f}%")


def full_eval(name, f=None, save=True):
    if f is None:
        f = R.load_features()
    cfg = FINALS[name]
    out = run_cfg(f, cfg)
    st, ts, eq = out["stats"], out["tstats"], out["equity"]
    print(summarize_line(name, st, ts))

    # IS / OOS
    is_out = run_cfg(f, cfg, *IS)
    oos_out = run_cfg(f, cfg, *OOS)
    print(summarize_line(name + " [IS]", is_out["stats"], is_out["tstats"]))
    print(summarize_line(name + " [OOS]", oos_out["stats"], oos_out["tstats"]))

    # 年表 vs SPY
    yt, spy = annual_vs_spy(eq)
    print("\n年度对比（1 手 / $100k，SPY=价格收益）：")
    BENCH.print_annual(yt)

    # SPY 全期
    spy_stats = M.stats(spy)
    print("\n" + M.fmt_stats_row("SPY_BH_price", spy_stats))
    print(M.fmt_stats_row("STRATEGY", st))

    # alpha/beta
    sr = eq.pct_change().dropna()
    pr = spy.pct_change().dropna()
    ab = M.alpha_beta(sr, pr)
    print(f"alpha 年化 {ab['alpha_annual']*100:.2f}%  beta {ab['beta']:.2f}  t(alpha) {ab['t_alpha']:.2f}  n={ab['n']}")
    print(f"日收益相关 {sr.corr(pr):.3f}")

    # 仓位规模
    print("\n仓位规模对比（全期）：")
    rows = []
    for tag, over in (("fixed1", {}),
                      ("notional1x", dict(size_mode="notional", notional_frac=1.0, max_size=60)),
                      ("notional2x", dict(size_mode="notional", notional_frac=2.0, max_size=60)),
                      ("notional2.5x", dict(size_mode="notional", notional_frac=2.5, max_size=60)),
                      ("notional3x", dict(size_mode="notional", notional_frac=3.0, max_size=60)),
                      ("risk0.5%", dict(size_mode="risk", risk_frac=0.005)),
                      ("risk1%", dict(size_mode="risk", risk_frac=0.01)),
                      ("risk2%", dict(size_mode="risk", risk_frac=0.02))):
        o = run_cfg(f, cfg, bt_over=over)
        rows.append(dict(sizing=tag, **{k: o["stats"][k] for k in
                                        ("cagr", "max_dd", "sharpe", "total_return")},
                         n=o["tstats"]["n"], final=o["res"]["final"]))
        print(summarize_line(tag, o["stats"], o["tstats"]))

    # 保存
    if save:
        os.makedirs(RES, exist_ok=True)
        eq.rename("equity").to_frame().to_csv(os.path.join(RES, f"final_{name}_equity.csv"))
        out["trades"].to_csv(os.path.join(RES, f"final_{name}_trades.csv"), index=False)
        yt.to_csv(os.path.join(RES, f"final_{name}_annual.csv"), index=False)
        pd.DataFrame(rows).to_csv(os.path.join(RES, f"final_{name}_sizing.csv"), index=False)
    return dict(name=name, out=out, is_out=is_out, oos_out=oos_out, annual=yt,
                spy=spy, alpha_beta=ab, sizing=rows)


def cost_ladder(name, f=None, slip=(0.25, 0.5, 1.0, 2.0, 3.0), comm=(1.25,)):
    if f is None:
        f = R.load_features()
    cfg = FINALS[name]
    rows = []
    for c in comm:
        for s in slip:
            o = run_cfg(f, cfg, slippage=s, commission=c)
            rows.append(dict(commission=c, slippage=s, n=o["tstats"]["n"],
                             net=o["res"]["final"] - 100000,
                             total=o["stats"]["total_return"],
                             sharpe=o["stats"]["sharpe"], dd=o["stats"]["max_dd"]))
    df = pd.DataFrame(rows)
    print(df.round(4).to_string(index=False))
    df.to_csv(os.path.join(RES, f"final_{name}_cost.csv"), index=False)
    return df


if __name__ == "__main__":
    import sys
    name = sys.argv[1] if len(sys.argv) > 1 else "L_ORB60"
    f = R.load_features()
    full_eval(name, f)
    print("\n=== 成本阶梯 ===")
    cost_ladder(name, f)
