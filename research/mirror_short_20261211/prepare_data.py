#!/usr/bin/env python3
"""Extend the frozen licensed MNQ input to the latest completed session.

The frozen MNQ v1.1 package ships an authorized local input ending 2026-12-09
16:00 ET (SHA-256 b2e8ed5c...). This script requests only the fresh tail from
the locally logged-in Futubull desktop app (same source and symbol as the
archive: US.MNQmain, 15m, bar label = bar end, New York time), verifies the
overlap bar-for-bar, and writes `mnq_ext.csv` plus a digest record.

It never overwrites the frozen package inputs and writes only under a
git-ignored research-cache directory by default.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pandas as pd

FIELDS = ["open", "high", "low", "close", "volume"]
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_ARCHIVE = (
    REPO.parent
    / ".research_cache/mnq_github_release_20261210/authorized_inputs/mnq_raw.csv"
)
DEFAULT_OUT = REPO.parent / ".research_cache/mnq_mirror_short_20261211/inputs"
ARCHIVE_SHA = "b2e8ed5c24f4423fdb125bc17609a48b27bf1050813fbef8815c62495151c368"

sys.path.insert(0, str(REPO / "data"))


def normalized_digest(bars: pd.DataFrame) -> str:
    payload = bars.to_csv(
        index_label="dt", float_format="%.9f", lineterminator="\n"
    ).encode()
    return sha256(payload).hexdigest()


def load_bars(path: Path) -> pd.DataFrame:
    bars = pd.read_csv(path, parse_dates=["dt"]).set_index("dt")[FIELDS].astype(float)
    if not isinstance(bars.index, pd.DatetimeIndex) or bars.index.tz is not None:
        raise ValueError(f"{path}: expected timezone-naive New York bar labels")
    if not (bars.index.is_monotonic_increasing and bars.index.is_unique):
        raise ValueError(f"{path}: unsorted or duplicated timestamps")
    if not bars.notna().all().all():
        raise ValueError(f"{path}: missing values")
    if (
        (bars[["open", "high", "low", "close"]] <= 0).any().any()
        or (bars.volume < 0).any()
        or (bars.high < bars[["open", "close", "low"]].max(axis=1)).any()
        or (bars.low > bars[["open", "close", "high"]].min(axis=1)).any()
    ):
        raise ValueError(f"{path}: invalid OHLC/volume")
    return bars


def request_tail(begin: str, end: str) -> pd.DataFrame:
    from futu_app import history  # local App OpenAPIHost wrapper

    result = history("US.MNQmain", "15m", begin=begin, end=end, page=900, max_pages=16)
    if result.get("error"):
        raise ValueError(f"US.MNQmain {begin}-{end}: {result['error']}")
    bars = pd.DataFrame(result["bars"])
    if bars.empty:
        raise ValueError("App returned no bars")
    bars["dt"] = pd.to_datetime(bars["time"])
    bars = bars.rename(columns={f"{col}_price": col for col in FIELDS[:-1]})
    bars = bars.set_index("dt")[FIELDS].astype(float)
    # The App fills the requested calendar grid with NaN OHLC placeholders for
    # bars that do not exist yet; drop them before any comparison.
    bars = bars.dropna(subset=["open", "high", "low", "close"])
    bars = bars.loc[
        bars.volume.gt(0) | bars.high.ne(bars.low) | bars.open.ne(bars.close)
    ]
    return bars.sort_index()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=DEFAULT_ARCHIVE)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--begin", default="2026-12-08")
    parser.add_argument("--end", default="2026-12-12")
    args = parser.parse_args()

    archive = load_bars(args.archive)
    digest = normalized_digest(archive)
    if digest != ARCHIVE_SHA:
        raise SystemExit(f"archive digest {digest} != frozen {ARCHIVE_SHA}")
    boundary = archive.index[-1]
    print(f"archive: {len(archive)} bars, {archive.index[0]} -> {boundary}, SHA {digest}")

    fresh = request_tail(args.begin, args.end)
    # Bar labels are New York wall-clock; compare against New York wall-clock now.
    from zoneinfo import ZoneInfo

    now_et = pd.Timestamp(datetime.now(ZoneInfo("America/New_York"))).tz_localize(None)
    fresh = fresh[fresh.index <= now_et]
    print(f"fresh:   {len(fresh)} bars, {fresh.index[0]} -> {fresh.index[-1]}")

    overlap = fresh.index.intersection(archive.index)
    if len(overlap) < 50:
        raise SystemExit(f"only {len(overlap)} overlapping bars; refusing to splice")
    left = archive.loc[overlap]
    right = fresh.loc[overlap]
    delta = (left - right).abs().max().max()
    if delta > 1e-9:
        raise SystemExit(f"overlap mismatch: max abs diff {delta}")
    print(f"overlap: {len(overlap)} bars identical (max abs diff {delta:.2e})")

    tail = fresh[fresh.index > boundary]
    if tail.empty:
        raise SystemExit("no fresh bars beyond the archive boundary")
    if not fresh.notna().all().all():
        raise SystemExit("fresh bars contain missing values")
    extended = pd.concat([archive, tail]).sort_index()
    if not (extended.index.is_monotonic_increasing and extended.index.is_unique):
        raise SystemExit("spliced series is unsorted or has duplicates")
    ext_digest = normalized_digest(extended)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    target = args.out_dir / "mnq_ext.csv"
    extended.to_csv(target, index_label="dt", float_format="%.9f")
    meta = {
        "archive": str(args.archive),
        "archive_sha256": digest,
        "archive_last_bar": str(boundary),
        "fresh_request": {"begin": args.begin, "end": args.end, "bars": len(fresh)},
        "overlap_bars": len(overlap),
        "overlap_max_abs_diff": float(delta),
        "appended_bars": len(tail),
        "extended_bars": len(extended),
        "extended_first_bar": str(extended.index[0]),
        "extended_last_bar": str(extended.index[-1]),
        "extended_sha256": ext_digest,
        "exported_at_local": datetime.now().astimezone().isoformat(),
    }
    (args.out_dir / "mnq_ext_meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n"
    )
    print(f"appended {len(tail)} bars -> {target}")
    print(json.dumps(meta, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
