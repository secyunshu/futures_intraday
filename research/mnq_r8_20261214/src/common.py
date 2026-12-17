"""Shared constants, data access and utilities for the MNQ R2 study (20261213).

Frozen protocol: ../PROTOCOL.md, ../config/frozen.json.
All heavy data lives in T/.research_cache; nothing here writes outside the run cache.
"""
from __future__ import annotations

import functools
import hashlib
import json
import math
from pathlib import Path
from typing import Any

import exchange_calendars as xc  # type: ignore[import-untyped]
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
RESEARCH = HERE.parent
REPO = RESEARCH.parents[1]          # R = T/futures_intraday
TRADES = REPO.parent                # T
CACHE_ROOT = TRADES / ".research_cache/mnq_r8_20261214"

FROZEN = json.loads((RESEARCH / "config/frozen.json").read_text())
INPUTS = json.loads((RESEARCH / "config/inputs.sha256.json").read_text())

CASH = float(FROZEN["cash"])
WINDOW = FROZEN["window"]
CONTRACTS = FROZEN["instruments"]
FIELDS = ["open", "high", "low", "close", "volume"]
RTH_FIRST = "09:45"
RTH_LAST = "16:00"
H_CACHE = TRADES / ".research_cache/futures_multimarket_orb_20261207"
L_CACHE = REPO / "research/live_readiness_20261212"
MNQ_EXT = TRADES / ".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv"
NQ_2019 = REPO / "data/nq_15m_2019_2020.csv"
MES_CSV = REPO / "data/MES_15m.csv"
AUD = REPO / "research/trend_lab/results/audit/out"
CALENDAR_CSV = REPO / "mnq-v11/sessions_full.csv"

MNQ_SOURCE_PATHS = {
    "mnq_ext": MNQ_EXT,
    "nq_2019": NQ_2019,
    "sessions_full": CALENDAR_CSV,
    "roll_gaps": REPO / "mnq-v11/roll_gaps.csv",
    "roll_schedule": REPO / "mnq-v11/roll_schedule.csv",
    "roll_dates_rth": AUD / "roll_dates_rth.csv",
    "trading_day_flags": AUD / "trading_day_flags.csv",
    "roll_dates": AUD / "roll_dates.csv",
}

LEVERAGE = float(FROZEN["leverage_cap"])
MARGIN_BUDGET = float(FROZEN["margin_budget"])
RISK_BUDGET = float(FROZEN["new_leg_risk_budget"])
COMMISSION = 1.25


# --------------------------------------------------------------------------- #
# hashing / io
# --------------------------------------------------------------------------- #
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def json_write(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=str) + "\n")


def fmt_float(value: Any, digits: int = 12) -> Any:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value
    if not math.isfinite(v):
        return "NA"
    return round(v, digits)


def verify_input_hashes() -> dict[str, str]:
    """Fail loudly if any frozen input file changed since the protocol freeze."""
    bad: dict[str, str] = {}
    for key, rec in INPUTS.items():
        path = TRADES / rec["path"]
        if not path.exists():
            bad[key] = "MISSING"
            continue
        got = sha256_file(path)
        if got != rec["sha256"]:
            bad[key] = f"{rec['sha256']} -> {got}"
    if bad:
        raise RuntimeError(f"frozen input hash mismatch: {bad}")
    return {k: v["sha256"] for k, v in INPUTS.items()}


# --------------------------------------------------------------------------- #
# calendar
# --------------------------------------------------------------------------- #
@functools.lru_cache(maxsize=1)
def xnys() -> Any:
    return xc.get_calendar("XNYS", start="2018-12-01", end="2026-12-15")


@functools.lru_cache(maxsize=1)
def full_sessions() -> pd.DatetimeIndex:
    """Canonical XNYS sessions whose close is exactly 16:00 ET (half-days excluded)."""
    cal = xnys()
    schedule = cal.schedule
    close = schedule["close"].dt.tz_convert("America/New_York")
    mask = (close.dt.hour == 16) & (close.dt.minute == 0)
    sess = pd.DatetimeIndex(schedule.index[mask]).normalize()
    return sess


@functools.lru_cache(maxsize=1)
def session_close_naive() -> pd.Series:
    """Map session (normalized date) -> naive ET 16:00 close timestamp."""
    cal = xnys()
    close = cal.schedule["close"].dt.tz_convert("America/New_York").dt.tz_localize(None)
    return pd.Series(close.to_numpy(), index=pd.DatetimeIndex(close.index).normalize())


def sessions_between(start: str, end: str) -> pd.DatetimeIndex:
    sess = full_sessions()
    return sess[(sess >= pd.Timestamp(start)) & (sess <= pd.Timestamp(end))]


def label(day: pd.Timestamp | str, hhmm: str) -> pd.Timestamp:
    """Bar end label for a session day at hhmm ET."""
    h, m = (int(x) for x in hhmm.split(":"))
    return pd.Timestamp(day).normalize() + pd.Timedelta(hours=h, minutes=m)


def open_time(hhmm: str) -> str:
    """Real event (bar open) time for a bar end label hhmm."""
    t = pd.Timestamp(f"2000-01-01 {hhmm}") - pd.Timedelta(minutes=15)
    return t.strftime("%H:%M")


# --------------------------------------------------------------------------- #
# instrument data
# --------------------------------------------------------------------------- #
def _clean_frame(df: pd.DataFrame, name: str) -> pd.DataFrame:
    df = df.copy()
    df = df.dropna(subset=FIELDS)
    df = df[df["low"] > 0]
    flat = (df["volume"] <= 0) & (df["high"] == df["low"]) & (df["open"] == df["close"])
    n_flat = int(flat.sum())
    df = df[~flat]
    df = df.sort_index()
    if df.index.has_duplicates:
        raise ValueError(f"{name}: duplicated bar timestamps")
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{name}: unsorted bars")
    df.attrs["dropped_flat_placeholders"] = n_flat
    return df


def load_instrument_raw(name: str) -> pd.DataFrame:
    """Raw 15m bars in naive ET (bar-end label). No session filtering."""
    if name == "MES":
        df = pd.read_csv(MES_CSV, parse_dates=["dt"]).set_index("dt")[FIELDS].astype(float)
        return _clean_frame(df, name)
    if name in ("MGC", "MCL", "M6E"):
        path = H_CACHE / f"{name}_app.json.gz"
        import gzip

        with gzip.open(path, "rt") as fh:
            payload = json.load(fh)
        raw = pd.DataFrame(payload["bars"])
        raw = raw.loc[~raw["is_blank"].fillna(False)]
        dt = (
            pd.to_datetime(raw["timestamp"], unit="s", utc=True)
            .dt.tz_convert("America/New_York")
            .dt.tz_localize(None)
        )
        out = pd.DataFrame(
            {
                "open": raw["open_price"].to_numpy(dtype=float),
                "high": raw["high_price"].to_numpy(dtype=float),
                "low": raw["low_price"].to_numpy(dtype=float),
                "close": raw["close_price"].to_numpy(dtype=float),
                "volume": raw["volume"].to_numpy(dtype=float),
            },
            index=pd.DatetimeIndex(dt.to_numpy(), name="dt"),
        )
        out = _clean_frame(out, name)
        listing = pd.Timestamp(CONTRACTS[name]["listing"])
        out = out[out.index >= listing]
        return out
    raise ValueError(f"unknown instrument {name}")


def instrument_ohlc(name: str) -> pd.DataFrame:
    """Cached raw frame accessor (parquet-free; process local)."""
    if not hasattr(instrument_ohlc, "_cache"):
        instrument_ohlc._cache = {}  # type: ignore[attr-defined]
    cache = instrument_ohlc._cache  # type: ignore[attr-defined]
    if name not in cache:
        cache[name] = load_instrument_raw(name)
    return cache[name]


def rth_bars(df: pd.DataFrame, first: str = RTH_FIRST, last: str = RTH_LAST) -> pd.DataFrame:
    hhmm = df.index.strftime("%H:%M")
    return df[(hhmm >= first) & (hhmm <= last)]


def session_bar_map(df: pd.DataFrame, labels: list[str]) -> dict[pd.Timestamp, dict[str, pd.Series]]:
    """session -> {label: bar row} for the requested labels."""
    sub = df[df.index.strftime("%H:%M").isin(labels)]
    out: dict[pd.Timestamp, dict[str, pd.Series]] = {}
    for ts, row in sub.iterrows():
        day = ts.normalize()
        out.setdefault(day, {})[ts.strftime("%H:%M")] = row
    return out


# --------------------------------------------------------------------------- #
# contract / tick helpers
# --------------------------------------------------------------------------- #
def spec(name: str) -> dict[str, float]:
    rec = CONTRACTS[name]
    return {
        "tick": float(rec["tick"]),
        "point_value": float(rec["point_value"]),
        "margin": float(rec["margin"]),
        "commission": float(rec["commission"]),
        "mult_tick": float(rec["tick"]) * float(rec["point_value"]),
    }


def to_tick(prices: np.ndarray | pd.Series | float, tick: float) -> Any:
    arr = np.asarray(prices, dtype=float) / tick
    return np.round(arr, 8) * tick / tick  # round to tick units


def tick_units(prices: Any, tick: float) -> np.ndarray:
    arr = np.asarray(prices, dtype=float)
    return np.round(arr / tick, 8)


def dollars_from_tick_units(units: Any, tick: float) -> np.ndarray:
    return np.asarray(units, dtype=float) * tick


# --------------------------------------------------------------------------- #
# H roll gate (verbatim from H/inputs.py gate) + sensitivity padding
# --------------------------------------------------------------------------- #
def roll_gate(name: str, dates: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Frozen H/inputs.py:67-77 roll-window exclusion."""
    d = pd.DatetimeIndex(dates)
    if name == "MGC":
        window = (d.month % 2 == 1) & (d.days_in_month - d.day < 10)
        window |= (d.month % 2 == 0) & (d.day <= 3)
    elif name == "MCL":
        window = (d.day >= 13) & (d.day <= 24)
    elif name in ("M6E", "MES"):
        window = (d.month % 3 == 0) & (d.day >= 8) & (d.day <= 20)
    else:
        raise ValueError(name)
    return d[~window]


def roll_gate_padded(name: str, dates: pd.DatetimeIndex, pad: int = 2) -> pd.DatetimeIndex:
    """Widen the excluded window by `pad` XNYS sessions on both sides."""
    if pad <= 0:
        return roll_gate(name, dates)
    cal = full_sessions()
    excluded = pd.DatetimeIndex(dates).difference(roll_gate(name, dates))
    if len(excluded) == 0:
        return pd.DatetimeIndex(dates)
    pos = cal.get_indexer(pd.DatetimeIndex(dates))
    keep = np.ones(len(dates), dtype=bool)
    ex_pos = cal.get_indexer(excluded)
    for p in ex_pos:
        if p < 0:
            continue
        for k in range(-pad, pad + 1):
            q = p + k
            if 0 <= q < len(cal):
                idx = np.where(pos == q)[0]
                keep[idx] = False
    return pd.DatetimeIndex(dates)[keep]


# --------------------------------------------------------------------------- #
# strategy sizing
# --------------------------------------------------------------------------- #
def new_leg_qty(equity: float, cash: float, price: float, stop: float, name: str,
                margin_mult: float = 1.0, commission_mult: float = 1.0,
                slip_mult: float = 1.0) -> tuple[int, dict[str, float]]:
    """Frozen 0.5%-risk sizing for a new leg.  Returns (qty, budget detail).

    R1.1 (REVIEW §3 item 3): one scenario config must drive the broker AND the
    budget/risk denominator.  `commission_mult`, `slip_mult` and `margin_mult`
    therefore scale `f`, `s` and `m` in every sizing cap, so the ex-ante planned
    risk stays <= 0.5% under the stressed cost scenario too.
    """
    s = spec(name)
    V = s["point_value"]
    m = s["margin"] * margin_mult
    f = s["commission"] * commission_mult
    slip = s["tick"] * slip_mult
    detail = {"equity": equity, "cash": cash, "price": price, "stop": stop, "V": V, "m": m, "f": f,
              "s": slip, "margin_mult": margin_mult, "commission_mult": commission_mult,
              "slip_mult": slip_mult}
    if not all(math.isfinite(x) for x in (equity, cash, price, stop)):
        return 0, detail
    if not (price > stop > 0) or equity <= 0 or cash <= 0:
        return 0, detail
    lev = LEVERAGE * equity / (price * V)
    mar = MARGIN_BUDGET * equity / (m + f)
    cash_lim = cash / (m + f)
    risk = RISK_BUDGET * equity / ((price - stop + 2 * slip) * V + 2 * f)
    qty = int(math.floor(min(lev, mar, cash_lim, risk)))
    detail.update({"lev_cap": lev, "margin_cap": mar, "cash_cap": cash_lim, "risk_cap": risk, "qty": qty})
    return max(qty, 0), detail


def planned_risk_pct(price: float, stop: float, qty: int, equity: float, name: str,
                     commission_mult: float = 1.0, slip_mult: float = 1.0) -> float:
    """Ex-ante planned stop risk as a share of signal-time equity (R1.1 audit)."""
    s = spec(name)
    f = s["commission"] * commission_mult
    slip = s["tick"] * slip_mult
    if not (equity > 0) or qty <= 0:
        return float("nan")
    return float(((price - stop + 2 * slip) * s["point_value"] + 2 * f) * qty / equity)


REQUIRED_LABELS = {
    "A": [f"{h:02d}:{m:02d}" for h in range(9, 17) for m in (45, 0, 15, 30)],
    "B": ["07:15", "07:30", "07:45", "08:00", "08:15", "08:30", "08:45", "09:00", "09:15", "09:30"],
}
REQUIRED_LABELS["A"] = sorted(x for x in REQUIRED_LABELS["A"] if "09:45" <= x <= "16:00")


def required_labels(group: str) -> list[str]:
    return list(REQUIRED_LABELS[group])


def first_complete_session(name: str) -> pd.Timestamp:
    """First eligible session at/after listing for which ALL required A-group bars exist.

    R1.1 (REVIEW §3 item 4): the instrument-start control must begin on the first
    *complete* tradable day, not merely the first listed day.
    """
    from datagate import eligible_sessions  # local import avoids a cycle

    sess = eligible_sessions(name)
    if len(sess) == 0:
        raise ValueError(f"{name}: no eligible sessions")
    df = instrument_ohlc(name)
    req = required_labels("A")
    hhmm = df.index.strftime("%H:%M")
    sub = df[hhmm.isin(req)]
    for day in sess:
        day = pd.Timestamp(day)
        got = set(pd.Index(sub.index[sub.index.normalize() == day]).strftime("%H:%M"))
        if set(req) <= got:
            return day
    raise ValueError(f"{name}: no session with all required bars")


def mnq_qty(equity: float, price: float, margin: float = 5540.0,
            commission: float = COMMISSION) -> int:
    """Frozen v1.1/v1.2 sizing (engine.size with cap=None).

    `commission` is only overridden by the alternate scenario-sized B0 ledger
    (R1.1 R2-column); the main frozen ledger always uses 1.25 to stay identical
    to the L baseline and to the original stress definition.
    """
    if not all(math.isfinite(v) and v > 0 for v in (equity, price)):
        return 0
    return int(
        min(
            math.floor(LEVERAGE * equity / (price * 2)),
            math.floor(MARGIN_BUDGET * equity / (margin + commission)),
        )
    )


# --------------------------------------------------------------------------- #
# git / environment record
# --------------------------------------------------------------------------- #
def source_head() -> str:
    import subprocess

    return subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()


def git_status_porcelain() -> str:
    import subprocess

    return subprocess.check_output(["git", "-C", str(REPO), "status", "--porcelain=v1"], text=True)


def run_id_now(prefix: str = "run") -> str:
    return f"{prefix}_{pd.Timestamp.now().strftime('%Y%m%d_%H%M%S')}"
