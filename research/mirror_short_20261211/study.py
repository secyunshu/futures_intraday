#!/usr/bin/env python3
"""MNQ v1.1 short-side vertical-mirror study (window 2026-10-01 .. 2026-12-10 ET).

Method
------
The frozen long strategy (research/v11_replay/engine.py) is run unchanged on a
vertically mirrored price series:

    p' = K - p   for open/high/low/close   (K = 40000, volume unchanged)

Every long rule then acts as its exact short mirror: EMA' = K - EMA (EMA is an
affine filter), ATR is invariant, the 78-bar prior *high* becomes the prior
*low* support, the ORB breakout becomes the ORB breakdown, the long stop
`min(structure, close-0.5)` becomes the short stop `max(structure, close+0.5)`,
and PnL = (exit' - entry') * 2 * qty = (entry - exit) * 2 * qty, i.e. the short
trade P&L. Sizing stays on the *original* raw (unadjusted) price because the
short notional is qty * original_price * 2.

All accounting stays inside Backtrader's native broker (orders, positions,
cash, fixed commission, fixed slippage, margin). Two adaptations are explicit:
  1. signals_ext() is a verbatim copy of the frozen signals() with one added
     `extra_days` parameter so a session newer than the frozen input (2026-12-10)
     can be eligible; a self-check asserts it equals the frozen function when
     extra_days=().
  2. a FixedQty strategy subclass (sizing sensitivity only); the dynamic-sizing
     runner is cross-checked against the frozen replay() trade-for-trade.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import backtrader as bt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
V11 = REPO / "research/v11_replay"
sys.path.insert(0, str(V11))

from engine import (  # noqa: E402  frozen module, imported read-only
    AUD,
    CASH,
    COMMISSION,
    FIELDS,
    LEVERAGE,
    MARGIN_BUDGET,
    MULT,
    TRADE_COLUMNS,
    X,
    Feed,
    Locked,
    Result,
    new_broker,
    replay as frozen_replay,
    signals,
)

K = 40000.0
SLIP = 0.25
MARGIN = 5540
WINDOW_START = "2026-10-01 00:00:00"
WINDOW_END = "2026-12-10 16:00:00"  # last completed NYSE session
FROZEN_START = "2020-04-27"
FROZEN_END = "2026-12-09 16:00:00"


# --------------------------------------------------------------------------- #
# frozen signal rules + explicit extra-day extension
# --------------------------------------------------------------------------- #
def signals_ext(d: pd.DataFrame, extra_days: tuple[str, ...] = ()) -> pd.DataFrame:
    """Verbatim copy of engine.signals with an optional extra eligible sessions."""
    r = d.between_time("09:45", "16:00").copy()
    if len(r) < 15:
        raise ValueError("MNQ needs at least 15 regular-session bars for ATR")
    day = pd.DatetimeIndex(r.index).normalize()
    g = r.groupby(day)
    flags = pd.read_csv(AUD / "trading_day_flags.csv")
    rolls = pd.read_csv(AUD / "roll_dates.csv")
    elig = set(
        pd.to_datetime(flags.loc[flags.is_nyse_session & flags.full_26_bars, "day"])
    )
    elig -= set(pd.to_datetime(rolls.roll_session))
    elig.update(
        pd.to_datetime(
            ["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]
        )
    )
    if extra_days:
        elig.update(pd.to_datetime(list(extra_days)))
    hh, ll, cc = (r[col].to_numpy(float) for col in ["high", "low", "close"])
    bn = g.cumcount().to_numpy()
    prev = np.r_[cc[0], cc[:-1]]
    tr = np.maximum(hh, prev) - np.minimum(ll, prev)
    atr = np.full(len(r), np.nan)
    atr[14] = tr[1:15].mean()
    for j in range(15, len(r)):
        atr[j] = (atr[j - 1] * 13 + tr[j]) / 14
    ema = pd.Series(cc).ewm(span=50, adjust=False).mean().to_numpy()
    seen = False
    top, bottom = hh[0], ll[0]
    sig = np.zeros(len(r), int)
    stop = np.zeros(len(r))
    for i in range(len(r)):
        if bn[i] == 0:
            seen = False
            top = hh[i]
            bottom = ll[i]
        if bn[i] < 4:
            top = max(top, hh[i])
            bottom = min(bottom, ll[i])
            orb = False
        else:
            orb = not seen and cc[i] > top and cc[i] > ema[i]
            seen |= bool(cc[i] > top or cc[i] < bottom)
        if day[i] not in elig or not np.isfinite(atr[i]):
            continue
        bstop = None
        if i >= 79 and cc[i] > max(hh[i - 78 : i]):
            highs = hh[i - 78 : i]
            lows = ll[i - 78 : i]
            level = max(highs)
            peaks = [
                k
                for k in range(78)
                if (
                    k == highs.argmax()
                    or (0 < k < 77 and highs[k] >= max(highs[k - 1], highs[k + 1]))
                )
                and highs[k] >= level - 0.4 * atr[i]
            ]
            kept: list[int] = []
            for k in peaks:
                if not kept:
                    kept.append(k)
                    continue
                last = kept[-1]
                if (
                    k - last >= 3
                    and lows[last + 1 : k].min()
                    <= min(highs[last], highs[k]) - 0.3 * atr[i]
                ):
                    kept.append(k)
                elif highs[k] > highs[last]:
                    kept[-1] = k
            if len(kept) >= 2:
                bstop = lows[kept[-2] + 1 : kept[-1]].min()
        if orb or bstop is not None:
            sig[i] = 1 if orb else 2
            stop[i] = bottom if orb else bstop
    r["sleeve"] = sig
    r["stop"] = stop
    r["bn"] = bn
    d = d.join(r[["sleeve", "stop", "bn"]]).fillna({"sleeve": 0, "stop": 0, "bn": -1})
    d["session"] = pd.DatetimeIndex(d.index).normalize().isin(X.sessions).astype(float)
    return d


# --------------------------------------------------------------------------- #
# data helpers
# --------------------------------------------------------------------------- #
def load_bars(path: Path) -> pd.DataFrame:
    bars = pd.read_csv(path, parse_dates=["dt"]).set_index("dt")[FIELDS].astype(float)
    if not bars.index.is_monotonic_increasing or not bars.index.is_unique:
        raise ValueError("unsorted or duplicated timestamps")
    if not bars.notna().all().all():
        raise ValueError("missing values")
    return bars


def roll_adjust(raw: pd.DataFrame) -> pd.DataFrame:
    quarter = pd.read_csv(AUD / "roll_dates_rth.csv")
    delta = np.zeros(len(raw))
    dates = pd.DatetimeIndex(raw.index)
    for roll_day, gap in zip(
        quarter.roll_day.astype(str), quarter.excess_gap.to_numpy(float), strict=True
    ):
        cutoff = pd.Timestamp(str(roll_day) + " 09:45:00")
        delta += np.asarray(dates < cutoff, dtype=float) * float(gap)
    adjusted = raw.copy()
    for col in FIELDS[:-1]:
        adjusted[col] += delta
    return adjusted


def mirror(bars: pd.DataFrame, k: float = K) -> pd.DataFrame:
    """Vertical reflection p -> K - p. High and low swap their roles."""
    out = bars.copy()
    out["open"] = k - bars["open"]
    out["high"] = k - bars["low"]
    out["low"] = k - bars["high"]
    out["close"] = k - bars["close"]
    px = out[["open", "high", "low", "close"]]
    if (px <= 0).any().any():
        raise ValueError("mirror constant too small: non-positive price")
    assert (out["high"] >= px.max(axis=1) - 1e-9).all()
    assert (out["low"] <= px.min(axis=1) + 1e-9).all()
    back = pd.DataFrame(
        {
            "open": k - out["open"],
            "high": k - out["low"],
            "low": k - out["high"],
            "close": k - out["close"],
        }
    )
    pd.testing.assert_frame_equal(
        back, bars[["open", "high", "low", "close"]], check_dtype=False, atol=1e-9, rtol=0
    )
    return out


def window_slice(df: pd.DataFrame, start: str, end: str | None) -> pd.DataFrame:
    mask = df.index >= pd.Timestamp(start)
    if end is not None:
        mask &= df.index <= pd.Timestamp(end)
    return df.loc[mask]


# --------------------------------------------------------------------------- #
# strategies and runners
# --------------------------------------------------------------------------- #
class FixedQty(Locked):  # type: ignore[misc]
    """Locked long/short strategy with a fixed contract count (sensitivity only)."""

    params = (("fixed_qty", 1),)

    def next(self) -> None:
        dt = self.data.datetime.datetime(0)
        self.equity.append((dt, self.broker.getvalue(), self.position.size))
        if (
            self.position
            or dt.date() == self.lastday
            or not self.data.sig[0]
            or not 0 <= self.data.bn[0] <= 24
        ):
            return
        self.lastday = dt.date()
        self.signal = dt
        self.sleeve = "ORB" if self.data.sig[0] == 1 else "B"
        self.st = min(self.data.stopprice[0], self.data.close[0] - 0.5)
        self.buy(size=self.p.fixed_qty)
        self.prot = self.sell(
            size=self.p.fixed_qty, price=self.st, exectype=bt.Order.Stop
        )


def daily_equity(marks: pd.DataFrame) -> pd.Series:
    market_close = (
        X.schedule["close"].dt.tz_convert("America/New_York").dt.tz_localize(None)
    )
    market_close = market_close[market_close.between(marks.index[0], marks.index[-1])]
    daily = marks.value.reindex(market_close.to_numpy())
    assert daily.notna().all(), "missing daily close mark"
    daily.index = market_close.index
    return pd.concat([pd.Series(CASH, index=[X.previous_session(daily.index[0])]), daily])


def run_case(
    data: pd.DataFrame,
    raw_close: pd.Series,
    *,
    name: str,
    sizing: str,
    qty: int = 1,
    cap: int | None = None,
    slip: float = SLIP,
    margin: int = MARGIN,
    out: Path,
) -> tuple[dict[str, Any], pd.DataFrame, pd.Series]:
    """Backtrader native run: dynamic sizing (frozen Locked) or fixed qty, long or mirrored."""
    core = new_broker()
    core.adddata(Feed(dataname=data))
    if sizing == "dynamic":
        core.addstrategy(Locked, raw_close=raw_close, lot_cap=cap, margin=margin)
    elif sizing == "fixed":
        core.addstrategy(
            FixedQty, fixed_qty=qty, raw_close=raw_close, lot_cap=None, margin=margin
        )
    else:
        raise ValueError(sizing)
    core.broker.setcash(CASH)
    core.broker.setcommission(
        commission=COMMISSION, mult=MULT, margin=margin, commtype=bt.CommInfoBase.COMM_FIXED
    )
    core.broker.set_slippage_fixed(slip)
    strat = core.run()[0]

    marks = pd.DataFrame(strat.equity, columns=["dt", "value", "pos"]).set_index("dt")
    closed = pd.DataFrame(strat.trades, columns=TRADE_COLUMNS)
    trades = closed.copy()
    if strat.live is not None:
        opened, price, held, fee = strat.live
        assert fee == COMMISSION * held and strat.position.size == held
        trades.loc[len(trades)] = [
            strat.signal, opened, pd.NaT, strat.sleeve, held, price,
            np.nan, strat.st, "OPEN_AT_CUTOFF", np.nan,
        ]
    trades["signal_equity"] = marks.value.reindex(trades.signal_dt).to_numpy()
    trades["signal_price"] = raw_close.reindex(trades.signal_dt).to_numpy()
    trades["signal_leverage"] = MULT * trades.signal_price * trades["size"] / trades.signal_equity
    trades["entry_margin_share"] = margin * trades["size"] / trades.signal_equity
    trades["equity_needed_for_11"] = np.maximum(
        11 * MULT * trades.signal_price / LEVERAGE,
        11 * (margin + COMMISSION) / MARGIN_BUDGET,
    )

    entries = trades.groupby("entry_dt")["size"].sum().reindex(marks.index, fill_value=0)
    exits = closed.groupby("exit_dt")["size"].sum().reindex(marks.index, fill_value=0)
    lots = (entries - exits).cumsum()
    realized_gross = (
        ((closed.exit - closed.entry) * MULT * closed["size"]).groupby(closed.exit_dt).sum()
    )
    realized = (
        realized_gross.reindex(marks.index, fill_value=0) - COMMISSION * (entries + exits)
    ).cumsum()
    last_entry = trades.set_index("entry_dt").entry.reindex(marks.index).ffill()
    unrealized = ((data.close - last_entry) * MULT * lots).where(lots.ne(0), 0)
    reconcile = float((marks.value - (CASH + realized + unrealized)).abs().max())
    assert reconcile < 1e-7, reconcile
    assert np.array_equal(lots.to_numpy(), marks.pos.to_numpy())
    if sizing == "dynamic":
        # The frozen standard guarantees both budgets at every signal.
        assert trades.signal_leverage.max() <= LEVERAGE + 1e-12
        assert trades.entry_margin_share.max() <= MARGIN_BUDGET + 1e-12
    else:
        # Fixed-size sensitivity: record (do not assert) budget breaches, because a
        # fixed lot count can exceed 3.5x / 50% once equity moves against it.
        assert (trades["size"].iloc[:-1] == qty).all() if len(trades) > 1 else True

    daily = daily_equity(marks)
    ret = daily.pct_change()
    closed_net = closed.net.sum()
    win = closed.net.gt(0)
    summary = {
        "case": name,
        "sizing": sizing,
        "qty": qty if sizing == "fixed" else None,
        "lot_cap": cap,
        "slip": slip,
        "margin": margin,
        "entries": len(trades),
        "closed_trades": len(closed),
        "open_contracts": int(lots.iloc[-1]),
        "ending_equity": float(daily.iloc[-1]),
        "net": float(daily.iloc[-1] - CASH),
        "return_pct": float(daily.iloc[-1] / CASH - 1),
        "realized_net": float(closed_net),
        "max_daily_dd_pct": float((daily / daily.cummax() - 1).min()),
        "max_bar_dd_pct": float((marks.value / marks.value.cummax() - 1).min()),
        "sharpe": float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else 0.0,
        "win_rate": float(win.mean()) if len(closed) else float("nan"),
        "avg_trade": float(closed_net / len(closed)) if len(closed) else float("nan"),
        "median_trade": float(closed.net.median()) if len(closed) else float("nan"),
        "best_trade": float(closed.net.max()) if len(closed) else float("nan"),
        "worst_trade": float(closed.net.min()) if len(closed) else float("nan"),
        "max_lots": int(trades["size"].max()) if len(trades) else 0,
        "max_signal_leverage": float(trades.signal_leverage.max()) if len(trades) else 0.0,
        "max_margin_share": float(trades.entry_margin_share.max()) if len(trades) else 0.0,
        "leverage_cap_exceeded": bool(
            len(trades) and trades.signal_leverage.max() > LEVERAGE + 1e-12
        ),
        "margin_budget_exceeded": bool(
            len(trades) and trades.entry_margin_share.max() > MARGIN_BUDGET + 1e-12
        ),
        "reconcile_max": reconcile,
    }
    out.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out / f"{name}_trades.csv", index=False)
    daily.to_csv(out / f"{name}_daily.csv", header=["equity"])
    return summary, trades, daily


# --------------------------------------------------------------------------- #
# support analytics
# --------------------------------------------------------------------------- #
def hold_benchmark(adjusted: pd.DataFrame, short: bool, qty: int = 1) -> dict[str, Any]:
    entry_dt = pd.Timestamp("2026-10-01 09:45:00")
    exit_dt = pd.Timestamp(WINDOW_END)
    entry = float(adjusted.at[entry_dt, "open"])
    exit_price = float(adjusted.at[exit_dt, "close"])
    points = (entry - exit_price) if short else (exit_price - entry)
    closes = adjusted.between_time("09:45", "16:00").loc[
        pd.Timestamp("2026-10-01 09:45"): exit_dt
    ]
    daily = closes.groupby(closes.index.normalize()).close.last()
    daily = pd.concat([pd.Series(entry, index=[daily.index[0]]), daily])
    equity = CASH + (points if not short else points) * MULT * qty  # terminal only
    path = CASH + (entry - daily if short else daily - entry) * MULT * qty
    return {
        "case": f"{'short' if short else 'long'}_hold_{qty}u",
        "entry": entry,
        "exit": exit_price,
        "points": points,
        "pnl_usd": points * MULT * qty,
        "return_pct": points * MULT * qty / CASH,
        "max_daily_dd_pct": float((path / path.cummax() - 1).min()),
    }


def decompose(
    trades: pd.DataFrame,
    adjusted: pd.DataFrame,
    *,
    short: bool,
    last_price: float,
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for _, t in trades.iterrows():
        entry = float(t.entry)
        qty = int(t["size"])
        entry_orig = (K - entry) if short else entry
        day_close_dt = pd.Timestamp(t.entry_dt).normalize() + pd.Timedelta(hours=16)
        day_close = float(adjusted.at[day_close_dt, "close"])
        if pd.isna(t.exit_dt):
            exit_orig = (K - last_price) if short else last_price
            exit_dt = pd.NaT
            status = "OPEN"
        else:
            exit_orig = (K - float(t.exit)) if short else float(t.exit)
            exit_dt = t.exit_dt
            status = t.reason
        if pd.notna(exit_dt) and pd.Timestamp(exit_dt) <= day_close_dt:
            intra = (entry_orig - exit_orig if short else exit_orig - entry_orig) * MULT * qty
            over = 0.0
        else:
            intra = (entry_orig - day_close if short else day_close - entry_orig) * MULT * qty
            over = (day_close - exit_orig if short else exit_orig - day_close) * MULT * qty
        fees = 2 * COMMISSION * qty if pd.notna(exit_dt) else COMMISSION * qty
        rows.append(
            {
                "signal_dt": t.signal_dt,
                "entry_dt": t.entry_dt,
                "exit_dt": exit_dt,
                "sleeve": t.sleeve,
                "size": qty,
                "entry_orig": entry_orig,
                "exit_orig": exit_orig,
                "intraday_pnl": intra,
                "overnight_pnl": over,
                "fees": fees,
                "net": (intra + over - fees) if pd.notna(exit_dt) else float("nan"),
                "status": status,
            }
        )
    return pd.DataFrame(rows)


def yearly(equity: pd.Series) -> pd.DataFrame:
    dates = pd.DatetimeIndex(equity.index)
    rows = []
    rows.append(
        {
            "period": "Full",
            "return": float(equity.iloc[-1] / equity.iloc[0] - 1),
            "max_dd": float((equity / equity.cummax() - 1).min()),
            "sharpe": float(equity.pct_change().mean() / equity.pct_change().std() * np.sqrt(252)),
            "ending": float(equity.iloc[-1]),
        }
    )
    prior = float(equity.iloc[0])
    for year, values in equity.iloc[1:].groupby(dates[1:].year):
        block = pd.concat([pd.Series([prior]), values.reset_index(drop=True)])
        rows.append(
            {
                "period": str(year),
                "return": float(values.iloc[-1] / prior - 1),
                "max_dd": float((block / block.cummax() - 1).min()),
                "sharpe": float(block.pct_change().mean() / block.pct_change().std() * np.sqrt(252)),
                "ending": float(values.iloc[-1]),
            }
        )
        prior = float(values.iloc[-1])
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--inputs",
        type=Path,
        default=REPO.parent / ".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=REPO.parent / ".research_cache/mnq_mirror_short_20261211/results",
    )
    ap.add_argument("--selfcheck", action="store_true")
    args = ap.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    raw = load_bars(args.inputs)
    adjusted = roll_adjust(raw)
    print(f"data: {len(raw)} bars {raw.index[0]} .. {raw.index[-1]}")

    # --- rule-source self-check: copy == frozen function when no extra days
    check = signals(adjusted)
    check2 = signals_ext(adjusted, ())
    pd.testing.assert_frame_equal(check, check2)
    print("selfcheck: signals_ext() == frozen signals() for extra_days=()")

    if args.selfcheck:
        # dynamic runner == frozen replay() trade-for-trade on the frozen window
        frozen_data = window_slice(check, FROZEN_START, FROZEN_END)
        frozen_data = frozen_data[frozen_data.index >= pd.Timestamp(FROZEN_START)]
        rc = raw.close.reindex(frozen_data.index)
        ref, ref_trades, ref_daily = frozen_replay(
            frozen_data, rc, None, SLIP, "chk_frozen", MARGIN, out
        )
        mine, my_trades, my_daily = run_case(
            frozen_data, rc, name="chk_mine", sizing="dynamic", out=out
        )
        pd.testing.assert_frame_equal(
            ref_trades.reset_index(drop=True), my_trades.reset_index(drop=True),
            check_dtype=False, atol=1e-9, rtol=1e-12,
        )
        pd.testing.assert_series_equal(
            ref_daily, my_daily, check_dtype=False, atol=1e-7, rtol=1e-12
        )
        assert abs(mine["ending_equity"] - ref.ending_equity) < 1e-6
        print(f"selfcheck: dynamic runner == frozen replay ({ref.entries} entries, "
              f"ending {ref.ending_equity:,.2f})")
        return

    extra = ("2026-12-10",)
    long_full = signals_ext(adjusted, extra)
    short_full = signals_ext(mirror(adjusted), extra)

    summaries: list[dict[str, Any]] = []
    trades_out: dict[str, pd.DataFrame] = {}
    daily_out: dict[str, pd.Series] = {}

    # ---------------- window: 2026-10-01 .. 2026-12-10 close ----------------
    for tag, full, short in (
        ("window_long", long_full, False),
        ("window_short", short_full, True),
    ):
        data = window_slice(full, WINDOW_START, None)
        rc = raw.close.reindex(data.index)
        s, tr, dl = run_case(data, rc, name=tag, sizing="dynamic", out=out)
        summaries.append(s)
        trades_out[tag] = tr
        daily_out[tag] = dl
        print(f"{tag}: {s['entries']} entries, ret {s['return_pct']:.2%}, "
              f"DD {s['max_daily_dd_pct']:.2%}, sharpe {s['sharpe']:.2f}")

    # fixed-size sensitivity inside the window
    for tag, full in (("window_long", long_full), ("window_short", short_full)):
        for qty in (1, 3):
            data = window_slice(full, WINDOW_START, None)
            rc = raw.close.reindex(data.index)
            name = f"{tag}_fixed{qty}"
            s, tr, dl = run_case(data, rc, name=name, sizing="fixed", qty=qty, out=out)
            summaries.append(s)
            trades_out[name] = tr
            daily_out[name] = dl
            print(f"{name}: {s['entries']} entries, ret {s['return_pct']:.2%}, "
                  f"DD {s['max_daily_dd_pct']:.2%}")

    # hold benchmarks
    for short in (True, False):
        for qty in (1, 3):
            summaries.append(hold_benchmark(adjusted, short, qty))

    # ---------------- decomposition ----------------
    last_price = float(adjusted.close.iloc[-1])
    for tag, short in (("window_long", False), ("window_short", True)):
        dec = decompose(trades_out[tag], adjusted, short=short, last_price=last_price)
        dec.to_csv(out / f"{tag}_decomposition.csv", index=False)
        closed = dec[dec.status.ne("OPEN")]
        summaries.append(
            {
                "case": f"{tag}_decomp",
                "entries": len(dec),
                "closed_trades": len(closed),
                "intraday_net": float(closed.intraday_pnl.sum()),
                "overnight_net": float(closed.overnight_pnl.sum()),
                "fees": float(closed.fees.sum()),
                "gross_net": float((closed.intraday_pnl + closed.overnight_pnl - closed.fees).sum()),
                "overnight_share_of_gross": float(
                    closed.overnight_pnl.sum()
                    / (closed.intraday_pnl.sum() + closed.overnight_pnl.sum())
                )
                if (closed.intraday_pnl.sum() + closed.overnight_pnl.sum()) != 0
                else float("nan"),
                "stop_exits": int((closed.status == "STOP").sum()),
                "next_open_exits": int((closed.status == "NEXT_0930").sum()),
            }
        )

    # ---------------- full history context (2020-04-27 .. 2026-12-10) --------
    for tag, full in (("full_long", long_full), ("full_short", short_full)):
        data = window_slice(full, FROZEN_START, None)
        rc = raw.close.reindex(data.index)
        s, tr, dl = run_case(data, rc, name=tag, sizing="dynamic", out=out)
        summaries.append(s)
        daily_out[tag] = dl
        print(f"{tag}: {s['entries']} entries, ret {s['return_pct']:.2%}, "
              f"DD {s['max_daily_dd_pct']:.2%}, ending {s['ending_equity']:,.0f}")
    # capped 3-contract context for both directions
    for tag, full in (("full_long_cap3", long_full), ("full_short_cap3", short_full)):
        data = window_slice(full, FROZEN_START, None)
        rc = raw.close.reindex(data.index)
        s, tr, dl = run_case(data, rc, name=tag, sizing="dynamic", cap=3, out=out)
        summaries.append(s)
        daily_out[tag] = dl
        print(f"{tag}: {s['entries']} entries, ret {s['return_pct']:.2%}, "
              f"DD {s['max_daily_dd_pct']:.2%}")

    # yearly comparison for the full-history legs
    yrs = []
    for tag in ("full_long", "full_short", "full_long_cap3", "full_short_cap3"):
        table = yearly(daily_out[tag])
        table["case"] = tag
        yrs.append(table)
    pd.concat(yrs, ignore_index=True).to_csv(out / "yearly_full.csv", index=False)

    pd.DataFrame(summaries).to_csv(out / "summary.csv", index=False)
    meta = {
        "window_start": WINDOW_START,
        "window_end": WINDOW_END,
        "frozen_start": FROZEN_START,
        "frozen_end": FROZEN_END,
        "mult": MULT,
        "cash": CASH,
        "commission_per_side": COMMISSION,
        "slippage_points": SLIP,
        "margin_per_contract": MARGIN,
        "leverage_limit": LEVERAGE,
        "margin_budget": MARGIN_BUDGET,
        "mirror_constant_K": K,
        "data_rows": len(raw),
        "data_first": str(raw.index[0]),
        "data_last": str(raw.index[-1]),
        "data_digest_meta": json.loads(
            (args.inputs.parent / "mnq_ext_meta.json").read_text()
        )
        if (args.inputs.parent / "mnq_ext_meta.json").is_file()
        else {},
        "extra_eligible_day": list(extra),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    print(f"\nsummary -> {out / 'summary.csv'}")
    print(pd.DataFrame(summaries).to_string(index=False))


if __name__ == "__main__":
    main()
