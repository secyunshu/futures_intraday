"""Run the frozen study with licensed local prices, or the synthetic demo."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import date
from hashlib import sha256
import math
from pathlib import Path
from typing import Any, cast, override

import backtrader as bt  # type: ignore[import-untyped]
import numpy as np
import pandas as pd
from pydantic import BaseModel

from engine import AUD, CASH, FIELDS, X, new_broker, replay, signals

HERE = Path(__file__).resolve().parent
START, END, ANCHOR = "2020-04-27", "2026-12-09", "2020-04-24"
CUTOFF = END + " 16:00:00"
INPUT_DIGESTS = (
    (
        "mnq_raw.csv",
        "b2e8ed5c24f4423fdb125bc17609a48b27bf1050813fbef8815c62495151c368",
        "9b2467cce9c7cff4410e692a6c548c8badd3d8344aed756ae1a520914fe3d1b4",
    ),
    (
        "qqq_raw.csv",
        "3c28d565332b99bb948e4c066eb942a990e5e4f66e22a56581f9bdedd547a05e",
        "0e5cbb1f7cadced56a57fa4e1ca814b064293556b1b5fc0e03797651bcb08c64",
    ),
)


class Scenario(BaseModel, frozen=True):
    name: str
    margin: int
    slip: float = 0.25
    lot_cap: int | None = None
    raw_fills: bool = False
    fresh_2026: bool = False


class DemoResult(BaseModel, frozen=True):
    mnq_days: int
    mnq_trades: int
    mnq_peak_lots: int
    qqq_days: int


def load_prices(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise ValueError(
            f"missing input {path}; see README.md for the CSV format and export"
        )
    bars = pd.read_csv(path, parse_dates=["dt"]).set_index("dt")[FIELDS].astype(float)
    if (
        len(bars) == 0
        or not isinstance(bars.index, pd.DatetimeIndex)
        or bars.index.tz is not None
    ):
        raise ValueError(
            f"{path.name}: expected nonempty, timezone-naive New York bar labels"
        )
    if (
        bars.index.hasnans
        or not bars.index.is_unique
        or not bars.index.is_monotonic_increasing
    ):
        raise ValueError(f"{path.name}: duplicate, invalid or unsorted timestamps")
    if not np.isfinite(bars.to_numpy()).all():
        raise ValueError(f"{path.name}: nonfinite prices or volume")
    prices = bars[FIELDS[:-1]]
    if (
        prices.le(0).any().any()
        or bars.volume.lt(0).any()
        or bars.high.lt(prices.max(axis=1)).any()
        or bars.low.gt(prices.min(axis=1)).any()
    ):
        raise ValueError(f"{path.name}: invalid OHLC bounds or volume")
    return bars


def write_prices(bars: pd.DataFrame, path: Path) -> None:
    bars.astype(float).to_csv(path, index_label="dt", float_format="%.9f")


def normalized_digest(bars: pd.DataFrame) -> str:
    payload = bars.to_csv(
        index_label="dt", float_format="%.9f", lineterminator="\n"
    ).encode()
    return sha256(payload).hexdigest()


def replay_digest(bars: pd.DataFrame) -> str:
    # Volume presence affects blank-bar detection; the replay uses no volume sizing or fill model.
    return normalized_digest(bars.assign(volume=bars.volume.gt(0).astype(float)))


class BuyHoldQQQ(bt.Strategy):  # type: ignore[misc]
    params = (("first_entry", None), ("raw_open", None))

    def __init__(self) -> None:
        self.ledger: list[tuple[date, float, float]] = []
        self.execution: tuple[date, float, float] | None = None

    @override
    def next_open(self) -> None:
        if self.data.datetime.date(0) == self.p.first_entry and not self.position:
            price = self.data.open[0]
            raw_open = self.p.raw_open
            whole_shares = math.floor(CASH / raw_open)
            self.buy(size=whole_shares * raw_open / price)

    @override
    def notify_order(self, order: bt.Order) -> None:
        if order.status in (order.Margin, order.Rejected):
            raise RuntimeError("QQQ entry rejected by the broker model")
        if order.status == order.Completed:
            self.execution = (
                order.data.datetime.date(0),
                order.executed.price,
                order.executed.size,
            )

    @override
    def next(self) -> None:
        self.ledger.append(
            (self.data.datetime.date(0), self.broker.getvalue(), self.broker.getcash())
        )


def qqq_replay(
    price: pd.DataFrame, dividends: pd.Series[float], out: Path
) -> pd.Series[float]:
    div = dividends.reindex(price.index, fill_value=0.0)
    index = ((price.close + div) / price.close.shift()).fillna(1.0).cumprod()
    adjusted = price.copy()
    adjusted_close = index / index.iloc[-1] * price.close.iloc[-1]
    for col in FIELDS[:-1]:
        adjusted[col] = price[col] * adjusted_close / price.close

    entry = pd.DatetimeIndex(price.index)[1].date()
    raw_open = float(price.open.iloc[1])
    core = new_broker()
    core.broker.setcash(CASH)
    core.broker.setcommission(commission=0)
    factory = cast(Callable[..., bt.feeds.PandasData], bt.feeds.PandasData)
    core.adddata(factory(dataname=adjusted))
    core.addstrategy(BuyHoldQQQ, first_entry=entry, raw_open=raw_open)
    strat = core.run()[0]
    assert strat.execution is not None and strat.execution[0] == entry
    ledger = pd.DataFrame(strat.ledger, columns=["dt", "equity", "cash"])
    ledger["dt"] = pd.to_datetime(ledger.dt)
    ledger = ledger.set_index("dt")
    shares = math.floor(CASH / raw_open)
    residual = CASH - shares * raw_open
    holding = float(shares)
    expected = [float(CASH)]
    price_values = price.close.to_numpy(dtype=float)[1:]
    for distribution, closing_price in zip(
        div.to_numpy(dtype=float)[1:], price_values, strict=True
    ):
        holding *= 1 + float(distribution) / float(closing_price)
        expected.append(residual + holding * float(closing_price))
    assert (np.abs(ledger.equity.to_numpy() - np.array(expected))).max() < 1e-7
    ledger.to_csv(out / "qqq_daily.csv")
    return ledger.equity


def metrics(equity: pd.Series[float]) -> dict[str, float]:
    returns = equity.pct_change().dropna()
    return {
        "return": float(equity.iloc[-1] / equity.iloc[0] - 1),
        "drawdown": float(-(equity / equity.cummax() - 1).min()),
        "sharpe": float(returns.mean() / returns.std() * np.sqrt(252)),
        "ending_equity": float(equity.iloc[-1]),
    }


def write_comparison(out: Path, mnq: pd.Series[float], qqq: pd.Series[float]) -> None:
    assert mnq.index.equals(qqq.index)
    pd.DataFrame({"mnq": mnq, "qqq": qqq}).to_csv(
        out / "equity_comparison.csv", index_label="date"
    )
    yearly: list[dict[str, str | float]] = []
    for name, equity in (("mnq", mnq), ("qqq", qqq)):
        total = metrics(equity)
        dates = pd.DatetimeIndex(equity.index)
        total["cagr"] = (float(equity.iloc[-1]) / CASH) ** (
            365.25 / (dates[-1] - dates[0]).days
        ) - 1
        yearly.append({"strategy": name, "period": "Full", **total})
        prior = float(equity.iloc[0])
        for year, values in equity.iloc[1:].groupby(dates[1:].year):
            stats = metrics(
                pd.concat([pd.Series([prior], dtype=float), values], ignore_index=True)
            )
            yearly.append({"strategy": name, "period": str(year), **stats})
            prior = float(values.iloc[-1])
    pd.DataFrame(yearly).to_csv(out / "yearly_comparison.csv", index=False)


def run_demo(out: Path) -> DemoResult:
    out.mkdir(parents=True, exist_ok=True)
    sessions = X.sessions_in_range("2026-01-05", "2026-01-16")
    bars = []
    etf = []
    for n, day in enumerate(sessions):
        for b in range(26):
            dt = day + pd.Timedelta(hours=9, minutes=45 + b * 15)
            price = 26500 + n * 50 + 2 * max(0, b - 3)
            bars.append((dt, price, price + 1, price - 1, price + 0.25, 100))
        value = 500 + n * 2
        etf.append((day, value, value + 2, value - 1, value + 1, 100))
    dates = [X.previous_session(sessions[0]), *sessions]
    etf.insert(0, (dates[0], 499, 501, 498, 500, 100))
    mnq = pd.DataFrame(bars, columns=["dt", *FIELDS]).set_index("dt")
    qqq = pd.DataFrame(etf, columns=["dt", *FIELDS]).set_index("dt")
    result, _, fut_eq = replay(
        signals(mnq), mnq.close, None, 0.25, "demo_mnq", 5540, out
    )
    qqq_eq = qqq_replay(qqq, pd.Series(dtype=float), out)
    write_comparison(out, fut_eq, qqq_eq)
    return DemoResult(
        mnq_days=len(fut_eq) - 1,
        mnq_trades=result.entries,
        mnq_peak_lots=result.max_lots,
        qqq_days=len(qqq_eq) - 1,
    )


def run_history(inputs: Path, out: Path, allow_input_drift: bool) -> None:
    bars: dict[str, pd.DataFrame] = {}
    for name, expected, expected_replay in INPUT_DIGESTS:
        frame = load_prices(inputs / name)
        actual = normalized_digest(frame)
        if actual != expected and replay_digest(frame) == expected_replay:
            print(
                f"VOLUME REVISION {name}: timestamps, OHLC and volume presence match."
            )
        elif actual != expected:
            if not allow_input_drift:
                raise ValueError(
                    f"{name} input mismatch: {actual}; expected {expected}. "
                    "Use --allow-input-drift for an explicitly different data run."
                )
            print(f"DIFFERENT INPUT {name}: {actual} (reference {expected})")
        bars[name] = frame
    out.mkdir(parents=True, exist_ok=True)
    raw = bars["mnq_raw.csv"]
    raw = raw[pd.DatetimeIndex(raw.index) <= pd.Timestamp(CUTOFF)]
    if raw.index[0] >= pd.Timestamp(START) or raw.index[-1] != pd.Timestamp(CUTOFF):
        raise ValueError(
            "MNQ inputs must start before the first trading day and reach the frozen cutoff"
        )
    quarter = pd.read_csv(AUD / "roll_dates_rth.csv")
    delta = np.zeros(len(raw))
    dates = pd.DatetimeIndex(raw.index)
    for roll_day, gap in zip(
        quarter.roll_day.astype(str),
        quarter.excess_gap.to_numpy(dtype=float),
        strict=True,
    ):
        cutoff = pd.Timestamp(str(roll_day) + " 09:45:00")
        delta += np.asarray(dates < cutoff, dtype=float) * float(gap)
    adjusted = raw.copy()
    for col in FIELDS[:-1]:
        adjusted[col] += delta
    full = signals(adjusted)
    full = full[pd.DatetimeIndex(full.index) >= pd.Timestamp(START)]
    cases = (
        Scenario(name="mnq", margin=5540),
        Scenario(name="mnq_current_paper_margin", margin=4204),
        Scenario(name="mnq_higher_margin", margin=8310),
        Scenario(name="mnq_slip3", margin=5540, slip=3),
        Scenario(name="mnq_joint_stress", margin=8310, slip=3),
        Scenario(name="mnq_cap10", margin=5540, lot_cap=10),
        Scenario(name="mnq_raw_fills", margin=5540, raw_fills=True),
        Scenario(name="mnq_fresh_2026", margin=5540, fresh_2026=True),
    )
    results: list[dict[str, Any]] = []
    equities: dict[str, pd.Series[float]] = {}
    for case in cases:
        data = full
        if case.raw_fills:
            data = full.copy()
            data["stop"] += raw.close - full.close
            data[FIELDS] = raw[FIELDS]
        if case.fresh_2026:
            data = data[pd.DatetimeIndex(data.index) >= pd.Timestamp("2026-01-01")]
        result, trades, curve = replay(
            data,
            raw.close.reindex(data.index),
            case.lot_cap,
            case.slip,
            case.name,
            case.margin,
            out,
        )
        results.append(result.model_dump())
        equities[case.name] = curve
        if case.name == "mnq":
            trades.groupby(trades.entry_dt.dt.year)["size"].agg(
                ["count", "median", "max"]
            ).to_csv(out / "contracts_by_year.csv")
        print(
            f"{case.name}: {result.entries} entries, CAGR {result.cagr:.2%}, "
            f"drawdown {-result.max_daily_dd:.2%}, Sharpe {result.sharpe:.2f}",
            flush=True,
        )

    price = bars["qqq_raw.csv"]
    dates = pd.DatetimeIndex(price.index)
    price = price[(dates >= pd.Timestamp(ANCHOR)) & (dates <= pd.Timestamp(END))]
    assert price.index.equals(equities["mnq"].index), "MNQ and QQQ sessions must match"
    distribution = pd.read_csv(
        HERE / "qqq_dividends.csv", parse_dates=["ex_date"]
    ).set_index("ex_date")
    if not distribution.index.isin(price.index).all():
        raise ValueError("QQQ prices lack a distribution date")
    benchmark = qqq_replay(price, distribution.usd_per_share, out)
    write_comparison(out, equities["mnq"], benchmark)
    pd.DataFrame(results).to_csv(out / "mnq_sensitivity.csv", index=False)
    if not allow_input_drift:
        verify_reference(out)


def verify_reference(out: Path) -> None:
    for name in (
        "yearly_comparison.csv",
        "mnq_sensitivity.csv",
        "contracts_by_year.csv",
    ):
        actual = pd.read_csv(out / name)
        expected = pd.read_csv(HERE / "reference" / name)
        pd.testing.assert_frame_equal(
            actual[expected.columns], expected, check_dtype=False, atol=1e-7, rtol=1e-10
        )
    print("Reference annual, stress and contract-size outputs match.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=HERE / "work" / "inputs")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument(
        "--demo", action="store_true", help="run without market data or broker access"
    )
    parser.add_argument(
        "--allow-input-drift",
        action="store_true",
        help="allow and label substitute input data",
    )
    args = parser.parse_args()
    out = args.output_dir or HERE / "work" / ("demo" if args.demo else "results")
    try:
        if args.demo:
            print("Synthetic demonstration:", run_demo(out).model_dump_json())
        else:
            run_history(args.input_dir, out, args.allow_input_drift)
    except (ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Outputs: {out.resolve()}")


if __name__ == "__main__":
    main()
