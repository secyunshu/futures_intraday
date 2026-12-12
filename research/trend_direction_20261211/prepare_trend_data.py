#!/usr/bin/env python3
"""Build point-in-time daily/weekly trend regimes for the direction-switch study.

Regime for a trading session D uses only information available before D:
  * daily filters: the previous completed session's close and moving averages
  * weekly filters: the last fully completed ISO week (week end strictly before D)
  * QQQ filters: the last QQQ session strictly before D

MNQ daily closes are spliced from the local 15m archive: NQ 2019-01..2020-04 as
warm-up (same Nasdaq-100 index level, E-mini continuous) then roll-adjusted MNQ.

Outputs (git-ignored research cache):
  mnq_daily.csv, mnq_weekly.csv, qqq_daily.csv, regimes.csv, meta.json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/mnq_trend_direction_20261211"
V11 = REPO / "research/v11_replay"
MNQ_EXT = REPO.parent / ".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv"
NQ_2019 = REPO / "data/nq_15m_2019_2020.csv"
DEFAULT_OUT = CACHE / "inputs"

sys.path.insert(0, str(V11))
sys.path.insert(0, str(REPO / "data"))

from engine import FIELDS, X  # noqa: E402


CANONICAL_SESSIONS = REPO / "mnq-v11/sessions_full.csv"


def rth_daily(bars: pd.DataFrame) -> pd.Series:
    """Canonical RTH daily close: exactly the 16:00 bar of a full NYSE session.

    Fixed 2026-12-12 (WP2/G04): the old implementation used the last bar inside
    the 09:45-16:00 window, so half-days supplied a 13:00 close and any missing
    16:00 bar silently reused an earlier bar. Now each session must carry exactly
    one 16:00:00 bar; half-days and CME-only sessions are excluded; conflicting
    duplicates fail closed.
    """
    rth = bars.between_time("09:45", "16:00")
    at16 = rth[rth.index.strftime("%H:%M") == "16:00"]
    if at16.empty:
        return pd.Series(dtype=float)

    def _one(values: pd.Series) -> float:
        uniq = values.unique()
        if len(uniq) != 1:
            raise ValueError(f"conflicting 16:00 closes for one session: {uniq[:3]}")
        return float(uniq[0])

    closes = at16.groupby(at16.index.normalize()).close.apply(_one)
    closes.index = pd.DatetimeIndex(closes.index).normalize()
    canonical = pd.to_datetime(pd.read_csv(CANONICAL_SESSIONS, header=None)[0])
    return closes[closes.index.isin(set(canonical))].sort_index()


def load_15m(path: Path) -> pd.DataFrame:
    return (
        pd.read_csv(path, parse_dates=["dt"])
        .set_index("dt")[FIELDS]
        .astype(float)
        .sort_index()
    )


def roll_adjust(raw: pd.DataFrame) -> pd.DataFrame:
    quarter = pd.read_csv(REPO / "research/trend_lab/results/audit/out/roll_dates_rth.csv")
    delta = np.zeros(len(raw))
    dates = pd.DatetimeIndex(raw.index)
    for roll_day, gap in zip(
        quarter.roll_day.astype(str), quarter.excess_gap.to_numpy(float), strict=True
    ):
        delta += (dates < pd.Timestamp(str(roll_day) + " 09:45:00")).astype(float) * float(gap)
    adj = raw.copy()
    for col in FIELDS[:-1]:
        adj[col] += delta
    return adj


def build_qqq_daily(out_dir: Path) -> pd.Series:
    try:
        from futu_app import history

        result = history("US.QQQ", "day", begin="2016-01-01", end="2026-12-12",
                         page=900, max_pages=8, rehab=1)
        if result.get("error"):
            raise ValueError(result["error"])
        bars = pd.DataFrame(result["bars"])
        bars["dt"] = pd.to_datetime(bars["time"])
        bars = bars.set_index("dt").sort_index()
        qqq = bars["close_price"].astype(float).dropna()
        qqq = qqq[qqq > 0]
        qqq.rename("close").to_csv(out_dir / "qqq_daily.csv", index_label="dt")
        print(f"QQQ daily exported: {len(qqq)} rows {qqq.index[0].date()} .. {qqq.index[-1].date()}")
        return qqq
    except Exception as exc:  # offline fallback uses the repo's daily file
        print(f"App export failed ({exc}); falling back to data/qqq_daily_ohlc.csv")
        qqq = pd.read_csv(REPO / "data/qqq_daily_ohlc.csv", parse_dates=["dt"]).set_index("dt").close
        qqq = qqq.sort_index()
        qqq.rename("close").to_csv(out_dir / "qqq_daily.csv", index_label="dt")
        return qqq.astype(float)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mnq", type=Path, default=MNQ_EXT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    raw = load_15m(args.mnq)
    adj = roll_adjust(raw)
    mnq_daily = rth_daily(adj)
    mnq_daily = mnq_daily[mnq_daily.index <= pd.Timestamp("2026-12-10")]

    nq_daily = rth_daily(load_15m(NQ_2019))
    nq_daily = nq_daily[nq_daily.index < mnq_daily.index[0]]
    daily = pd.concat([nq_daily, mnq_daily]).sort_index()
    daily = daily[~daily.index.duplicated(keep="last")]
    print(f"daily closes: {len(daily)} rows {daily.index[0].date()} .. {daily.index[-1].date()}")

    # completed ISO weeks: index = week end (Friday), value = last daily close
    weekly = daily.groupby(pd.DatetimeIndex(daily.index).to_period("W-FRI")).last()
    weekly.index = pd.DatetimeIndex(weekly.index.to_timestamp(how="end")).normalize()
    print(f"weekly closes: {len(weekly)} rows {weekly.index[0].date()} .. {weekly.index[-1].date()}")

    qqq = build_qqq_daily(args.out)
    qqq.index = pd.DatetimeIndex(qqq.index).normalize()

    sessions = mnq_daily.index  # evaluation sessions

    def last_before(series: pd.Series, day: pd.Timestamp) -> float:
        prior = series[series.index < day]
        return float(prior.iloc[-1]) if len(prior) else float("nan")

    daily_close_prev = pd.Series(
        [last_before(daily, d) for d in sessions], index=sessions
    )
    weekly_close_prev = pd.Series(
        [last_before(weekly, d) for d in sessions], index=sessions
    )
    qqq_close_prev = pd.Series(
        [last_before(qqq, d) for d in sessions], index=sessions
    )

    # moving averages are also computed only on data available before D
    def ma_prev(series: pd.Series, window: int, day: pd.Timestamp, kind: str = "sma") -> float:
        prior = series[series.index < day]
        if len(prior) < window:
            return float("nan")
        tail = prior.iloc[-window:]
        if kind == "sma":
            return float(tail.mean())
        ema = prior.ewm(span=window, adjust=False).mean()
        return float(ema.iloc[-1])

    def ema_prev(series: pd.Series, span: int, day: pd.Timestamp) -> float:
        prior = series[series.index < day]
        if len(prior) < span:
            return float("nan")
        return float(prior.ewm(span=span, adjust=False).mean().iloc[-1])

    def sign(close: float, ref: float) -> float:
        if not (np.isfinite(close) and np.isfinite(ref)):
            return 0.0
        return 1.0 if close > ref else -1.0

    rows = []
    for d in sessions:
        dc = last_before(daily, d)
        wc = last_before(weekly, d)
        qc = last_before(qqq, d)
        rows.append(
            {
                "d150": sign(dc, ma_prev(daily, 150, d)),
                "d200": sign(dc, ma_prev(daily, 200, d)),
                "demac": sign(
                    ema_prev(daily, 50, d), ema_prev(daily, 200, d)
                ),
                "w30": sign(wc, ma_prev(weekly, 30, d)),
                "w40": sign(wc, ma_prev(weekly, 40, d)),
                "q200": sign(qc, ma_prev(qqq, 200, d)),
            }
        )
    regimes = pd.DataFrame(rows, index=sessions)
    regimes["w30_d200"] = np.where(
        (regimes.w30 == 1) & (regimes.d200 == 1), 1.0, np.where(
            (regimes.w30 == -1) | (regimes.d200 == -1), -1.0, 0.0)
    )
    regimes.index.name = "session"
    print("\nregime availability / up-share over evaluation sessions:")
    for col in regimes.columns:
        col_series = regimes[col]
        print(
            f"  {col:9s} computable {float((col_series != 0).mean()):5.1%}  "
            f"up-share {float((col_series == 1).sum() / max((col_series != 0).sum(), 1)):5.1%}  "
            f"flips {int((col_series.diff().fillna(0) != 0).sum())}"
        )

    regimes.to_csv(args.out / "regimes.csv", index_label="session")
    daily.to_csv(args.out / "mnq_daily.csv", index_label="dt")
    weekly.to_csv(args.out / "mnq_weekly.csv", index_label="dt")
    meta = {
        "generated_at_local": datetime.now().astimezone().isoformat(),
        "mnq_15m_source": str(args.mnq),
        "evaluation_sessions": [str(sessions[0].date()), str(sessions[-1].date())],
        "sessions": int(len(sessions)),
        "daily_rows": int(len(daily)),
        "weekly_rows": int(len(weekly)),
        "qqq_rows": int(len(qqq)),
        "warmup_splice": f"NQ 2019-01..{str(nq_daily.index[-1].date())} spliced before MNQ",
        "pit_rule": "regime for session D uses only rows with date < D (daily/weekly/QQQ)",
    }
    (args.out / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n")
    print(f"\noutputs -> {args.out}")


if __name__ == "__main__":
    main()
