"""Read-only access to the frozen v1.2 baseline (L).  Never writes back to L.

The only adaptation is a pure-function memoisation of ``gate_oracle.load_schedule``
(60x speed-up, identical semantics) and an in-process cache of the gate series.
"""
from __future__ import annotations

import functools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from common import (
    L_CACHE,
    MNQ_EXT,
    REPO,
    RESEARCH,
    TRADES,
    sha256_text,
    source_head,
)

for _p in (
    REPO / "research/v11_replay",
    REPO / "research/mirror_short_20261211",
    REPO / "research/trend_direction_20261211",
    L_CACHE,
):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import gate_oracle as _oracle  # noqa: E402
import run_v12_unified as _rv  # noqa: E402

# Pure-function memoisation: identical behaviour, avoids rereading the roll
# schedule CSV once per evaluation session (1,981 x 200 calls).
_oracle.load_schedule = functools.lru_cache(maxsize=1)(_oracle.load_schedule)


def raw_bars() -> pd.DataFrame:
    """L.load_bars on the frozen MNQ input (no adjustment)."""
    return _rv.load_bars(MNQ_EXT)


def adjusted() -> pd.DataFrame:
    return _rv.roll_adjust(raw_bars())


def build_feed_adj() -> pd.DataFrame:
    """L.build_feed: full 15m feed with lsig/lstop/ssig/sstop/bn/session, >= 2020-04-27."""
    return _rv.build_feed(adjusted())


def canonical_daily() -> pd.Series:
    return _rv.canonical_daily()


@functools.lru_cache(maxsize=1)
def regime_series() -> pd.Series:
    """Canonical d200 gate series: +1 UP / -1 DOWN / 0 UNKNOWN for every session."""
    import time

    t0 = time.time()
    out = _rv.d200_regime(canonical_daily())
    print(f"[mnq_baseline] gate series computed: {len(out)} sessions in {time.time() - t0:.1f}s", flush=True)
    return out


def regime_fingerprint() -> str:
    reg = regime_series()
    payload = "\n".join(f"{d.date()},{v}" for d, v in reg.items())
    return sha256_text(payload)


def run_l_baseline() -> tuple[dict, pd.DataFrame, pd.Series]:
    """P0: reproduce the frozen L baseline through L's own run_one (read-only)."""
    df = build_feed_adj()
    raw = raw_bars()
    reg = regime_series()
    row, trades, daily = _rv.run_one(df, raw.close, reg, "baseline")
    return row, trades, daily


def baseline_checksums() -> dict[str, str]:
    from common import sha256_file

    return {
        "baseline_daily_sha256": sha256_file(L_CACHE / "baseline_daily.csv"),
        "baseline_trades_sha256": sha256_file(L_CACHE / "baseline_trades.csv"),
        "summary_sha256": sha256_file(L_CACHE / "summary.csv"),
    }


# --------------------------------------------------------------------------- #
# P0 comparison
# --------------------------------------------------------------------------- #
FROZEN_EXPECT = {
    "daily_rows": 1667,
    "ending_equity": 471099.42074419215,
    "trades": 600,
    "next_0930": 429,
    "stop": 171,
    "opens_2022": 5,
    "net_sum": 421099.420744192,
    "fees": 25837.50,
    "cagr_pct": 40.27050678,
    "max_dd_pct": -22.09381414,
    "sharpe": 1.76789877,
}


def compare_baseline(trades: pd.DataFrame, daily: pd.Series, row: dict) -> dict:
    """Exact reproduction check against L/baseline_trades.csv & baseline_daily.csv."""
    import pandas as pd

    ref_d = pd.read_csv(L_CACHE / "baseline_daily.csv", index_col=0, parse_dates=True)["equity"]
    ref_t = pd.read_csv(L_CACHE / "baseline_trades.csv")
    out: dict = {"errors": []}

    def err(msg: str) -> None:
        out["errors"].append(msg)

    if len(daily) != len(ref_d):
        err(f"daily rows {len(daily)} != {len(ref_d)}")
    if len(trades) != len(ref_t):
        err(f"trade rows {len(trades)} != {len(ref_t)}")
    else:
        max_price = float(
            max(
                (trades["entry"] - ref_t["entry"]).abs().max(),
                (trades["exit"] - ref_t["exit"]).abs().max(),
                (trades["stop"] - ref_t["stop"]).abs().max(),
            )
        )
        out["max_price_diff"] = max_price
        if max_price > 1e-6:
            err(f"price diff {max_price}")
        max_net = float((trades["net"] - ref_t["net"]).abs().max())
        out["max_trade_net_diff"] = max_net
        if max_net > 0.01:
            err(f"trade net diff {max_net}")
        for col in ("signal_dt", "entry_dt", "exit_dt"):
            a = pd.to_datetime(trades[col]).to_numpy()
            b = pd.to_datetime(ref_t[col]).to_numpy()
            n = int((a != b).sum())
            out[f"{col}_mismatch"] = n
            if n:
                err(f"{col} mismatch {n}")
        for col in ("side", "sleeve", "reason"):
            n = int((trades[col].astype(str).to_numpy() != ref_t[col].astype(str).to_numpy()).sum())
            out[f"{col}_mismatch"] = n
            if n:
                err(f"{col} mismatch {n}")
        n = int((trades["size"].to_numpy().astype(np.int64) != ref_t["size"].to_numpy().astype(np.int64)).sum())
        out["size_mismatch"] = n
        if n:
            err(f"size mismatch {n}")
    common_idx = daily.index.intersection(ref_d.index)
    if len(common_idx) != len(ref_d):
        err(f"daily index mismatch {len(common_idx)} of {len(ref_d)}")
    max_daily = float((daily.reindex(ref_d.index) - ref_d).abs().max())
    out["max_daily_diff"] = max_daily
    if max_daily > 0.01:
        err(f"daily equity diff {max_daily}")
    # frozen scalars
    got = {
        "daily_rows": len(daily),
        "ending_equity": float(daily.iloc[-1]),
        "trades": len(trades),
        "next_0930": int((trades["reason"] == "NEXT_0930").sum()),
        "stop": int((trades["reason"] == "STOP").sum()),
        "opens_2022": int((pd.to_datetime(trades["entry_dt"]).dt.year == 2022).sum()),
        "net_sum": float(trades["net"].sum()),
        "fees": float(2 * 1.25 * trades["size"].sum()),
        "cagr_pct": float(row["cagr"]),
        "max_dd_pct": float(row["max_dd"]),
        "sharpe": float(row["sharpe"]),
    }
    out["measured"] = got
    tol = {"ending_equity": 0.01, "net_sum": 0.01, "fees": 0.01}
    for key, expected in FROZEN_EXPECT.items():
        got_v = got.get(key)
        if got_v is None:
            continue
        limit = tol.get(key, 1e-6)
        if abs(float(got_v) - float(expected)) > limit:
            err(f"{key}: {got_v} != {expected} (tol {limit})")
    out["ok"] = not out["errors"]
    return out


def directory_snapshot(paths: list[Path]) -> dict[str, str]:
    from common import sha256_file

    snap: dict[str, str] = {}
    for base in paths:
        for p in sorted(base.rglob("*")):
            if p.is_file() and "__pycache__" not in p.parts:
                snap[str(p)] = sha256_file(p)
    return snap


def write_snapshot(snap: dict[str, str], path: Path) -> None:
    path.write_text("\n".join(f"{h}  {k}" for k, h in sorted(snap.items())) + "\n")
