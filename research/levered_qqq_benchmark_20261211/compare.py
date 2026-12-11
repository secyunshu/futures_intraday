#!/usr/bin/env python3
"""Same-risk comparison: MNQ v1.1 vs levered passive QQQ with costs and margin rules.

Benchmarks (all $50,000, 2020-04-27 .. 2026-12-09):
  1. QQQ 1x, dividends reinvested (frozen reference equity).
  2. Actual QLD (2x daily ETF, real fees/financing/decay) buy & hold.
  3. Actual TQQQ (3x daily ETF, real fees/financing/decay) buy & hold.
  4. Simulated QQQ margin accounts at L = 2.0 / 2.5 / 3.0 / 3.5x, daily rebalanced,
     financing = approx EFFR path + 1.0% broker spread, maintenance margin 25% of
     notional with forced liquidation, no fee (margin account).
  5. Risk-matched passive: cash + w * benchmark (daily rebalanced) so that the
     mix has the SAME annualised volatility / SAME max drawdown as the strategy.
  6. Same average notional exposure: cash + w * TQQQ with 3*w = strategy's
     time-averaged notional exposure.

Outputs: summary CSV/JSON, markdown tables, equity + risk/return chart.
"""

from __future__ import annotations

import argparse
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
CACHE = REPO.parent / ".research_cache/mnq_levered_qqq_benchmark_20261211"
PARITY = REPO.parent / ".research_cache/mnq_mirror_short_20261211/parity"
MNQ_EXT = REPO.parent / ".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv"
CASH = 50_000.0
TRADING_DAYS = 252

# Approximate EFFR path (fraction) used for margin financing; broker spread +1%.
EFFR = [
    ("2020-01-01", 0.0010), ("2022-03-16", 0.0020), ("2022-05-05", 0.0080),
    ("2022-06-16", 0.0160), ("2022-07-28", 0.0240), ("2022-09-22", 0.0310),
    ("2022-11-03", 0.0380), ("2022-12-15", 0.0430), ("2023-02-02", 0.0480),
    ("2023-03-23", 0.0500), ("2023-05-04", 0.0530), ("2023-07-27", 0.0550),
    ("2023-12-14", 0.0540), ("2024-09-19", 0.0500), ("2024-11-08", 0.0470),
    ("2024-12-19", 0.0440), ("2025-06-01", 0.0420), ("2025-10-01", 0.0400),
    ("2026-01-01", 0.0380),
]
BROKER_SPREAD = 0.010


def rate_path(index: pd.DatetimeIndex, spread: float = BROKER_SPREAD) -> pd.Series:
    out = []
    for _, rate in EFFR:
        out.append(rate)
    steps = pd.Series(out, index=pd.to_datetime([d for d, _ in EFFR]))
    steps = steps.reindex(steps.index.union(index)).ffill().reindex(index)
    return steps + spread


def stats(eq: pd.Series, label: str) -> dict:
    eq = eq.dropna()
    r = eq.pct_change().dropna()
    days = max((eq.index[-1] - eq.index[0]).days, 1)
    dd = eq / eq.cummax() - 1
    vol = float(r.std() * np.sqrt(TRADING_DAYS))
    cagr = float((eq.iloc[-1] / eq.iloc[0]) ** (365.25 / days) - 1) if eq.iloc[-1] > 0 else -1.0
    return {
        "case": label,
        "start": str(eq.index[0].date()),
        "end": str(eq.index[-1].date()),
        "total_return_pct": float(eq.iloc[-1] / eq.iloc[0] - 1) * 100,
        "cagr_pct": cagr * 100,
        "max_dd_pct": float(dd.min()) * 100,
        "ann_vol_pct": vol * 100,
        "sharpe": float(r.mean() / r.std() * np.sqrt(TRADING_DAYS)) if r.std() > 0 else 0.0,
        "calmar": float(cagr / abs(dd.min())) if dd.min() < 0 else float("nan"),
        "end_equity": float(eq.iloc[-1]),
        "worst_day_pct": float(r.min()) * 100,
        "ruin": bool((eq <= 0).any()),
    }


def margin_account(
    returns: pd.Series,
    leverage: float,
    rates: pd.Series,
    *,
    fee_annual: float = 0.0,
    maintenance: float | None = 0.25,
    eq0: float = CASH,
) -> tuple[pd.Series, str | None]:
    """Daily-rebalanced constant-leverage account with financing and liquidation."""
    eq = eq0
    path: list[float] = []
    liquidated: str | None = None
    for dt, r in returns.items():
        if liquidated is not None:
            path.append(eq)
            continue
        notional = leverage * eq
        pnl = notional * float(r)
        fin = (notional - eq) * float(rates.loc[dt]) / TRADING_DAYS
        fee = notional * fee_annual / TRADING_DAYS
        eq = eq + pnl - fin - fee
        if eq <= 0:
            eq = 0.0
            liquidated = str(dt.date())
            path.append(eq)
            continue
        path.append(eq)
        if maintenance is not None and notional > 0 and eq / notional < maintenance:
            liquidated = str(dt.date())  # forced close; stays in cash afterwards
    return pd.Series(path, index=returns.index), liquidated


def mix(returns: pd.Series, w: float, eq0: float = CASH) -> pd.Series:
    """Daily-rebalanced cash + w * benchmark."""
    eq = eq0
    path = []
    for r in returns.items():
        eq *= 1.0 + w * float(r[1])
        path.append(eq)
    return pd.Series(path, index=returns.index)


def match_weight(returns: pd.Series, target: float, metric: str, lo=0.0, hi=1.0) -> float:
    """Bisection on w so the mix hits the target vol or max drawdown (both increasing in w)."""
    def value(w: float) -> float:
        s = stats(mix(returns, w), "tmp")
        return s["ann_vol_pct"] if metric == "vol" else -s["max_dd_pct"]

    target = target if metric == "vol" else -target
    if value(hi) <= target:
        return hi
    if value(lo) >= target:
        return lo
    for _ in range(80):
        mid = (lo + hi) / 2
        if value(mid) < target:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2, 3)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inputs", type=Path, default=CACHE / "inputs")
    ap.add_argument("--out", type=Path, default=CACHE / "results")
    args = ap.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    strat = pd.read_csv(PARITY / "mnq_daily.csv", index_col=0, parse_dates=True).equity
    qqq = pd.read_csv(PARITY / "qqq_daily.csv", index_col=0, parse_dates=True).equity
    sessions = strat.index
    R_qqq = qqq.pct_change().dropna()

    def load(name: str) -> pd.Series:
        px = pd.read_csv(args.inputs / name, parse_dates=["dt"]).set_index("dt").close.astype(float)
        return px.reindex(sessions).ffill().pct_change().dropna()

    R_tqqq = load("tqqq_daily.csv")
    R_qld = load("qld_daily.csv")
    R_qqq_px = load("qqq_daily.csv")
    rates = rate_path(R_qqq.index)

    # sanity: exported QQQ price return vs frozen total-return benchmark
    px_eq = CASH * (1 + R_qqq_px).cumprod()
    print(f"QQQ price-only total return (no dividends): {px_eq.iloc[-1]/CASH-1:+.2%}")
    print(f"QQQ dividend-reinvested (frozen):          {qqq.iloc[-1]/CASH-1:+.2%}")

    # strategy average notional exposure
    trades = pd.read_csv(PARITY / "mnq_trades.csv", parse_dates=["entry_dt", "exit_dt"])
    raw_close = pd.read_csv(MNQ_EXT, parse_dates=["dt"]).set_index("dt").close
    lots = pd.Series(0, index=sessions, dtype=float)
    for _, t in trades.iterrows():
        start = pd.Timestamp(t.entry_dt).normalize()
        end = (
            pd.Timestamp(t.exit_dt).normalize()
            if pd.notna(t.exit_dt)
            else sessions[-1] + pd.Timedelta(days=1)
        )
        # end-of-day position: entry day inclusive, exit day exclusive (exit fills 09:30)
        mask = (sessions >= start) & (sessions < end)
        lots.loc[mask] += float(t["size"])
    exposure = (lots * 2.0 * raw_close.reindex(sessions).ffill()) / strat
    avg_exposure = float(exposure.mean())
    max_exposure = float(exposure.max())
    pos_days = int((lots > 0).sum())

    base = [
        stats(strat, "MNQ v1.1 dynamic 3.5x/50%"),
        stats(qqq, "QQQ 1x (dividends reinvested)"),
        stats(mix(R_qld, 1.0), "QLD 2x ETF (actual)"),
        stats(mix(R_tqqq, 1.0), "TQQQ 3x ETF (actual)"),
    ]

    sims = []
    for lev in (2.0, 2.5, 3.0, 3.5):
        eq, liq = margin_account(R_qqq, lev, rates)
        s = stats(eq, f"QQQ {lev:g}x margin acct (financing+25% maint.)")
        s["liquidated"] = liq
        sims.append(s)
    # frictionless 3x daily reset = upper bound without financing/fees
    eq_free, _ = margin_account(R_qqq, 3.0, pd.Series(0.0, index=R_qqq.index),
                                fee_annual=0.0, maintenance=None)
    frictionless = stats(eq_free, "QQQ 3x daily reset, zero financing/fee (upper bound)")
    # TQQQ proxy: 3x with ETF fee 0.95%, no liquidation (ETF structure)
    eq_tq, _ = margin_account(R_qqq, 3.0, rates, fee_annual=0.0095, maintenance=None)
    proxy = stats(eq_tq, "QQQ 3x sim (3x daily + EFFR+1% + 0.95% fee)")

    strat_s = base[0]
    tqqq_r = R_tqqq
    qld_r = R_qld

    # risk-matched passive allocations
    matched = []
    for name, rets in (("TQQQ 3x", tqqq_r), ("QLD 2x", qld_r)):
        for metric, target in (("vol", strat_s["ann_vol_pct"]), ("dd", strat_s["max_dd_pct"])):
            w = match_weight(rets, target, metric)
            eq = mix(rets, w)
            s = stats(eq, f"{name} scaled to strategy {metric.upper()} (w={w:.2f})")
            s["weight"] = w
            s["match"] = metric
            matched.append(s)
    # same average notional exposure
    w_exp = avg_exposure / 3.0
    s = stats(mix(tqqq_r, w_exp), f"TQQQ scaled to strategy avg exposure (w={w_exp:.2f})")
    s["weight"] = w_exp
    s["match"] = "exposure"
    matched.append(s)

    rows = base + sims + [frictionless, proxy] + matched
    table = pd.DataFrame(rows)
    table.to_csv(out / "summary.csv", index=False)
    meta = {
        "period": [str(sessions[0].date()), str(sessions[-1].date())],
        "cash": CASH,
        "financing": "EFFR path + 1.0% broker spread (approximate)",
        "maintenance_margin": 0.25,
        "strategy_avg_exposure": avg_exposure,
        "strategy_max_exposure": max_exposure,
        "strategy_position_days": pos_days,
        "strategy_sessions": int(len(sessions)),
    }
    (out / "meta_compare.json").write_text(json.dumps(meta, indent=2) + "\n")

    # ---------------- markdown table ----------------
    def line(r: dict) -> str:
        liq = r.get("liquidated")
        liq_txt = f"强平 {liq}" if liq else ("—" if "liquidated" not in r else "未触发")
        return (
            f"| {r['case']} | {r['total_return_pct']:+.1f}% | {r['cagr_pct']:+.2f}% | "
            f"{r['max_dd_pct']:.1f}% | {r['ann_vol_pct']:.1f}% | {r['sharpe']:.2f} | {liq_txt} |"
        )

    md = ["# 同风险对照：MNQ v1.1 vs 杠杆 QQQ（2020-04-27 ~ 2026-12-09，$50k）", ""]
    md.append("| 口径 | 总收益 | CAGR | 最大回撤 | 年化波动 | Sharpe | 强平 |")
    md.append("|---|---:|---:|---:|---:|---:|---|")
    md += [line(r) for r in rows]
    md.append("")
    md.append(
        f"策略时间平均名义暴露 {avg_exposure:.2f}x、最大 {max_exposure:.2f}x、持仓日 {pos_days}/{len(sessions)}；"
        f"融资假设 EFFR+1.0%（近似路径），维持保证金 25%。"
    )
    (out / "tables.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))

    # ---------------- chart ----------------
    fig, axes = plt.subplots(1, 2, figsize=(13.5, 5.0))
    ax = axes[0]
    curves = {
        "MNQ v1.1 (dynamic 3.5x)": strat,
        "QQQ 1x": qqq,
        "QLD 2x (actual)": mix(R_qld, 1.0),
        "TQQQ 3x (actual)": mix(R_tqqq, 1.0),
    }
    w_vol = next(r["weight"] for r in matched if r["match"] == "vol" and "TQQQ" in r["case"])
    curves[f"TQQQ scaled to same vol (x{w_vol:.2f})"] = mix(R_tqqq, w_vol)
    for name, eq in curves.items():
        ax.plot(eq.index, eq.to_numpy(), label=name, lw=1.5)
    ax.set_yscale("log")
    ax.set_title("Equity, $50,000 start (log scale)")
    ax.set_ylabel("USD")
    ax.legend(fontsize=7.5, loc="upper left")
    ax.grid(alpha=0.3, which="both")

    ax = axes[1]
    ax.axvline(strat_s["ann_vol_pct"], color="tab:purple", lw=0.8, ls="--", alpha=0.6)
    picks = []
    want = [
        "MNQ v1.1 dynamic 3.5x/50%",
        "QQQ 1x (dividends reinvested)",
        "QLD 2x ETF (actual)",
        "TQQQ 3x ETF (actual)",
        "QQQ 3.5x margin acct (financing+25% maint.)",
    ]
    picks += [r for r in rows if r["case"] in want]
    picks += [r for r in matched if r["match"] == "vol"]
    picks += [r for r in matched if r["match"] == "dd" and "TQQQ" in r["case"]]
    style = {
        "MNQ v1.1 dynamic 3.5x/50%": ("tab:purple", "o", 70),
        "QQQ 1x (dividends reinvested)": ("tab:blue", "o", 45),
        "QLD 2x ETF (actual)": ("tab:red", "s", 45),
        "TQQQ 3x ETF (actual)": ("tab:red", "s", 45),
        "QQQ 3.5x margin acct (financing+25% maint.)": ("tab:blue", "x", 55),
    }
    for r in picks:
        c, m, size = style.get(r["case"], ("tab:green", "D", 45))
        ax.scatter(r["ann_vol_pct"], r["cagr_pct"], color=c, marker=m, s=size, zorder=3)
        label = {
            "MNQ v1.1 dynamic 3.5x/50%": "MNQ v1.1",
            "QQQ 1x (dividends reinvested)": "QQQ 1x",
            "QLD 2x ETF (actual)": "QLD 2x (actual)",
            "TQQQ 3x ETF (actual)": "TQQQ 3x (actual)",
            "QQQ 3.5x margin acct (financing+25% maint.)": "QQQ 3.5x margin: liquidated 2020-06",
        }.get(r["case"], r["case"][:28])
        ax.annotate(label, (r["ann_vol_pct"], r["cagr_pct"]), fontsize=7,
                    xytext=(6, 4), textcoords="offset points")
    ax.set_xlabel("annualised volatility %")
    ax.set_ylabel("CAGR %")
    ax.set_title("Risk / return; dashed line = strategy vol (same-risk budget)")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "same_risk.png", dpi=140)
    print(f"\nchart -> {out / 'same_risk.png'}")


if __name__ == "__main__":
    main()
