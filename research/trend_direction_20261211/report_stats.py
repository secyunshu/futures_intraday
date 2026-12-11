#!/usr/bin/env python3
"""Collect direction-switch study statistics, PIT audit and charts."""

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
CACHE = REPO.parent / ".research_cache/mnq_trend_direction_20261211"
RES = CACHE / "results"
INP = CACHE / "inputs"
V11 = REPO / "research/v11_replay"
sys.path.insert(0, str(V11))

from engine import X  # noqa: E402


def pit_audit(daily: pd.Series, weekly: pd.Series, regimes: pd.DataFrame) -> list[dict]:
    """Independently recompute a handful of regimes and compare with the saved file."""
    rng = np.random.default_rng(7)
    sessions = regimes.index
    picks = sorted(rng.choice(len(sessions), size=12, replace=False))
    checks = []
    for i in picks:
        d = sessions[i]
        prior = daily[daily.index < d]
        prev = prior.iloc[-1]
        sma200 = prior.iloc[-200:].mean()
        wprior = weekly[weekly.index < d]
        wprev = wprior.iloc[-1]
        w30 = wprior.iloc[-30:].mean()
        exp = {
            "d200": 1.0 if prev > sma200 else -1.0,
            "w30": 1.0 if wprev > w30 else -1.0,
        }
        for col, val in exp.items():
            checks.append(
                {
                    "session": str(d.date()),
                    "candidate": col,
                    "expected": val,
                    "actual": float(regimes.at[d, col]),
                    "ok": bool(val == float(regimes.at[d, col])),
                }
            )
    return checks


def regime_stats(regimes: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for col in regimes.columns:
        series = regimes[col].dropna()
        rows.append(
            {
                "candidate": col,
                "up_share_pct": float((series == 1).mean() * 100),
                "down_share_pct": float((series == -1).mean() * 100),
                "flips": int((series.diff().fillna(0) != 0).sum() - 1),
                "last_regime": float(series.iloc[-1]),
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    summary = pd.read_csv(RES / "summary.csv")
    yearly = pd.read_csv(RES / "yearly.csv")
    regimes = pd.read_csv(INP / "regimes.csv", parse_dates=["session"]).set_index("session")
    daily_mnq = pd.read_csv(INP / "mnq_daily.csv", parse_dates=["dt"]).set_index("dt").close
    weekly_mnq = pd.read_csv(INP / "mnq_weekly.csv", parse_dates=["dt"]).set_index("dt").close
    qqq_daily = pd.read_csv(INP / "qqq_daily.csv", parse_dates=["dt"]).set_index("dt").close

    checks = pit_audit(daily_mnq, weekly_mnq, regimes)
    pit_ok = all(c["ok"] for c in checks)
    print(f"PIT audit: {len(checks)} checks, all_ok={pit_ok}")

    rstats = regime_stats(regimes)
    base = summary.set_index("case").loc["baseline_long"]
    sel = summary.copy()
    sel["dd_delta"] = (sel.max_dd_pct - base.max_dd_pct).round(1)
    sel["sharpe_delta"] = (sel.sharpe - base.sharpe).round(2)
    sel["cagr_delta"] = (sel.cagr_pct - base.cagr_pct).round(2)

    # current state for the daily/weekly indicators as of the last completed session
    last = daily_mnq.index[-1]
    current = {}
    for name, series, window in (
        ("d150", daily_mnq, 150), ("d200", daily_mnq, 200),
        ("w30", weekly_mnq, 30), ("w40", weekly_mnq, 40),
        ("q200", qqq_daily, 200),
    ):
        hist = series[series.index <= last]
        if len(hist) < window:
            continue
        ref = float(hist.iloc[-window:].mean())
        px = float(hist.iloc[-1])
        current[name] = {
            "price": px, "ma": ref, "gap_pct": (px / ref - 1) * 100,
            "regime_for_next_session": 1 if px > ref else -1,
        }
    ema50 = float(daily_mnq.ewm(span=50, adjust=False).mean().iloc[-1])
    ema200 = float(daily_mnq.ewm(span=200, adjust=False).mean().iloc[-1])
    current["demac"] = {
        "ema50": ema50, "ema200": ema200, "gap_pct": (ema50 / ema200 - 1) * 100,
        "regime_for_next_session": 1 if ema50 > ema200 else -1,
    }

    stats = {
        "baseline": {k: (None if pd.isna(v) else v) for k, v in base.items()},
        "long_flat_vs_switch": {
            "best_long_flat": sel[sel["mode"] == "long_flat"].sort_values("sharpe").iloc[-1].case,
            "best_switch": sel[sel["mode"] == "switch"].sort_values("sharpe").iloc[-1].case,
            "long_flat_dd_range": [
                float(sel[sel["mode"] == "long_flat"].max_dd_pct.min()),
                float(sel[sel["mode"] == "long_flat"].max_dd_pct.max()),
            ],
            "switch_dd_range": [
                float(sel[sel["mode"] == "switch"].max_dd_pct.min()),
                float(sel[sel["mode"] == "switch"].max_dd_pct.max()),
            ],
        },
        "skipped_long_signals": int(base.entries - sel[sel["case"] == "d200_long_flat"].entries.iloc[0]),
        "pit_audit_all_ok": pit_ok,
        "pit_checks": len(checks),
        "current_state_as_of": str(last.date()),
        "current_state": current,
    }
    (RES / "stats.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False, default=float) + "\n")

    # ---------------- markdown tables ----------------
    def prow(r: pd.Series) -> str:
        return (
            f"| {r['case']} | {r['mode']} | {int(r['entries'])} | {int(r['long_entries'])}/{int(r['short_entries'])} | "
            f"{r['total_return_pct']:+.1f}% | {r['cagr_pct']:+.2f}% | {r['max_dd_pct']:.1f}% | "
            f"{r['sharpe']:.2f} | {r['calmar']:.2f} |"
        )

    lines = ["# 大趋势方向过滤结果（2020-04-27 ~ 2026-12-10，$50k，动态 3.5×）", ""]
    lines.append("| 口径 | 模式 | 笔数 | 多/空 | 总收益 | CAGR | 最大回撤 | Sharpe | Calmar |")
    lines.append("|---|---|---:|---|---:|---:|---:|---:|---:|")
    for _, r in sel.sort_values("sharpe", ascending=False).iterrows():
        lines.append(prow(r))
    lines.append("")
    yp = yearly.pivot(index="year", columns="case", values="return_pct")
    sel_cases = ["baseline_long", "d200_long_flat", "d150_long_flat", "w40_long_flat",
                 "q200_long_flat", "d200_switch"]
    lines.append("## 逐年收益")
    lines.append("| 年 | " + " | ".join(sel_cases) + " |")
    lines.append("|---|" + "---:|" * len(sel_cases))
    for year in yp.index:
        lines.append("| " + str(year) + " | " + " | ".join(
            f"{yp.loc[year, c]:+.1f}%" for c in sel_cases) + " |")
    lines.append("")
    dd = yearly.pivot(index="year", columns="case", values="max_dd_pct")
    lines.append("## 逐年最大回撤")
    lines.append("| 年 | " + " | ".join(sel_cases) + " |")
    lines.append("|---|" + "---:|" * len(sel_cases))
    for year in dd.index:
        lines.append("| " + str(year) + " | " + " | ".join(
            f"{dd.loc[year, c]:.1f}%" for c in sel_cases) + " |")
    lines.append("")
    lines.append("## 趋势状态统计")
    lines.append("| 候选 | 上行占比 | 下行占比 | 切换次数 | 最近状态 |")
    lines.append("|---|---:|---:|---:|---:|")
    for _, r in rstats.iterrows():
        lines.append(
            f"| {r.candidate} | {r.up_share_pct:.1f}% | {r.down_share_pct:.1f}% | "
            f"{int(r.flips)} | {'上行' if r.last_regime > 0 else '下行'} |"
        )
    lines.append("")
    lines.append(f"PIT 独立复核：{len(checks)} 项，{'全部通过' if pit_ok else '存在不一致'}。")
    (RES / "tables.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:12]))

    # ---------------- charts ----------------
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.0))
    ax = axes[0]
    for case, label, color, ls in (
        ("baseline_long", "long, no filter", "tab:blue", "-"),
        ("d200_long_flat", "long in up / flat in down (d200)", "tab:green", "-"),
        ("d200_switch", "long in up / short in down (d200)", "tab:red", "-"),
        ("q200_long_flat", "long in up / flat in down (QQQ 200)", "tab:orange", "--"),
    ):
        eq = pd.read_csv(RES / f"{case}_daily.csv", index_col=0, parse_dates=True).equity
        ax.plot(eq.index, eq.to_numpy(), label=label, color=color, ls=ls, lw=1.6)
    ax.set_yscale("log")
    ax.set_title("Equity, $50,000 start (log scale)")
    ax.set_ylabel("USD")
    ax.legend(fontsize=7.5, loc="upper left")
    ax.grid(alpha=0.3, which="both")

    ax = axes[1]
    show = sel.sort_values("sharpe")
    colors = ["tab:green" if m == "long_flat" else "tab:red" for m in show["mode"]]
    ax.scatter(show.max_dd_pct, show.sharpe, c=colors, s=42)
    for _, r in show.iterrows():
        ax.annotate(r["case"].replace("_long_flat", " (long/flat)").replace("_switch", " (switch)"),
                    (r.max_dd_pct, r.sharpe), fontsize=6.5, xytext=(3, 3), textcoords="offset points")
    ax.axvline(float(base.max_dd_pct), color="tab:blue", ls=":", lw=1)
    ax.axhline(float(base.sharpe), color="tab:blue", ls=":", lw=1)
    ax.set_xlabel("max drawdown %")
    ax.set_ylabel("Sharpe")
    ax.set_title("All candidates: drawdown vs Sharpe (dotted = no filter)")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(RES / "direction_filter.png", dpi=140)
    print(f"\nchart -> {RES / 'direction_filter.png'}")


if __name__ == "__main__":
    main()
