"""Independent Python implementation of the frozen v1.2 daily gate (F01).

Canonical definition (must match mnq-v11/gate.go):
  * evaluation session D = first canonical XNYS session on/after the ET day;
  * exactly the 200 canonical sessions strictly before D, each with one valid
    16:00 close (finite, > 0); any missing session => UNKNOWN (never backfill);
  * roll adjustment when the real 16:00 close timestamp < 09:45 cutoff;
  * the last reviewed roll gap + quarterly roll schedule must cover D;
  * tri-state UP / DOWN (strictly greater than SMA200) / UNKNOWN.
"""
from __future__ import annotations
import math
import sys
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CALENDAR = REPO / "mnq-v11/sessions_full.csv"
ROLL_TABLE = REPO / "mnq-v11/roll_gaps.csv"
ROLL_SCHEDULE = REPO / "mnq-v11/roll_schedule.csv"
SMA = 200
UNKNOWN, UP, DOWN = "UNKNOWN", "UP", "DOWN"


class GateUnknown(Exception):
    pass


def load_calendar() -> pd.DatetimeIndex:
    return pd.DatetimeIndex(pd.to_datetime(pd.read_csv(CALENDAR, header=None)[0]))


def load_gaps() -> pd.DataFrame:
    g = pd.read_csv(ROLL_TABLE, parse_dates=["roll_day"]).sort_values("roll_day").reset_index(drop=True)
    if (g.excess_gap.isna() | ~g.excess_gap.map(math.isfinite)).any():
        raise ValueError("roll gaps contain non-finite values")
    if not g.roll_day.is_monotonic_increasing or g.roll_day.duplicated().any():
        raise ValueError("roll gaps not strictly increasing / duplicated")
    return g


def load_schedule() -> pd.DataFrame:
    s = pd.read_csv(ROLL_SCHEDULE, parse_dates=["switch_date"])
    if not s.switch_date.is_monotonic_increasing or s.switch_date.duplicated().any():
        raise ValueError("roll schedule not strictly increasing")
    if not s.status.isin(["reviewed_gap", "reviewed_no_gap", "pending"]).all():
        raise ValueError("roll schedule has unknown status")
    return s


def quarter_key(ts: pd.Timestamp) -> str:
    return f"{ts.year}Q{(ts.month - 1) // 3 + 1}"


def quarterly_expiries(window_start: pd.Timestamp, session: pd.Timestamp) -> list[pd.Timestamp]:
    out = []
    m = pd.Timestamp(year=window_start.year, month=window_start.month, day=1) - pd.DateOffset(months=1)
    while m <= session:
        if m.month % 3 == 0:
            expiry = third_friday(m.year, m.month)
            if not (expiry - pd.Timedelta(days=9) > session or expiry < window_start):
                out.append(expiry)
        m = m + pd.DateOffset(months=1)
    return out


def check_schedule(gaps: pd.DataFrame, schedule: pd.DataFrame, window_start: pd.Timestamp, session: pd.Timestamp) -> None:
    if schedule.switch_date.iloc[0] > window_start:
        raise GateUnknown("roll schedule does not cover the window start")
    by_quarter = schedule.switch_date.map(quarter_key).value_counts().to_dict()
    for expiry in quarterly_expiries(window_start, session):
        key = quarter_key(expiry)
        if by_quarter.get(key, 0) == 0:
            raise GateUnknown(f"roll schedule lacks a reviewed record for the {key} quarterly switch")
        if by_quarter[key] > 1:
            raise GateUnknown(f"roll schedule has duplicate records for the {key} quarterly switch")
    gap_days = set(gaps.roll_day.dt.normalize())
    for day in gap_days:
        match = schedule[schedule.switch_date.dt.normalize() == day]
        if len(match) != 1 or match.status.iloc[0] != "reviewed_gap":
            raise GateUnknown(f"orphan gap for {day.date()}")
    for r in schedule.itertuples():
        day = r.switch_date.normalize()
        if day <= window_start or day > session:
            continue
        if r.status == "pending":
            raise GateUnknown(f"roll schedule has a pending switch at {day.date()}; owner review required")
        if r.status == "reviewed_gap" and day not in gap_days:
            raise GateUnknown(f"reviewed switch {day.date()} is missing from roll gaps")
        if r.status == "reviewed_no_gap" and day in gap_days:
            raise GateUnknown(f"unexpected gap for reviewed switch {day.date()}")


def third_friday(year: int, month: int) -> pd.Timestamp:
    t = pd.Timestamp(year=year, month=month, day=1)
    return t + pd.Timedelta(days=(4 - t.day_of_week) % 7) + pd.Timedelta(days=14)


def next_roll_after(last: pd.Timestamp) -> pd.Timestamp:
    month = pd.Timestamp(year=last.year, month=last.month, day=1) + pd.DateOffset(months=3)
    return third_friday(month.year, month.month) - pd.Timedelta(days=4)


def evaluation_session(cal: pd.DatetimeIndex, now: pd.Timestamp) -> pd.Timestamp:
    today = pd.Timestamp(now.date())
    idx = cal.searchsorted(today, side="left")
    if idx >= len(cal):
        raise GateUnknown("calendar does not cover evaluation day")
    return cal[idx]


def expected_sessions(cal: pd.DatetimeIndex, session: pd.Timestamp) -> pd.DatetimeIndex:
    idx = cal.searchsorted(session, side="left")
    if idx >= len(cal) or cal[idx] != session:
        raise GateUnknown(f"session {session.date()} not in calendar")
    if idx < SMA:
        raise GateUnknown(f"calendar has only {idx} sessions before {session.date()}")
    return cal[idx - SMA:idx]


def adjusted_close(day: pd.Timestamp, close: float, gaps: pd.DataFrame) -> float:
    ct = pd.Timestamp(f"{day.date()} 16:00:00")
    delta = 0.0
    for roll_day, gap in zip(gaps.roll_day, gaps.excess_gap, strict=True):
        if ct < roll_day + pd.Timedelta(hours=9, minutes=45):
            delta += float(gap)
    return float(close) + delta


def state_for(daily: pd.Series, cal: pd.DatetimeIndex, gaps: pd.DataFrame, session: pd.Timestamp) -> dict:
    """Return {state, close, sma, delta, expected_as_of, reason}; UNKNOWN on any issue."""
    try:
        expected = expected_sessions(cal, session)
        check_schedule(gaps, load_schedule(), expected[0], session)
        missing = [s for s in expected if s not in daily.index]
        if missing:
            raise GateUnknown(f"missing complete session {missing[0].date()}")
        adj = []
        for s in expected:
            c = daily.loc[s]
            if not (math.isfinite(c) and c > 0):
                raise GateUnknown(f"invalid close at {s.date()}")
            adj.append(adjusted_close(s, c, gaps))
        sma = sum(adj) / SMA
        last = adj[-1]
        return {"state": UP if last > sma else DOWN, "close": last, "sma": sma,
                "delta": last - sma, "expected_as_of": expected[-1], "reason": ""}
    except GateUnknown as exc:
        return {"state": UNKNOWN, "close": float("nan"), "sma": float("nan"),
                "delta": float("nan"), "expected_as_of": None, "reason": str(exc)}
