#!/usr/bin/env python3
"""汇总最终表格与图：最终规则（2.5x 名义）年表、SPY 总收益对比、成本阶梯、安慰剂、参数敏感性。"""
from __future__ import annotations

import json
import os

import numpy as np
import pandas as pd

import tl_bench as BENCH
import tl_engine as ENG
import tl_metrics as M
import tl_run as R

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
FIGS = os.path.join(HERE, "figs")
FULL = ("2020-04-26", "2026-12-02")
DIV = 0.013


def run_lev(f, name, lev):
    import run_final as F
    cfg = F.FINALS[name]
    df, sig = F.build_df(f, cfg)
    bt = dict(cfg["bt"])
    bt.update(dict(size_mode="notional", notional_frac=lev, max_size=80))
    r = ENG.run_backtest(df, start=FULL[0], end=FULL[1], **bt)
    eq = M.equity_daily(r["equity"])
    return dict(res=r, equity=eq, stats=M.stats(eq), tstats=M.trade_stats(r["trades"]))


def annual_compare(eq, spy_div=DIV):
    spy = BENCH.bench_series("SPY", str(eq.index[0].date()), str(eq.index[-1].date()), div=spy_div)
    yt = BENCH.yearly_table(eq, spy, div=0.0)
    return yt, spy


def main():
    f = R.load_features()
    os.makedirs(FIGS, exist_ok=True)

    # 最终策略：多头 ORB60 + 2.5x 名义
    lev = 2.5
    out = run_lev(f, "L_ORB60_REF", lev)
    eq = out["equity"]
    yt, spy = annual_compare(eq)
    print("== L_ORB60_REF @2.5x notional ==")
    print(M.fmt_stats_row("strategy", out["stats"]))
    print(M.fmt_stats_row("SPY_TR", M.stats(spy)))
    BENCH.print_annual(yt)
    yt.to_csv(os.path.join(RES, "final_L_ORB60_REF_2.5x_annual.csv"), index=False)
    eq.rename("equity").to_frame().to_csv(os.path.join(RES, "final_L_ORB60_REF_2.5x_equity.csv"))
    out["res"]["trades"].to_csv(os.path.join(RES, "final_L_ORB60_REF_2.5x_trades.csv"), index=False)

    # 全期 SPY 价格与总收益
    spy_p = BENCH.bench_series("SPY", str(eq.index[0].date()), str(eq.index[-1].date()), div=0.0)
    rows = []
    for nm, s in (("Strategy_2.5x", eq), ("SPY_TR", spy), ("SPY_price", spy_p)):
        st = M.stats(s)
        rows.append(dict(name=nm, **{k: st[k] for k in
                                     ("total_return", "cagr", "max_dd", "sharpe", "sortino", "calmar")}))
    comp = pd.DataFrame(rows)
    print("\n", comp.round(3).to_string(index=False))
    comp.to_csv(os.path.join(RES, "comparison_vs_spy.csv"), index=False)

    # alpha / beta
    sr = eq.pct_change().dropna()
    pr = spy.pct_change().dropna()
    ab = M.alpha_beta(sr, pr)
    print("\nalpha/beta vs SPY_TR:", {k: round(v, 4) if isinstance(v, float) else v for k, v in ab.items()})
    json.dump(ab, open(os.path.join(RES, "alpha_beta.json"), "w"), indent=2)

    # 组合（1x 名义）年表
    combo = run_lev(f, "COMBO", 1.0)
    ytc, spyc = annual_compare(combo["equity"])
    print("\n== COMBO @1x notional ==")
    print(M.fmt_stats_row("combo", combo["stats"]))
    BENCH.print_annual(ytc)
    ytc.to_csv(os.path.join(RES, "final_COMBO_1x_annual.csv"), index=False)

    # 安慰剂汇总
    if os.path.exists(os.path.join(RES, "placebo_day_shuffle.csv")):
        import run_final as F
        pl = pd.read_csv(os.path.join(RES, "placebo_day_shuffle.csv"))
        isr = F.run_cfg(f, F.FINALS["L_ORB60_REF"], *F.IS)
        anet = isr["res"]["final"] - 100000.0
        ash = isr["stats"]["sharpe"]
        summary = dict(actual_net=float(anet), actual_sharpe=float(ash),
                       placebo_net_mean=float(pl.net.mean()), placebo_net_p95=float(pl.net.quantile(.95)),
                       placebo_sharpe_mean=float(pl.sharpe.mean()),
                       actual_net_pct=float((pl.net < anet).mean() * 100),
                       actual_sharpe_pct=float((pl.sharpe < ash).mean() * 100),
                       n_iter=int(len(pl)))
        json.dump(summary, open(os.path.join(RES, "placebo_summary.json"), "w"), indent=2)
        print("\nplacebo:", summary)

    # ---------- 图 ----------
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Arial Unicode MS", "Heiti TC", "sans-serif"]
    plt.rcParams["axes.unicode_minus"] = False

    # fig1 净值曲线
    fig, ax = plt.subplots(figsize=(11, 5))
    ax.plot(eq.index, eq / eq.iloc[0], label="策略 (2.5x notional, intraday)", lw=1.6)
    ax.plot(spy.index, spy / spy.iloc[0], label="SPY 总收益 (含息 1.3%/年)", lw=1.2, alpha=.85)
    ax.set_yscale("log")
    ax.set_title("MNQ 日内趋势突破 vs SPY 买入持有（2020-04 ~ 2026-12，对数净值）")
    ax.legend(); ax.grid(alpha=.3)
    fig.tight_layout(); fig.savefig(os.path.join(FIGS, "equity_vs_spy.png"), dpi=150); plt.close(fig)

    # fig2 年收益
    fig, ax = plt.subplots(figsize=(9, 4.2))
    x = np.arange(len(yt))
    ax.bar(x - .2, yt["strat_ret"] * 100, .4, label="策略")
    ax.bar(x + .2, yt["spy_ret"] * 100, .4, label="SPY 总收益")
    ax.set_xticks(x); ax.set_xticklabels(yt["year"].astype(int))
    ax.axhline(0, color="k", lw=.8)
    ax.set_ylabel("年度收益 %"); ax.set_title("逐年收益对比")
    ax.legend(); ax.grid(axis="y", alpha=.3)
    fig.tight_layout(); fig.savefig(os.path.join(FIGS, "annual_returns.png"), dpi=150); plt.close(fig)

    # fig3 成本阶梯
    cost = pd.read_csv(os.path.join(RES, "final_L_ORB60_REF_cost.csv"))
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.plot(cost["slippage"], cost["net"], marker="o")
    ax.axhline(0, color="r", lw=.8, ls="--")
    ax.set_xlabel("单边滑点（指数点）"); ax.set_ylabel("6.6年净盈亏（1手，$）")
    ax.set_title("成本敏感性：滑点 vs 净盈亏（佣金 $1.25/边）")
    ax.grid(alpha=.3)
    fig.tight_layout(); fig.savefig(os.path.join(FIGS, "cost_ladder.png"), dpi=150); plt.close(fig)

    print("\nfigs saved to", FIGS)


if __name__ == "__main__":
    main()
