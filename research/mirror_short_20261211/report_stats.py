#!/usr/bin/env python3
"""Collect window/full-history comparison statistics and draw the equity chart.

Reads the study outputs produced by study.py and writes:
  results/stats.json          machine-readable summary
  results/window_table.md     markdown tables for the report
  results/equity_window.png   window equity curves (long, short, holds)
  results/equity_years.png    full-history yearly returns long vs short mirror
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/mnq_mirror_short_20261211"
RES = CACHE / "results"
sys.path.insert(0, str(HERE))

from study import CASH, K, MARGIN, MULT, load_bars, roll_adjust  # noqa: E402


def main() -> None:
    raw = load_bars(CACHE / "inputs/mnq_ext.csv")
    adj = roll_adjust(raw)
    last = float(adj.close.iloc[-1])
    last_dt = adj.index[-1]

    s = pd.read_csv(RES / "summary.csv")
    keep = [
        "window_long", "window_short", "window_long_fixed1", "window_short_fixed1",
        "window_long_fixed3", "window_short_fixed3",
        "long_hold_1u", "short_hold_1u", "long_hold_3u", "short_hold_3u",
    ]
    win = s[s.case.isin(keep)].set_index("case").loc[keep]
    full = s[s.case.isin(["full_long", "full_short", "full_long_cap3", "full_short_cap3"])].set_index("case")
    yearly = pd.read_csv(RES / "yearly_full.csv")

    # open trade mark-to-market
    t = pd.read_csv(RES / "window_short_trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    open_t = t[t.exit_dt.isna()]
    win_end_price = float(adj.at["2026-12-10 16:00:00", "close"])
    open_mtm = float(((K - open_t.entry) - last).sum() * MULT * open_t["size"].iloc[0]) if len(open_t) else 0.0
    open_mtm_winend = float(((K - open_t.entry) - win_end_price).sum() * MULT * open_t["size"].iloc[0]) if len(open_t) else 0.0

    # beta / correlation against the instrument itself
    def beta_block(case: str) -> dict[str, float]:
        eq = pd.read_csv(RES / f"{case}_daily.csv", index_col=0, parse_dates=True).equity
        r = eq.pct_change().dropna()
        rth = adj.between_time("09:45", "16:00")
        m = rth.groupby(rth.index.normalize()).close.last().pct_change().reindex(r.index)
        both = pd.concat([r.rename("s"), m.rename("m")], axis=1).dropna()
        beta = float(np.polyfit(both.m, both.s, 1)[0]) if len(both) > 5 else float("nan")
        return {
            "n_days": int(len(both)),
            "corr": float(both.s.corr(both.m)),
            "beta": beta,
            "ann_alpha_pct": float((both.s.mean() - beta * both.m.mean()) * 252 * 100),
        }

    betas = {c: beta_block(c) for c in ("window_long", "window_short", "full_long", "full_short")}

    # exposure stats for the two window legs
    def exposure(case: str) -> dict[str, float]:
        eq = pd.read_csv(RES / f"{case}_daily.csv", index_col=0, parse_dates=True).equity
        t2 = pd.read_csv(RES / f"{case}_trades.csv", parse_dates=["entry_dt", "exit_dt"])
        sessions = len(eq) - 1
        # count session-days with an open position from trade pairs
        days = set()
        for _, row in t2.iterrows():
            start = pd.Timestamp(row.entry_dt).normalize()
            end = pd.Timestamp(row.exit_dt).normalize() if pd.notna(row.exit_dt) else last_dt.normalize()
            days.update(pd.date_range(start, end, freq="B").normalize())
        return {
            "sessions": sessions,
            "position_days": len(days),
            "exposure_pct": len(days) / sessions * 100 if sessions else float("nan"),
        }

    exposure_stats = {c: exposure(c) for c in ("window_long", "window_short")}

    market_ret = float(adj.at["2026-12-10 16:00:00", "close"] / adj.at["2026-10-01 09:45:00", "open"] - 1)
    stats = {
        "window": {
            "start": "2026-10-01 09:30 ET",
            "end": "2026-12-10 16:00 ET",
            "sessions": int(len(pd.read_csv(RES / "window_long_daily.csv")) - 1),
            "mnq_adjusted_return_pct": market_ret * 100,
        },
        "params": {"cash": CASH, "mult": MULT, "commission_per_side": 1.25, "slippage": 0.25,
                   "margin": MARGIN, "K": K, "leverage": 3.5, "margin_budget": 0.5},
        "window_cases": {
            c: {k: (None if pd.isna(v) else v) for k, v in win.loc[c].items()} for c in keep
        },
        "full_cases": {c: {k: (None if pd.isna(v) else v) for k, v in full.loc[c].items()} for c in full.index},
        "open_trade_mtm": {"entry": float((K - open_t.entry).iloc[0]) if len(open_t) else None,
                           "lots": int(open_t["size"].iloc[0]) if len(open_t) else 0,
                           "window_end_price": win_end_price,
                           "mtm_usd_at_window_end": open_mtm_winend,
                           "last_bar": str(last_dt), "last_price": last,
                           "mtm_usd_latest_bar": open_mtm},
        "beta": betas,
        "exposure": exposure_stats,
    }
    (RES / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False, default=float) + "\n")

    # ---------------- markdown tables ----------------
    def row(name: str, r: pd.Series, fmt: str = "dyn") -> str:
        return (
            f"| {name} | {r.get('entries', float('nan')):.0f} | "
            f"{r.get('return_pct', float('nan')) * 100:+.2f}% | "
            f"{r.get('max_daily_dd_pct', float('nan')) * 100:.2f}% | "
            f"{r.get('sharpe', float('nan')):.2f} | "
            f"{r.get('win_rate', float('nan')) * 100:.1f}% | "
            f"{r.get('realized_net', float('nan')):,.0f} |"
        )

    lines = []
    lines.append(f"# 窗口对照（2026-10-01 09:30 → 2026-12-10 16:00 ET，MNQ 复权 {market_ret*100:+.2f}%）\n")
    lines.append("| 口径 | 开仓数 | 收益 | 日末最大回撤 | Sharpe | 胜率 | 已实现净额 $ |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    lines.append(row("多头 动态§6", win.loc["window_long"]))
    lines.append(row("空头镜像 动态§6", win.loc["window_short"]))
    lines.append(row("多头 固定1手", win.loc["window_long_fixed1"]))
    lines.append(row("空头镜像 固定1手", win.loc["window_short_fixed1"]))
    lines.append(row("多头 固定3手", win.loc["window_long_fixed3"]))
    lines.append(row("空头镜像 固定3手", win.loc["window_short_fixed3"]))
    for nm, key in (("做空持有1手", "short_hold_1u"), ("做多持有1手", "long_hold_1u"),
                    ("做空持有3手", "short_hold_3u"), ("做多持有3手", "long_hold_3u")):
        r = win.loc[key]
        lines.append(f"| {nm} | 1 | {r['return_pct']*100:+.2f}% | {r['max_daily_dd_pct']*100:.2f}% | — | — | {r['pnl_usd']:,.0f} |")
    lines.append("")
    lines.append(
        f"未平仓：{stats['open_trade_mtm']['lots']} 手空单，窗口截止（2026-12-10 收盘 {win_end_price}）浮动 "
        f"{open_mtm_winend:+,.0f} 美元；最新 bar（{last_dt}，{last}）浮动 {open_mtm:+,.0f} 美元。"
    )
    lines.append("")
    lines.append("## 全历史（2020-04-27 → 2026-12-10）\n")
    lines.append("| 口径 | 开仓数 | 累计收益 | 日末最大回撤 | Sharpe | 胜率 | 期末权益 $ |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|")
    for nm, key in (("多头 动态§6", "full_long"), ("空头镜像 动态§6", "full_short"),
                    ("多头 上限3手", "full_long_cap3"), ("空头镜像 上限3手", "full_short_cap3")):
        r = full.loc[key]
        lines.append(f"| {nm} | {r['entries']:.0f} | {r['return_pct']*100:+.1f}% | {r['max_daily_dd_pct']*100:.1f}% | "
                     f"{r['sharpe']:.2f} | {r['win_rate']*100:.1f}% | {r['ending_equity']:,.0f} |")
    lines.append("")
    piv = yearly.pivot(index="period", columns="case", values="return")
    lines.append("| 年度 | 多头 动态 | 空头镜像 动态 | 多头 上限3手 | 空头镜像 上限3手 |")
    lines.append("|---|---:|---:|---:|---:|")
    for period in piv.index:
        lines.append(
            f"| {period} | {piv.loc[period,'full_long']*100:+.1f}% | {piv.loc[period,'full_short']*100:+.1f}% | "
            f"{piv.loc[period,'full_long_cap3']*100:+.1f}% | {piv.loc[period,'full_short_cap3']*100:+.1f}% |"
        )
    lines.append("")
    lines.append("## 方向暴露诊断\n")
    lines.append("| 口径 | 样本日 | 与 MNQ 日收益相关 | Beta | 年化 Alpha | 持仓日占比 |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for name, key in (("窗口 多头", "window_long"), ("窗口 空头镜像", "window_short"),
                      ("全期 多头", "full_long"), ("全期 空头镜像", "full_short")):
        b = betas[key]
        expo = exposure_stats.get(key)
        expo_txt = f"{expo['exposure_pct']:.0f}%" if expo else "—"
        lines.append(f"| {name} | {b['n_days']} | {b['corr']:.3f} | {b['beta']:.2f} | {b['ann_alpha_pct']:+.1f}% | {expo_txt} |")
    (RES / "window_table.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))

    # ---------------- charts ----------------
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    ax = axes[0]
    for case, label, color, ls in (
        ("window_long", "long (standard v1.1)", "tab:blue", "-"),
        ("window_short", "short mirror", "tab:red", "-"),
    ):
        eq = pd.read_csv(RES / f"{case}_daily.csv", index_col=0, parse_dates=True).equity
        ax.plot(eq.index, eq.to_numpy(), label=label, color=color, ls=ls, lw=1.6)
    ax.axhline(CASH, color="grey", lw=0.8, ls=":")
    ax.set_title("Window daily equity ($50,000 start)")
    ax.set_ylabel("USD")
    ax.legend(loc="lower left", fontsize=8)
    ax.grid(alpha=0.3)
    ax = axes[1]
    yl = yearly.pivot(index="period", columns="case", values="return").drop(index="Full")
    x = np.arange(len(yl))
    ax.bar(x - 0.2, yl["full_long"] * 100, width=0.4, label="long", color="tab:blue")
    ax.bar(x + 0.2, yl["full_short"] * 100, width=0.4, label="short mirror", color="tab:red")
    ax.set_xticks(x, yl.index)
    ax.axhline(0, color="black", lw=0.8)
    ax.set_title("Full history yearly return: long vs short mirror")
    ax.set_ylabel("%")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3, axis="y")
    fig.tight_layout()
    fig.savefig(RES / "equity_window.png", dpi=140)
    print(f"\nchart -> {RES / 'equity_window.png'}")


if __name__ == "__main__":
    main()
