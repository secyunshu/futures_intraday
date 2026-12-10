"""Frozen MNQ v1.1 signal rules and Backtrader order/account replay."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
import math
from typing import Any, cast, override

import backtrader as bt  # type: ignore[import-untyped]
import exchange_calendars as xc  # type: ignore[import-untyped]
import numpy as np
import pandas as pd
from pydantic import BaseModel

AUD = Path(__file__).resolve().parents[1] / "trend_lab/results/audit/out"
X = xc.get_calendar("XNYS", start="2018-12-01", end="2026-12-15")
FIELDS = ["open", "high", "low", "close", "volume"]
CASH, COMMISSION, LEVERAGE, MARGIN_BUDGET, MULT = 50000, 1.25, 3.5, 0.5, 2
TRADE_COLUMNS = [
    "signal_dt",
    "entry_dt",
    "exit_dt",
    "sleeve",
    "size",
    "entry",
    "exit",
    "stop",
    "reason",
    "net",
]


def signals(d: pd.DataFrame) -> pd.DataFrame:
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
    # The five appended sessions were checked against the exchange calendar
    # and contain all 26 regular-session price bars.
    elig.update(
        pd.to_datetime(
            ["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]
        )
    )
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


class Feed(bt.feed.DataBase):  # type: ignore[misc]
    lines = ("sig", "stopprice", "bn", "session")

    @override
    def start(self) -> None:
        super().start()
        self.iterator = iter(self.p.dataname.itertuples(index=True, name=None))

    @override
    def _load(self) -> bool:  # pyright: ignore[reportIncompatibleMethodOverride]
        try:
            dt, op, hi, lo, cl, vol, sig, stop, bn, session = next(self.iterator)
        except StopIteration:
            return False
        # Backtrader replaces the declared tuple with line buffers at runtime.
        lines = cast(Any, self.lines)
        lines.datetime[0] = bt.date2num(dt.to_pydatetime())
        lines.open[0] = op
        lines.high[0] = hi
        lines.low[0] = lo
        lines.close[0] = cl
        lines.volume[0] = vol
        lines.sig[0] = sig
        lines.stopprice[0] = stop
        lines.bn[0] = bn
        lines.session[0] = session
        return True


class Locked(bt.Strategy):  # type: ignore[misc]
    params = (("raw_close", None), ("lot_cap", None), ("margin", None))

    def __init__(self) -> None:
        self.trades: list[
            tuple[
                datetime, datetime, datetime, str, int, float, float, float, str, float
            ]
        ] = []
        self.equity: list[tuple[datetime, float, int]] = []
        self.lastday: date | None = None
        self.prot: bt.Order | None = None
        self.live: tuple[datetime, float, int, float] | None = None
        self.st = 0.0

    @override
    def next_open(self) -> None:
        if not self.position or self.live is None or self.lastday is None:
            return
        if (
            self.data.bn[0] == 0
            and self.data.session[0]
            and self.data.datetime.date(0) > self.lastday
            and self.data.open[0] > self.st
        ):
            self.cancel(self.prot)
            self.close()

    @override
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
        qty = size(
            self.broker.getvalue(),
            self.p.raw_close.at[dt],
            self.p.lot_cap,
            self.p.margin,
        )
        if qty < 1:
            return
        self.lastday = dt.date()
        self.signal = dt
        self.sleeve = "ORB" if self.data.sig[0] == 1 else "B"
        self.st = min(self.data.stopprice[0], self.data.close[0] - 0.5)
        self.buy(size=qty)
        self.prot = self.sell(size=qty, price=self.st, exectype=bt.Order.Stop)

    @override
    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Margin, order.Rejected):
            raise RuntimeError(str(order))
        if order.status != order.Completed:
            return
        dt = bt.num2date(order.executed.dt)
        if order.isbuy():
            self.live = (
                dt,
                order.executed.price,
                order.executed.size,
                order.executed.comm,
            )
            return
        if self.live is None or self.prot is None:
            raise RuntimeError("native broker sell has no recorded strategy entry")
        entry, entry_price, qty, entry_fee = self.live
        exit_price = order.executed.price
        net = (exit_price - entry_price) * MULT * qty - entry_fee - order.executed.comm
        reason = "STOP" if order.ref == self.prot.ref else "NEXT_0930"
        self.trades.append(
            (
                self.signal,
                entry,
                dt,
                self.sleeve,
                qty,
                entry_price,
                exit_price,
                self.st,
                reason,
                net,
            )
        )
        self.live = None


def size(equity: float, price: float, lot_cap: int | None, margin: int) -> int:
    if not all(math.isfinite(val) and val > 0 for val in (equity, price)):
        return 0
    lots = min(
        math.floor(LEVERAGE * equity / (price * MULT)),
        math.floor(MARGIN_BUDGET * equity / (margin + COMMISSION)),
    )
    return lots if lot_cap is None else min(lot_cap, lots)


def new_broker() -> bt.Cerebro:
    # These parameters are registered by Backtrader's metaclass.
    factory = cast(Callable[..., bt.Cerebro], bt.Cerebro)
    return factory(stdstats=False, cheat_on_open=True)


class Result(BaseModel, frozen=True):
    name: str
    entries: int
    closed_trades: int
    open_contracts: int
    ending_equity: float
    net: float
    realized_net: float
    cumulative_return: float
    cagr: float
    max_daily_dd: float
    max_bar_dd: float
    sharpe: float
    worst_trade: float
    max_lots: int
    max_signal_leverage: float
    max_entry_margin_share: float
    min_equity_for_11: float
    max_equity_at_signal: float
    reconcile_max: float


def replay(
    data: pd.DataFrame,
    raw_close: pd.Series,
    cap: int | None,
    slip: float,
    name: str,
    margin: int,
    out: Path,
) -> tuple[Result, pd.DataFrame, pd.Series]:
    core = new_broker()
    core.adddata(Feed(dataname=data))
    core.addstrategy(
        Locked,
        raw_close=raw_close,
        lot_cap=cap,
        margin=margin,
    )
    core.broker.setcash(CASH)
    core.broker.setcommission(
        commission=COMMISSION,
        mult=MULT,
        margin=margin,
        commtype=bt.CommInfoBase.COMM_FIXED,
    )
    core.broker.set_slippage_fixed(slip)
    strat = core.run()[0]
    marks = pd.DataFrame(strat.equity, columns=["dt", "value", "pos"]).set_index("dt")
    closed = pd.DataFrame(strat.trades, columns=TRADE_COLUMNS)
    trades = closed.copy()
    if strat.live is not None:
        opened, price, qty, fee = strat.live
        assert fee == COMMISSION * qty and strat.position.size == qty
        trades.loc[len(trades)] = [
            strat.signal,
            opened,
            pd.NaT,
            strat.sleeve,
            qty,
            price,
            np.nan,
            strat.st,
            "OPEN_AT_CUTOFF",
            np.nan,
        ]
    trades["signal_equity"] = marks.value.reindex(trades.signal_dt).to_numpy()
    trades["signal_price"] = raw_close.reindex(trades.signal_dt).to_numpy()
    trades["signal_leverage"] = (
        MULT * trades.signal_price * trades["size"] / trades.signal_equity
    )
    trades["entry_margin_share"] = margin * trades["size"] / trades.signal_equity
    trades["equity_needed_for_11"] = np.maximum(
        11 * MULT * trades.signal_price / LEVERAGE,
        11 * (margin + COMMISSION) / MARGIN_BUDGET,
    )
    assert trades.signal_leverage.max() <= LEVERAGE + 1e-12
    assert trades.entry_margin_share.max() <= MARGIN_BUDGET + 1e-12
    caps = np.minimum(
        np.floor(LEVERAGE * trades.signal_equity / (trades.signal_price * MULT)),
        np.floor(MARGIN_BUDGET * trades.signal_equity / (margin + COMMISSION)),
    )
    if cap is not None:
        caps = np.minimum(caps, cap)
    assert np.array_equal(trades["size"], caps)

    entries = (
        trades.groupby("entry_dt")["size"].sum().reindex(marks.index, fill_value=0)
    )
    exits = closed.groupby("exit_dt")["size"].sum().reindex(marks.index, fill_value=0)
    lots = (entries - exits).cumsum()
    realized_gross = (
        ((closed.exit - closed.entry) * MULT * closed["size"])
        .groupby(closed.exit_dt)
        .sum()
    )
    realized = (
        realized_gross.reindex(marks.index, fill_value=0)
        - COMMISSION * (entries + exits)
    ).cumsum()
    last_entry = trades.set_index("entry_dt").entry.reindex(marks.index).ffill()
    unrealized = ((data.close - last_entry) * MULT * lots).where(lots.ne(0), 0)
    max_diff = float((marks.value - (CASH + realized + unrealized)).abs().max())
    assert max_diff < 1e-7 and np.array_equal(lots, marks.pos)

    market_close = (
        X.schedule["close"].dt.tz_convert("America/New_York").dt.tz_localize(None)
    )
    market_close = market_close[market_close.between(marks.index[0], marks.index[-1])]
    daily = marks.value.reindex(market_close.to_numpy())
    assert daily.notna().all()
    daily.index = market_close.index
    daily = pd.concat(
        [pd.Series(CASH, index=[X.previous_session(daily.index[0])]), daily]
    )
    ret = daily.pct_change()
    result = Result(
        name=name,
        entries=len(trades),
        closed_trades=len(closed),
        open_contracts=int(lots.iloc[-1]),
        ending_equity=daily.iloc[-1],
        net=daily.iloc[-1] - CASH,
        realized_net=closed.net.sum(),
        cumulative_return=daily.iloc[-1] / CASH - 1,
        cagr=(daily.iloc[-1] / CASH)
        ** (365.25 / (daily.index[-1] - daily.index[0]).days)
        - 1,
        max_daily_dd=(daily / daily.cummax() - 1).min(),
        max_bar_dd=(marks.value / marks.value.cummax() - 1).min(),
        sharpe=ret.mean() / ret.std() * np.sqrt(252),
        worst_trade=(closed.net / trades.signal_equity.iloc[: len(closed)]).min(),
        max_lots=trades["size"].max(),
        max_signal_leverage=trades.signal_leverage.max(),
        max_entry_margin_share=trades.entry_margin_share.max(),
        min_equity_for_11=trades.equity_needed_for_11.min(),
        max_equity_at_signal=trades.signal_equity.max(),
        reconcile_max=max_diff,
    )
    trades.to_csv(out / f"{name}_trades.csv", index=False)
    daily.to_csv(out / f"{name}_daily.csv", header=["equity"])
    return result, trades, daily
