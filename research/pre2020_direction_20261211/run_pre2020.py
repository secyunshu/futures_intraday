#!/usr/bin/env python3
"""Pre-2020 check of the v1.1 trend gate -- v2 (2026-12-11).

Fixes vs v1:
  * data gate now matches the project convention and the published 2019 OOS
    (DROP zero-volume blank bars, keep 26-bar XNYS sessions, exclude the 5 roll
    windows +/-1 day -> 313 eligible sessions, same as OOS_2019_REVIEW);
  * two margin conventions: frozen scenario $5,540/contract (same code path as
    the standard, but ~1.1-1.9x notional at 2019 prices) and a risk-matched
    $1,800/contract (10.65% of notional at ~8,450 index points) that restores
    the deployed ~3.2-3.4x notional exposure;
  * self-check that the eligibility monkey-patch reproduces the frozen signal
    rules on 2020+ data;
  * roll-gap evidence, 2019 attribution, and reconciliation with the published
    2019 OOS are written out instead of asserted in prose.

Runs: 3 gates x 3 windows x 2 margin conventions.
"""

from __future__ import annotations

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
from engine import AUD, CASH, COMMISSION, FIELDS, MULT, X, new_broker  # noqa: E402
from run_direction import Dual, DirFeed, daily_equity  # noqa: E402
from study import load_bars, roll_adjust  # noqa: E402

DATA = REPO / "data/nq_15m_2019_2020.csv"
MNQ_EXT = REPO.parent / ".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv"
QQQ_CACHE = REPO.parent / ".research_cache/mnq_trend_direction_20261211/inputs/qqq_daily.csv"
SLIP = 0.25
MARGINS = {"frozen5540": 5540, "risk1800": 1800}
ROLL_DAYS = ["2019-03-07", "2019-06-06", "2019-09-05", "2019-12-05", "2020-03-05"]
WINDOWS = {
    "2019": ("2019-01-02", "2019-12-31 23:59:59"),
    "2019q4": ("2019-10-09", "2019-12-31 23:59:59"),
    "pre2020": ("2019-01-02", "2020-04-24 16:00:00"),
}
PUBLISHED_OOS = {  # docs/trend_lab/OOS_2019_REVIEW.md (v1.1 overnight, 1 lot / $100k)
    "trades": 153, "net_usd": 306, "ret_pct": 0.47, "max_dd_pct": -2.38, "sharpe": 0.25,
}


def load_nq() -> pd.DataFrame:
    bars = pd.read_csv(DATA, parse_dates=["dt"]).set_index("dt")[FIELDS].astype(float).sort_index()
    bars = bars[bars.index <= pd.Timestamp("2020-04-24 16:00")]
    blank = (bars.volume == 0) & (bars.high == bars.low) & (bars.open == bars.close)
    return bars[~blank]


def roll_exclusions() -> set[pd.Timestamp]:
    out: set[pd.Timestamp] = set()
    for d in ROLL_DAYS:
        r = pd.Timestamp(d)
        out.update({r + pd.Timedelta(days=k) for k in (-1, 0, 1)})
    return out


def eligible_sessions(bars: pd.DataFrame) -> list[pd.Timestamp]:
    rth = bars.between_time("09:45", "16:00")
    counts = rth.groupby(rth.index.normalize()).size()
    nyse = set(X.sessions)
    excluded = roll_exclusions()
    return sorted(d for d in counts.index if counts[d] == 26 and d in nyse and d not in excluded)


def signals_for(bars: pd.DataFrame, days: list[pd.Timestamp]) -> pd.DataFrame:
    real = pd.read_csv

    def patched(path, *args, **kwargs):
        p = str(path)
        if p.endswith("trading_day_flags.csv"):
            return pd.DataFrame({"day": pd.to_datetime(days), "is_nyse_session": True, "full_26_bars": True})
        if p.endswith("roll_dates.csv"):
            return pd.DataFrame({"roll_session": pd.to_datetime([])})
        return real(path, *args, **kwargs)

    pd.read_csv = patched  # type: ignore[assignment]
    try:
        return study.signals_ext(bars, ())
    finally:
        pd.read_csv = real  # type: ignore[assignment]


def selfcheck_patch(adj: pd.DataFrame) -> dict:
    """The patched eligibility must reproduce the frozen signal rules on 2020+ data."""
    flags = pd.read_csv(AUD / "trading_day_flags.csv")
    rolls = pd.read_csv(AUD / "roll_dates.csv")
    elig = set(pd.to_datetime(flags.loc[flags.is_nyse_session & flags.full_26_bars, "day"]))
    elig -= set(pd.to_datetime(rolls.roll_session))
    elig.update(pd.to_datetime(["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]))
    days = sorted(d for d in elig if d in set(pd.DatetimeIndex(adj.index).normalize()))
    patched = signals_for(adj, days)
    frozen = study.signals_ext(adj, ("2026-12-10",))
    same = (
        patched.sleeve.equals(frozen.sleeve)
        and np.allclose(patched.stop.to_numpy(), frozen.stop.to_numpy(), atol=1e-9)
        and patched.bn.equals(frozen.bn)
    )
    return {"ok": bool(same), "sessions": len(days), "signals": int((patched.sleeve != 0).sum())}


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
    out = {}
    for d in sessions:
        prior = daily[daily.index < d]
        out[d] = 0.0 if len(prior) < window else (1.0 if prior.iloc[-1] > prior.iloc[-window:].mean() else -1.0)
    return pd.Series(out, dtype=float)


def run_case(df, regime, raw_close, name, margin, out):
    data = df.copy()
    data["regime"] = regime.reindex(data.index.normalize()).fillna(0.0).to_numpy()
    core = new_broker()
    core.adddata(DirFeed(dataname=data))
    core.addstrategy(Dual, raw_close=raw_close.reindex(data.index), cap=None, margin=margin, mode="long_flat")
    core.broker.setcash(CASH)
    core.broker.setcommission(commission=COMMISSION, mult=MULT, margin=margin, commtype=bt.CommInfoBase.COMM_FIXED)
    core.broker.set_slippage_fixed(SLIP)
    strat = core.run()[0]
    marks = pd.DataFrame(strat.equity, columns=["dt", "value", "pos"]).set_index("dt")
    cols = ["signal_dt", "entry_dt", "exit_dt", "side", "sleeve", "size", "entry", "exit", "stop", "reason", "net"]
    trades = pd.DataFrame(strat.trades, columns=cols)
    daily = daily_equity(marks)
    ret = daily.pct_change()
    dd = (daily / daily.cummax() - 1).min()
    days = (daily.index[-1] - daily.index[0]).days
    notional = (trades["size"] * MULT * trades["entry"] / CASH) if len(trades) else pd.Series(dtype=float)
    row = {
        "case": name,
        "margin": margin,
        "entries": float(len(trades)),
        "ret_pct": float(100 * (daily.iloc[-1] / CASH - 1)),
        "cagr_pct": float(100 * ((daily.iloc[-1] / CASH) ** (365.25 / days) - 1)),
        "max_dd_pct": float(100 * dd),
        "sharpe": float(ret.mean() / ret.std() * np.sqrt(252)),
        "win_rate": float(100 * (trades.net > 0).mean()) if len(trades) else float("nan"),
        "avg_trade": float(trades.net.mean()) if len(trades) else float("nan"),
        "worst_trade": float(trades.net.min()) if len(trades) else float("nan"),
        "max_lots": int(trades["size"].max()) if len(trades) else 0,
        "median_notional_x": float(notional.median()) if len(notional) else float("nan"),
        "max_notional_x": float(notional.max()) if len(notional) else float("nan"),
    }
    out.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out / f"{name}_trades.csv", index=False)
    daily.to_csv(out / f"{name}_daily.csv", header=["equity"])
    return row, trades, daily


def roll_gaps(nq_daily: pd.Series) -> pd.DataFrame:
    """Raw overnight gap and QQQ-proxy excess gap at both roll-date conventions."""
    rows = []
    try:
        sys.path.insert(0, str(REPO / "data"))
        from futu_app import history

        res = history("US.QQQ", "day", begin="2018-12-01", end="2020-05-01", page=900, max_pages=4, rehab=1)
        qb = pd.DataFrame(res["bars"])
        qb["dt"] = pd.to_datetime(qb["time"])
        qb = qb.set_index("dt").sort_index()
        qb = qb[qb.index <= pd.Timestamp("2020-04-24")]
        qopen, qclose = qb["open_price"].astype(float), qb["close_price"].astype(float)
    except Exception:
        qopen = qclose = None
    bars = pd.read_csv(DATA, parse_dates=["dt"]).set_index("dt").sort_index()
    bars = bars[bars.index <= pd.Timestamp("2020-04-24 16:00")]
    rth = bars.between_time("09:45", "16:00")
    dopen, dclose = rth.groupby(rth.index.normalize()).open.first(), rth.groupby(rth.index.normalize()).close.last()
    dates = [("roll-window", pd.Timestamp(x)) for x in ROLL_DAYS] + [
        ("roll-Monday", pd.Timestamp(x) - pd.Timedelta(days=4))
        for x in ["2019-03-15", "2019-06-21", "2019-09-20", "2019-12-20"]
    ]
    for kind, d in dates:
        prior = dclose[dclose.index < d]
        if len(prior) == 0 or d not in dopen.index:
            continue
        gap = (float(dopen.loc[d]) / float(prior.iloc[-1]) - 1) * 100
        excess = np.nan
        if qopen is not None:
            qp = qclose[qclose.index < d]
            if len(qp) and d in qopen.index:
                qgap = (float(qopen.loc[d]) / float(qp.iloc[-1]) - 1) * 100
                excess = gap - qgap
        rows.append({"kind": kind, "date": str(d.date()), "nq_overnight_gap_pct": round(gap, 3),
                     "qqq_overnight_gap_pct": round(gap - excess, 3) if np.isfinite(excess) else np.nan,
                     "excess_pp": round(excess, 3) if np.isfinite(excess) else np.nan})
    return pd.DataFrame(rows)


def main() -> None:
    out = CACHE / "results"
    out.mkdir(parents=True, exist_ok=True)
    bars = load_nq()
    days = eligible_sessions(bars)
    sig = signals_for(bars, days)
    df = build_feed(sig)
    rth = bars.between_time("09:45", "16:00")
    nq_daily = rth.groupby(rth.index.normalize()).close.last()
    qqq = pd.read_csv(QQQ_CACHE, parse_dates=["dt"]).set_index("dt").close.astype(float).sort_index()
    sessions = pd.DatetimeIndex(sorted(set(df.index.normalize())))
    gates = {
        "baseline": pd.Series(1.0, index=sessions),
        "q200": pit_regime(qqq, 200, sessions),
        "d200": pit_regime(nq_daily, 200, sessions),
    }
    d200_first = gates["d200"][gates["d200"] != 0].index.min()
    print(f"bars {len(df)} | eligible sessions {len(days)} | d200 first valid {d200_first.date()}")

    rows, dailies = [], {}
    for margin_name, margin in MARGINS.items():
        for window, (start, end) in WINDOWS.items():
            sub = df[(df.index >= start) & (df.index <= end)]
            for gate, regime in gates.items():
                name = f"{gate}_{window}_{margin_name}"
                row, trades, daily = run_case(sub, regime, bars.close, name, margin, out)
                rows.append(row)
                dailies[name] = daily
                print(f"{name:34s} {int(row['entries']):3d} trades  ret {row['ret_pct']:+7.1f}%  "
                      f"DD {row['max_dd_pct']:6.1f}%  Sharpe {row['sharpe']:5.2f}  "
                      f"lots<= {row['max_lots']:2d}  notional x{row['median_notional_x']:.2f}")
    summary = pd.DataFrame(rows)
    summary.to_csv(out / "summary.csv", index=False)

    yearly = []
    for name, daily in dailies.items():
        if not name.endswith("_pre2020_frozen5540") and not name.endswith("_pre2020_risk1800"):
            continue
        years = pd.DatetimeIndex(daily.index)
        prior = float(daily.iloc[0])
        for year, values in daily.iloc[1:].groupby(years[1:].year):
            yearly.append({"case": name, "year": int(year), "ret_pct": float(100 * (values.iloc[-1] / prior - 1))})
            prior = float(values.iloc[-1])
    pd.DataFrame(yearly).to_csv(out / "yearly.csv", index=False)

    # attribution: what was filtered out in 2019 (frozen-margin run)
    base = pd.read_csv(out / "baseline_pre2020_frozen5540_trades.csv", parse_dates=["entry_dt"])
    q2 = pd.read_csv(out / "q200_pre2020_frozen5540_trades.csv", parse_dates=["entry_dt"])
    skipped = base[~base.entry_dt.isin(set(q2.entry_dt))]
    q_sessions = pd.DatetimeIndex(sorted(days))
    q200_2019 = gates["q200"].reindex(q_sessions)
    q200_2019 = q200_2019[q200_2019.index.year == 2019]
    down_2019 = q200_2019[q200_2019 == -1]
    skipped_2019 = skipped[skipped.entry_dt.dt.year == 2019]
    attribution = {
        "baseline_trades_2019": int((base.entry_dt.dt.year == 2019).sum()),
        "skipped_trades_2019": int(len(skipped_2019)),
        "skipped_net_2019_usd": float(skipped_2019.net.sum()),
        "skipped_by_month_2019": {int(k): int(v) for k, v in skipped_2019.entry_dt.dt.month.value_counts().sort_index().items()},
        "q200_down_sessions_2019_by_month": {int(k.month): int(v) for k, v in down_2019.groupby(down_2019.index.to_period("M")).size().items()},
        "q200_down_sessions_2019": int(len(down_2019)),
        "eligible_sessions_2019": int(len(q200_2019)),
        "q200_up_share_2019_pct": float(100 * (q200_2019 == 1).mean()),
        "skipped_trades_2020": int((skipped.entry_dt.dt.year == 2020).sum()),
        "skipped_net_2020_usd": float(skipped[skipped.entry_dt.dt.year == 2020].net.sum()),
    }
    (out / "attribution.json").write_text(json.dumps(attribution, indent=2))

    gaps = roll_gaps(nq_daily)
    gaps.to_csv(out / "roll_gaps.csv", index=False)
    check = selfcheck_patch(roll_adjust(load_bars(MNQ_EXT)))
    print("selfcheck patch:", check)

    meta = {
        "data": str(DATA),
        "data_gate": "drop zero-volume blank bars; 26-bar XNYS sessions; exclude 5 roll windows +/-1 day",
        "eligible_sessions": len(days),
        "published_oos_reference": PUBLISHED_OOS,
        "margins": MARGINS,
        "margin_note": "5540 = frozen scenario (fixed USD/contract); 1800 = 10.65% of notional at ~8450 pts "
                       "(risk-matched to the deployed ~3.2-3.4x notional; same fraction as 5540 at 26,000)",
        "d200_first_valid": str(d200_first.date()),
        "attribution": attribution,
        "selfcheck_patch": check,
        "costs": {"commission_per_side": COMMISSION, "slippage": SLIP},
        "pit_rule": "regime for session D uses only rows with date < D",
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    print("\nroll gaps:\n", gaps.to_string(index=False))
    print("\nattribution:\n", json.dumps(attribution, indent=2, ensure_ascii=False))
    print(f"\nsummary -> {out / 'summary.csv'}")


if __name__ == "__main__":
    main()
