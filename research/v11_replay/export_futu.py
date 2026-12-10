"""Export frozen inputs locally using the reader's authorized Futubull desktop app."""

from __future__ import annotations

import argparse
from importlib import import_module
from pathlib import Path
import sys
import time

import pandas as pd

from engine import FIELDS
from replay import (
    ANCHOR,
    CUTOFF,
    END,
    HERE,
    load_prices,
    normalized_digest,
    write_prices,
)

sys.path.insert(0, str(HERE.parents[1] / "data"))
history = import_module("futu_app").history


def request(symbol: str, period: str, begin: str, end: str) -> pd.DataFrame:
    result = history(symbol, period, begin=begin, end=end, page=900, max_pages=16)
    for _ in range(2):
        if "1007" not in str(result.get("error")):
            break
        time.sleep(31)
        result = history(symbol, period, begin=begin, end=end, page=900, max_pages=16)
    if result.get("error"):
        raise ValueError(f"{symbol} {begin}–{end}: {result['error']}")
    if not result.get("bars"):
        raise ValueError(f"{symbol} {begin}–{end}: no bars")
    bars = pd.DataFrame(result["bars"])
    bars["dt"] = pd.to_datetime(bars.time)
    bars = bars.rename(columns={f"{col}_price": col for col in FIELDS[:-1]})
    bars = bars.set_index("dt")[FIELDS]
    return bars.loc[
        bars.volume.gt(0) | bars.high.ne(bars.low) | bars.open.ne(bars.close)
    ]


def export_prices(out: Path, archive: Path | None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    if archive is None:
        bounds = [
            "2020-04-26",
            *pd.date_range("2020-07-01", "2026-10-01", freq="QS").strftime("%Y-%m-%d"),
            "2026-12-10",
        ]
        chunks = []
        for begin, end in zip(bounds[:-1], bounds[1:], strict=True):
            chunks.append(request("US.MNQmain", "15m", begin, end))
            print(f"MNQ {begin}–{end}: {len(chunks[-1])} rows", flush=True)
            time.sleep(1.2)
    else:
        old = load_prices(archive)
        dates = pd.DatetimeIndex(old.index)
        old = old[
            (dates >= pd.Timestamp("2020-04-26")) & (dates <= pd.Timestamp(CUTOFF))
        ]
        oldest_new_day = old.index[-1].strftime("%Y-%m-%d")
        recent = request("US.MNQmain", "15m", oldest_new_day, "2026-12-10")
        boundary = old.index[-1]
        if boundary not in recent.index:
            raise ValueError(
                f"fresh MNQ export is missing the archive boundary bar {boundary}"
            )
        # The archive's final bar could still be forming when it was saved.
        chunks = [old[old.index < boundary], recent[recent.index >= boundary]]
    mnq = pd.concat(chunks).sort_index(kind="stable")
    mnq = mnq[~mnq.index.duplicated(keep="last")]
    mnq = mnq[pd.DatetimeIndex(mnq.index) <= pd.Timestamp(CUTOFF)]
    mnq = mnq.loc[mnq.volume.gt(0) | mnq.high.ne(mnq.low) | mnq.open.ne(mnq.close)]
    qqq = request("US.QQQ", "day", ANCHOR, "2026-12-10")
    qqq = qqq[pd.DatetimeIndex(qqq.index) <= pd.Timestamp(END)]
    for name, bars in (("mnq_raw.csv", mnq), ("qqq_raw.csv", qqq)):
        write_prices(bars, out / name)
        print(
            f"{name}: {len(bars)} rows, SHA-256 {normalized_digest(bars.astype(float))}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=HERE / "work" / "inputs")
    parser.add_argument(
        "--mnq-base", type=Path, help="optional local, authorized MNQ archive to extend"
    )
    args = parser.parse_args()
    try:
        export_prices(args.output_dir, args.mnq_base)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
