#!/usr/bin/env python3
"""Pre-2020 out-of-sample check of the v1.1 trend-direction gate (2026-12-11).

The direction study (research/trend_direction_20261211) starts 2020-04-27 because
that is where the MNQ 15m archive starts.  Before that the archive holds NQ
2019-01..2020-04 (E-mini continuous, same Nasdaq-100 index points).  This script
runs the unchanged frozen v1.1 rules on that slice with MNQ contract economics
($2/pt), the same convention as docs/trend_lab/PRE2020_OVERNIGHT_REVIEW.md.

Data boundaries
---------------
* d200 needs 200 prior daily closes.  The local daily series starts 2019-01-02,
  so SMA200 is only defined from 2019-10-10; a d200 gate cannot cover 2019.
  The full-coverage proxy is q200 (QQQ daily, available from 2016).
* Eligibility is rebuilt from the bars: NYSE sessions carrying all 26 regular
  session bars.  No roll-session exclusion is applied (the 2019 NQ continuous
  series shows ~0.00% overnight gaps at the four quarterly roll Mondays).
* NQ is E-mini; MNQ only listed 2019-05.  Using NQ price + MNQ $2/pt economics
  tests the signal/account layer, not the CME contract's liquidity.

Outputs (git-ignored cache):
  .research_cache/pre2020_direction_20261211/results/{summary,yearly,meta}.csv/json
  .research_cache/pre2020_direction_20261211/results/<case>_{trades,daily}.csv
  research/pre2020_direction_20261211/fig/pre2020_direction.png
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import backtrader as bt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/pre2020_direction_20261211"
V11 = REPO / "research/v11_replay"
MIRROR = REPO / "research/mirror_short_20261211"
DIRECTION = REPO / "research/trend_direction_20261211"

sys.path.insert(0, str(V11))
sys.path.insert(0, str(MIRROR))
sys.path.insert(0, str(DIRECTION))

import study  # noqa: E402
from engine import CASH, COMMISSION, FIELDS, MULT, X, new_broker  # noqa: E402
from run_direction import Dual, DirFeed, daily_equity  # noqa: E402

DATA = REPO / "data/nq_15m_2019_2020.csv"
QQQ = REPO.parent / ".research_cache/mnq_trend_direction_20261211/inputs/qqq_daily.csv"
SLIP = 0.25
MARGIN = 5540
END = "2020-04-24 16:00:00"
WINDOWS = {
    "2019": ("2019-01-02", "2019-12-31 23:59:59"),
    "2019q4": ("2019-10-09", "2019-12-31 23:59:59"),
    "pre2020": ("2019-01-02", END),
}


def load_nq() -> pd.DataFrame:
    bars = (
        pd.read_csv(DATA, parse_dates=["dt"])
        .set_index("dt")[FIELDS]
        .astype(float)
        .sort_index()
    )
    return bars[bars.index <= pd.Timestamp(END)]


def eligible_sessions(bars: pd.DataFrame) -> list[pd.Timestamp]:
    rth = bars.between_time("09:45", "16:00")
    counts = rth.groupby(rth.index.normalize()).size()
    nyse = set(X.sessions)
    return sorted(d for d in counts.index if counts[d] == 26 and d in nyse)


def signals_for(bars: pd.DataFrame, days: list[pd.Timestamp]) -> pd.DataFrame:
    """Run the frozen v1.1 signal rules with eligibility restricted to `days`.

    study.signals_ext reads its eligibility from the 2020-04+ audit flags, so the
    two audit files are substituted for this call only.  Everything else (ATR,
    ORB, 78-bar structure stop, next-session exit) is untouched.
    """
    real = pd.read_csv

    def patched(path: Path, *args: object, **kwargs: object) -> pd.DataFrame:
        p = str(path)
        if p.endswith("trading_day_flags.csv"):
            return pd.DataFrame(
                {
                    "day": pd.to_datetime(days),
                    "is_nyse_session": True,
                    "full_26_bars": True,
                }
            )
        if p.endswith("roll_dates.csv"):
            return pd.DataFrame({"roll_session": pd.to_datetime([])})
        return real(path, *args, **kwargs)  # type: ignore[arg-type]

    pd.read_csv = patched  # type: ignore[assignment]
    try:
        return study.signals_ext(bars, ())
    finally:
        pd.read_csv = real  # type: ignore[assignment]


def build_feed(sig: pd.DataFrame) -> pd.DataFrame:
    df = sig[["open", "high", "low", "close", "volume"]].copy()
    df["lsig"] = sig.sleeve.astype(float)
    df["lstop"] = sig.stop.astype(float)
    df["ssig"] = 0.0
    df["sstop"] = 0.0
    df["regime"] = 0.0
    df["bn"] = sig.bn.astype(float)
    df["session"] = sig.session.astype(float)
    return df


def pit_regime(daily: pd.Series, window: int, sessions: pd.DatetimeIndex) -> pd.Series:
    """Sign of prior close minus prior SMA, using only rows strictly before D."""
    out: dict[pd.Timestamp, float] = {}
    for d in sessions:
        prior = daily[daily.index < d]
        if len(prior) >= window:
            out[d] = 1.0 if prior.iloc[-1] > prior.iloc[-window:].mean() else -1.0
        else:
            out[d] = 0.0
    return pd.Series(out, dtype=float)


def run_case(
    df: pd.DataFrame, regime: pd.Series, raw_close: pd.Series, name: str, out: Path
) -> tuple[dict[str, float], pd.DataFrame, pd.Series]:
    data = df.copy()
    data["regime"] = regime.reindex(data.index.normalize()).fillna(0.0).to_numpy()
    core = new_broker()
    core.adddata(DirFeed(dataname=data))
    core.addstrategy(
        Dual, raw_close=raw_close.reindex(data.index), cap=None, margin=MARGIN, mode="long_flat"
    )
    core.broker.setcash(CASH)
    core.broker.setcommission(
        commission=COMMISSION, mult=MULT, margin=MARGIN, commtype=bt.CommInfoBase.COMM_FIXED
    )
    core.broker.set_slippage_fixed(SLIP)
    strat = core.run()[0]
    marks = pd.DataFrame(strat.equity, columns=["dt", "value", "pos"]).set_index("dt")
    cols = [
        "signal_dt",
        "entry_dt",
        "exit_dt",
        "side",
        "sleeve",
        "size",
        "entry",
        "exit",
        "stop",
        "reason",
        "net",
    ]
    trades = pd.DataFrame(strat.trades, columns=cols)
    daily = daily_equity(marks)
    ret = daily.pct_change()
    dd = (daily / daily.cummax() - 1).min()
    days = (daily.index[-1] - daily.index[0]).days
    row = {
        "case": name,
        "entries": float(len(trades)),
        "ret_pct": float(100 * (daily.iloc[-1] / CASH - 1)),
        "cagr_pct": float(100 * ((daily.iloc[-1] / CASH) ** (365.25 / days) - 1)),
        "max_dd_pct": float(100 * dd),
        "sharpe": float(ret.mean() / ret.std() * np.sqrt(252)),
        "win_rate": float(100 * (trades.net > 0).mean()) if len(trades) else float("nan"),
        "avg_trade": float(trades.net.mean()) if len(trades) else float("nan"),
        "worst_trade": float(trades.net.min()) if len(trades) else float("nan"),
        "max_lots": int(trades["size"].max()) if len(trades) else 0,
    }
    out.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out / f"{name}_trades.csv", index=False)
    daily.to_csv(out / f"{name}_daily.csv", header=["equity"])
    return row, trades, daily


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=CACHE / "results")
    ap.add_argument("--no-fig", action="store_true")
    args = ap.parse_args()
    out = args.out

    bars = load_nq()
    days = eligible_sessions(bars)
    sig = signals_for(bars, days)
    df = build_feed(sig)
    print(f"bars {len(df)}  {df.index[0]} .. {df.index[-1]}  eligible {len(days)}")

    rth = bars.between_time("09:45", "16:00")
    nq_daily = rth.groupby(rth.index.normalize()).close.last()
    qqq = pd.read_csv(QQQ, parse_dates=["dt"]).set_index("dt").close.astype(float).sort_index()
    sessions = pd.DatetimeIndex(sorted(set(df.index.normalize())))
    q200 = pit_regime(qqq, 200, sessions)
    d200 = pit_regime(nq_daily, 200, sessions)
    computable = float((d200 != 0).mean())
    first_d200 = d200[d200 != 0].index[0]
    print(f"d200 computable share {computable:.3f}  first valid {first_d200.date()}")

    regimes = {
        "baseline": pd.Series(1.0, index=sessions),
        "q200": q200,
        "d200": d200,
    }
    rows: list[dict[str, float]] = []
    dailies: dict[str, pd.Series] = {}
    for window, (start, end) in WINDOWS.items():
        sub = df[(df.index >= start) & (df.index <= end)]
        for key, regime in regimes.items():
            name = f"{key}_{window}"
            row, _, daily = run_case(sub, regime, bars.close, name, out)
            rows.append(row)
            dailies[name] = daily
            print(
                f"{name:18s} {int(row['entries']):3d} trades  ret {row['ret_pct']:+7.1f}%  "
                f"CAGR {row['cagr_pct']:+6.1f}%  DD {row['max_dd_pct']:6.1f}%  "
                f"Sharpe {row['sharpe']:5.2f}"
            )

    summary = pd.DataFrame(rows)
    out.mkdir(parents=True, exist_ok=True)
    summary.to_csv(out / "summary.csv", index=False)

    yearly_rows = []
    for name in ("baseline_pre2020", "q200_pre2020", "d200_pre2020"):
        daily = dailies[name]
        years = pd.DatetimeIndex(daily.index)
        prior = float(daily.iloc[0])
        for year, values in daily.iloc[1:].groupby(years[1:].year):
            yearly_rows.append(
                {
                    "case": name,
                    "year": int(year),
                    "ret_pct": float(100 * (values.iloc[-1] / prior - 1)),
                }
            )
            prior = float(values.iloc[-1])
    pd.DataFrame(yearly_rows).to_csv(out / "yearly.csv", index=False)

    meta = {
        "data": str(DATA),
        "start": str(df.index[0]),
        "end": str(df.index[-1]),
        "eligible_sessions": len(days),
        "costs": {"commission_per_side": COMMISSION, "slippage": SLIP, "margin": MARGIN},
        "sizing": {"leverage": 3.5, "margin_budget": 0.5, "cap": None},
        "contract": "NQ prices with MNQ 2 USD/pt economics",
        "d200_computable_share": computable,
        "d200_first_valid": str(first_d200.date()),
        "q200_source": str(QQQ),
        "pit_rule": "regime for session D uses only rows with date < D",
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")

    if not args.no_fig:
        make_fig(dailies, out)
    print(f"summary -> {out / 'summary.csv'}")


def make_fig(dailies: dict[str, pd.Series], out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    for key, label, color in (
        ("baseline_pre2020", "v1.1 baseline (no gate)", "tab:blue"),
        ("q200_pre2020", "q200 gate: long / flat", "tab:green"),
        ("d200_pre2020", "d200 gate (from 2019-10-10)", "tab:orange"),
    ):
        daily = dailies[key]
        axes[0].plot(daily.index, daily.to_numpy() / CASH, label=label, color=color, lw=1.2)
    axes[0].set_yscale("log")
    axes[0].set_title("Pre-2020 OOS equity, $50,000 start (log)")
    axes[0].set_ylabel("multiple of cash")
    axes[0].legend(fontsize=7.5)
    axes[0].grid(alpha=0.3, which="both")

    names = ["baseline_pre2020", "q200_pre2020", "d200_pre2020"]
    labels = ["baseline", "q200", "d200"]
    dd = [float((dailies[n] / dailies[n].cummax() - 1).min() * 100) for n in names]
    axes[1].bar(labels, dd, color=["tab:blue", "tab:green", "tab:orange"])
    axes[1].set_title("Max drawdown, pre-2020 OOS")
    axes[1].set_ylabel("%")
    axes[1].axhline(0, color="black", lw=0.8)
    axes[1].grid(alpha=0.3, axis="y")

    fig.tight_layout()
    (HERE / "fig").mkdir(parents=True, exist_ok=True)
    fig.savefig(HERE / "fig/pre2020_direction.png", dpi=140)
    print(f"chart -> {HERE / 'fig/pre2020_direction.png'}")


if __name__ == "__main__":
    main()
