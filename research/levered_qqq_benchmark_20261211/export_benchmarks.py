#!/usr/bin/env python3
"""Export split-adjusted daily bars for levered QQQ benchmarks (TQQQ, QLD).

Uses the locally logged-in Futubull desktop app (same authorized source as the
MNQ data). `rehab=1` is forward-adjusted so ETF splits no longer show up as
fake -50% days (TQQQ 2022-01-13, QLD 2021-05-25 / 2025-11-20).

Outputs go to a git-ignored research-cache directory.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DEFAULT_OUT = REPO.parent / ".research_cache/mnq_levered_qqq_benchmark_20261211/inputs"
SYMBOLS = {"tqqq_daily.csv": "US.TQQQ", "qld_daily.csv": "US.QLD", "qqq_daily.csv": "US.QQQ"}

sys.path.insert(0, str(REPO / "data"))


def export(symbol: str, begin: str, end: str) -> pd.DataFrame:
    from futu_app import history

    result = history(symbol, "day", begin=begin, end=end, page=900, max_pages=6, rehab=1)
    if result.get("error"):
        raise ValueError(f"{symbol}: {result['error']}")
    bars = pd.DataFrame(result["bars"])
    bars["dt"] = pd.to_datetime(bars["time"])
    bars = bars.set_index("dt").sort_index()
    out = pd.DataFrame(
        {
            "open": bars["open_price"].astype(float),
            "high": bars["high_price"].astype(float),
            "low": bars["low_price"].astype(float),
            "close": bars["close_price"].astype(float),
            "volume": bars["volume"].astype(float),
        }
    )
    out = out.dropna(subset=["open", "high", "low", "close"])
    out = out[out.volume.gt(0) | out.high.ne(out.low) | out.open.ne(out.close)]
    if (out[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError(f"{symbol}: non-positive price")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--begin", default="2020-01-01")
    ap.add_argument("--end", default="2026-12-12")
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    meta = {"exported_at_local": datetime.now().astimezone().isoformat(), "rehab": 1, "files": {}}
    for name, symbol in SYMBOLS.items():
        bars = export(symbol, args.begin, args.end)
        path = args.out_dir / name
        bars.to_csv(path, index_label="dt", float_format="%.9f")
        meta["files"][name] = {
            "symbol": symbol,
            "rows": len(bars),
            "first": str(bars.index[0]),
            "last": str(bars.index[-1]),
            "sha256": sha256(path.read_bytes()).hexdigest(),
        }
        print(f"{name}: {len(bars)} rows {bars.index[0]} .. {bars.index[-1]}")
    (args.out_dir / "meta.json").write_text(
        json.dumps(meta, indent=2, ensure_ascii=False) + "\n"
    )
    print(f"meta -> {args.out_dir / 'meta.json'}")


if __name__ == "__main__":
    main()
