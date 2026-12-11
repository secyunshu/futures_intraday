#!/usr/bin/env python3
"""Trend-direction switching study for MNQ v1.1.

Big-picture regime (daily / weekly) picks the *direction permission*:
  regime up   -> only the frozen v1.1 long signals may open a long
  regime down -> only the mirrored v1.1 short signals may open a short
Whether a trade actually happens is still decided by the 15-minute rules.

One Backtrader account, one position at a time, daily max one entry, frozen
costs / dynamic sizing / structural stop / next-session 09:30 exit.

Baselines double as self-checks:
  regime = +1 everywhere  -> must equal the frozen long replay
  regime = -1 everywhere  -> must equal the frozen mirror short replay
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import backtrader as bt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/mnq_trend_direction_20261211"
V11 = REPO / "research/v11_replay"
MIRROR = REPO / "research/mirror_short_20261211"
MIRROR_CACHE = REPO.parent / ".research_cache/mnq_mirror_short_20261211"
MNQ_EXT = MIRROR_CACHE / "inputs/mnq_ext.csv"

sys.path.insert(0, str(V11))
sys.path.insert(0, str(MIRROR))

from engine import (  # noqa: E402
    CASH,
    COMMISSION,
    FIELDS,
    LEVERAGE,
    MARGIN_BUDGET,
    MULT,
    X,
    new_broker,
    size,
)
from study import K, load_bars, mirror, roll_adjust, signals_ext  # noqa: E402

SLIP = 0.25
MARGIN = 5540
START = "2020-04-27"
EXTRA = ("2026-12-10",)
CANDIDATES = ("d150", "d200", "demac", "w30", "w40", "q200", "w30_d200")


class DirFeed(bt.feed.DataBase):  # type: ignore[misc]
    lines = ("lsig", "lstop", "ssig", "sstop", "regime", "bn", "session")

    def start(self) -> None:
        super().start()
        self.iterator = iter(self.p.dataname.itertuples(index=True, name=None))

    def _load(self) -> bool:
        try:
            dt, op, hi, lo, cl, vol, lsig, lstop, ssig, sstop, regime, bn, session = next(
                self.iterator
            )
        except StopIteration:
            return False
        lines = self.lines  # type: ignore[assignment]
        lines.datetime[0] = bt.date2num(dt.to_pydatetime())
        lines.open[0] = op
        lines.high[0] = hi
        lines.low[0] = lo
        lines.close[0] = cl
        lines.volume[0] = vol
        lines.lsig[0] = lsig
        lines.lstop[0] = lstop
        lines.ssig[0] = ssig
        lines.sstop[0] = sstop
        lines.regime[0] = regime
        lines.bn[0] = bn
        lines.session[0] = session
        return True


class Dual(bt.Strategy):  # type: ignore[misc]
    params = (("raw_close", None), ("cap", None), ("margin", MARGIN), ("mode", "switch"))

    def __init__(self) -> None:
        self.trades: list[tuple[Any, ...]] = []
        self.equity: list[tuple[Any, float, int]] = []
        self.lastday: date | None = None
        self.prot: bt.Order | None = None
        self.live: tuple[Any, int, float, float, float] | None = None
        self.signal = None
        self.dirn = 0
        self.st = 0.0
        self.sleeve = ""
        self.exiting = False

    def next_open(self) -> None:
        if not self.position or self.live is None or self.lastday is None:
            return
        if (
            self.data.bn[0] == 0
            and self.data.session[0]
            and self.data.datetime.date(0) > self.lastday
        ):
            favorable = (
                self.data.open[0] > self.st
                if self.dirn == 1
                else self.data.open[0] < self.st
            )
            if favorable:
                if self.prot is not None:
                    self.cancel(self.prot)
                self.exiting = True
                self.close()

    def next(self) -> None:
        dt = self.data.datetime.datetime(0)
        self.equity.append((dt, self.broker.getvalue(), self.position.size))
        if (
            self.position
            or dt.date() == self.lastday
            or not 0 <= self.data.bn[0] <= 24
        ):
            return
        regime = float(self.data.regime[0])
        dirn = 0
        stop = 0.0
        sleeve = ""
        if regime > 0 and self.data.lsig[0]:
            dirn = 1
            stop = min(self.data.lstop[0], self.data.close[0] - 0.5)
            sleeve = "ORB" if self.data.lsig[0] == 1 else "B"
        elif (
            self.p.mode == "switch"
            and regime < 0
            and self.data.ssig[0]
        ):
            dirn = -1
            stop = max(self.data.sstop[0], self.data.close[0] + 0.5)
            sleeve = "ORB" if self.data.ssig[0] == 1 else "B"
        if dirn == 0 or not np.isfinite(stop) or stop <= 0:
            return
        qty = size(
            self.broker.getvalue(), float(self.p.raw_close.at[dt]), self.p.cap, self.p.margin
        )
        if qty < 1:
            return
        self.lastday = dt.date()
        self.signal = dt
        self.dirn = dirn
        self.st = stop
        self.sleeve = sleeve
        self.exiting = False
        if dirn == 1:
            self.buy(size=qty)
            self.prot = self.sell(size=qty, price=stop, exectype=bt.Order.Stop)
        else:
            self.sell(size=qty)
            self.prot = self.buy(size=qty, price=stop, exectype=bt.Order.Stop)

    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Margin, order.Rejected):
            raise RuntimeError(str(order))
        if order.status != order.Completed:
            return
        dt = bt.num2date(order.executed.dt)
        is_exit = self.exiting or (
            self.prot is not None and order.ref == self.prot.ref
        )
        if not is_exit:
            self.live = (
                dt,
                self.dirn,
                order.executed.price,
                abs(order.executed.size),
                order.executed.comm,
            )
            return
        if self.live is None:
            raise RuntimeError("exit without a recorded entry")
        entry_dt, dirn, entry_price, qty, entry_fee = self.live
        exit_price = order.executed.price
        net = dirn * (exit_price - entry_price) * MULT * qty - entry_fee - order.executed.comm
        reason = "STOP" if (self.prot is not None and order.ref == self.prot.ref) else "NEXT_0930"
        self.trades.append(
            (
                self.signal,
                entry_dt,
                dt,
                f"LONG" if dirn == 1 else "SHORT",
                self.sleeve,
                int(qty),
                entry_price,
                exit_price,
                self.st,
                reason,
                net,
            )
        )
        self.live = None
        self.prot = None
        self.exiting = False


def build_feed(adj: pd.DataFrame) -> pd.DataFrame:
    long = signals_ext(adj, EXTRA)
    short_src = signals_ext(mirror(adj), EXTRA)
    df = long[["open", "high", "low", "close", "volume"]].copy()
    df["lsig"] = long.sleeve.astype(float)
    df["lstop"] = long.stop.astype(float)
    df["ssig"] = short_src.sleeve.astype(float)
    df["sstop"] = np.where(short_src.sleeve.to_numpy() != 0, K - short_src.stop.to_numpy(), 0.0)
    df["regime"] = 0.0
    df["bn"] = long.bn.astype(float)
    df["session"] = long.session.astype(float)
    df = df.loc[df.index >= pd.Timestamp(START)]
    return df


def run_case(
    df: pd.DataFrame,
    raw_close: pd.Series,
    name: str,
    mode: str,
    out: Path,
) -> tuple[dict, pd.DataFrame, pd.Series]:
    core = new_broker()
    core.adddata(DirFeed(dataname=df))
    core.addstrategy(Dual, raw_close=raw_close.reindex(df.index), cap=None, margin=MARGIN, mode=mode)
    core.broker.setcash(CASH)
    core.broker.setcommission(
        commission=COMMISSION, mult=MULT, margin=MARGIN, commtype=bt.CommInfoBase.COMM_FIXED
    )
    core.broker.set_slippage_fixed(SLIP)
    strat = core.run()[0]
    marks = pd.DataFrame(strat.equity, columns=["dt", "value", "pos"]).set_index("dt")
    cols = ["signal_dt", "entry_dt", "exit_dt", "side", "sleeve", "size", "entry", "exit", "stop", "reason", "net"]
    trades = pd.DataFrame(strat.trades, columns=cols)
    daily = daily_equity(marks)
    ret = daily.pct_change()
    closed = trades
    dd = (daily / daily.cummax() - 1).min()
    days = (daily.index[-1] - daily.index[0]).days
    summary = {
        "case": name,
        "mode": mode,
        "entries": len(trades),
        "long_entries": int((trades.side == "LONG").sum()),
        "short_entries": int((trades.side == "SHORT").sum()),
        "ending_equity": float(daily.iloc[-1]),
        "total_return_pct": float(daily.iloc[-1] / CASH - 1) * 100,
        "cagr_pct": float((daily.iloc[-1] / CASH) ** (365.25 / days) - 1) * 100,
        "max_dd_pct": float(dd) * 100,
        "sharpe": float(ret.mean() / ret.std() * np.sqrt(252)),
        "calmar": float(((daily.iloc[-1] / CASH) ** (365.25 / days) - 1) / abs(dd)) if dd < 0 else float("nan"),
        "win_rate": float((closed.net > 0).mean() * 100),
        "avg_trade": float(closed.net.mean()),
        "worst_trade": float(closed.net.min()),
        "max_lots": int(closed["size"].max()) if len(closed) else 0,
    }
    out.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out / f"{name}_trades.csv", index=False)
    daily.to_csv(out / f"{name}_daily.csv", header=["equity"])
    return summary, trades, daily


def daily_equity(marks: pd.DataFrame) -> pd.Series:
    closes = (
        X.schedule["close"].dt.tz_convert("America/New_York").dt.tz_localize(None)
    )
    closes = closes[closes.between(marks.index[0], marks.index[-1])]
    daily = marks.value.reindex(closes.to_numpy())
    assert daily.notna().all(), "missing daily close mark"
    daily.index = closes.index
    return pd.concat([pd.Series(CASH, index=[X.previous_session(daily.index[0])]), daily])


def yearly(daily: pd.Series) -> pd.DataFrame:
    dates = pd.DatetimeIndex(daily.index)
    rows = []
    prior = float(daily.iloc[0])
    for year, values in daily.iloc[1:].groupby(dates[1:].year):
        block = pd.concat([pd.Series([prior]), values.reset_index(drop=True)])
        rows.append(
            {
                "year": int(year),
                "return_pct": float(values.iloc[-1] / prior - 1) * 100,
                "max_dd_pct": float((block / block.cummax() - 1).min()) * 100,
                "ending": float(values.iloc[-1]),
            }
        )
        prior = float(values.iloc[-1])
    return pd.DataFrame(rows)


def compare_frozen(
    trades: pd.DataFrame, frozen: pd.DataFrame, label: str, max_date_diff: int = 0, max_net_diff: float = 1e-6
) -> None:
    a = trades[["entry_dt", "exit_dt", "size", "net"]].copy().reset_index(drop=True)
    b = frozen[["entry_dt", "exit_dt", "size", "net"]].copy().reset_index(drop=True)
    for col in ("entry_dt", "exit_dt"):
        a[col] = pd.to_datetime(a[col])
        b[col] = pd.to_datetime(b[col])
    assert len(a) == len(b), f"{label}: trade count {len(a)} != {len(b)}"
    assert (a["size"].to_numpy() == b["size"].to_numpy()).all(), f"{label}: size mismatch"
    assert (a["entry_dt"].to_numpy() == b["entry_dt"].to_numpy()).all(), f"{label}: entry mismatch"
    date_diff = int((a["exit_dt"].to_numpy() != b["exit_dt"].to_numpy()).sum())
    net_diff = float((a["net"] - b["net"]).abs().max())
    # A stop order whose trigger price is exactly touched can be filled one bar later
    # on one side because of a 1-ulp difference between K-x and x round-trips.
    assert date_diff <= max_date_diff, f"{label}: {date_diff} exit-date mismatches"
    assert net_diff <= max_net_diff, f"{label}: max net diff {net_diff}"
    print(
        f"selfcheck {label}: {len(a)} trades, size/entry identical, "
        f"exit-date deviations {date_diff} (tol {max_date_diff}), max net diff {net_diff:.2f}"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inputs", type=Path, default=CACHE / "inputs")
    ap.add_argument("--out", type=Path, default=CACHE / "results")
    ap.add_argument("--selfcheck", action="store_true")
    args = ap.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    raw = load_bars(MNQ_EXT)
    adj = roll_adjust(raw)
    regimes = pd.read_csv(args.inputs / "regimes.csv", parse_dates=["session"]).set_index("session")
    df = build_feed(adj)
    print(f"feed: {len(df)} bars {df.index[0]} .. {df.index[-1]}")

    if args.selfcheck:
        always_up = df.copy()
        always_up["regime"] = 1.0
        _, tr_up, _ = run_case(always_up, raw.close, "chk_up", "switch", out)
        frozen = pd.read_csv(MIRROR_CACHE / "parity/mnq_trades.csv")
        compare_frozen(tr_up, frozen, "regime=+1 vs frozen long")
        always_dn = df.copy()
        always_dn["regime"] = -1.0
        _, tr_dn, _ = run_case(always_dn, raw.close, "chk_dn", "switch", out)
        frozen_short = pd.read_csv(MIRROR_CACHE / "results/full_short_trades.csv")
        frozen_short = frozen_short[frozen_short.exit_dt.notna()]
        compare_frozen(
            tr_dn, frozen_short, "regime=-1 vs mirror short", max_date_diff=2, max_net_diff=5.0
        )
        return

    summaries = []
    dailies: dict[str, pd.Series] = {}

    for cand in CANDIDATES:
        regime = regimes[cand]
        for mode in ("switch", "long_flat"):
            data = df.copy()
            data["regime"] = regime.reindex(data.index.normalize()).fillna(0.0).to_numpy()
            name = f"{cand}_{mode}"
            s, trades, daily = run_case(data, raw.close, name, mode, out)
            summaries.append(s)
            dailies[name] = daily
            print(f"{name}: {s['entries']} entries (L{s['long_entries']}/S{s['short_entries']}), "
                  f"ret {s['total_return_pct']:+.1f}%, CAGR {s['cagr_pct']:+.2f}%, "
                  f"DD {s['max_dd_pct']:.1f}%, Sharpe {s['sharpe']:.2f}")
    # baseline (no filter) long-only
    data = df.copy()
    data["regime"] = 1.0
    s, trades, daily = run_case(data, raw.close, "baseline_long", "long_flat", out)
    summaries.append(s)
    dailies["baseline_long"] = daily
    print(f"baseline_long: {s['entries']} entries, ret {s['total_return_pct']:+.1f}%, "
          f"CAGR {s['cagr_pct']:+.2f}%, DD {s['max_dd_pct']:.1f}%, Sharpe {s['sharpe']:.2f}")

    summary = pd.DataFrame(summaries)
    summary.to_csv(out / "summary.csv", index=False)
    yearly_frames = []
    for name, d in dailies.items():
        y = yearly(d)
        y["case"] = name
        yearly_frames.append(y)
    pd.concat(yearly_frames, ignore_index=True).to_csv(out / "yearly.csv", index=False)
    meta = {
        "start": START,
        "end": str(dailies["baseline_long"].index[-1].date()),
        "sessions": int(len(dailies["baseline_long"]) - 1),
        "costs": {"commission_per_side": COMMISSION, "slippage": SLIP, "margin": MARGIN},
        "sizing": {"leverage": LEVERAGE, "margin_budget": MARGIN_BUDGET, "cap": None},
        "candidates": list(CANDIDATES),
        "modes": {"switch": "long in up / short in down", "long_flat": "long in up / flat in down"},
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"\nsummary -> {out / 'summary.csv'}")


if __name__ == "__main__":
    main()
