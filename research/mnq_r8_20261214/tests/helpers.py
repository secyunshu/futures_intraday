"""Synthetic-feed helpers for the frozen test suite (no real market data needed)."""
from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import lab_engine  # noqa: E402
from common import label, spec, tick_units  # noqa: E402
from lab_engine import RunCfg, run_case  # noqa: E402

RTH = [f"{h:02d}:{m:02d}" for h in range(9, 16) for m in (45, 0, 15, 30)]
RTH = ["09:45"] + [f"{h:02d}:{m:02d}" for h in range(10, 16) for m in (0, 15, 30, 45)]
RTH = RTH[:25] + ["15:45", "16:00"]
B1_LABELS = ["07:15", "07:30", "07:45", "08:00", "08:15", "08:30", "08:45", "09:00", "09:30"]


def all_labels(first: str, last: str) -> list[str]:
    t = pd.Timestamp(f"2000-01-01 {first}")
    end = pd.Timestamp(f"2000-01-01 {last}")
    out = []
    while t <= end:
        out.append(t.strftime("%H:%M"))
        t += pd.Timedelta(minutes=15)
    return out


def make_bars(days: list[str], labels: list[str], close_fn, spread: float = 0.0) -> pd.DataFrame:
    rows = []
    for day in days:
        prev = None
        for lab in labels:
            c = float(close_fn(day, lab))
            o = prev if prev is not None else c
            rows.append({"dt": label(day, lab), "open": o, "high": max(o, c) + spread,
                         "low": min(o, c) - spread, "close": c, "volume": 1.0})
            prev = c
    return pd.DataFrame(rows).set_index("dt")


def _prices_to_tick(df: pd.DataFrame, tick: float) -> pd.DataFrame:
    out = df.copy()
    for c in ("open", "high", "low", "close"):
        out[c] = tick_units(out[c].to_numpy(float), tick)
    return out


def mnq_feed(bars: pd.DataFrame, *, lsig=None, lstop=None, regime=None) -> pd.DataFrame:
    tick = spec("MNQ")["tick"]
    raw = bars.copy()
    out = _prices_to_tick(raw, tick)
    out["rawclose"] = raw["close"].to_numpy(float)
    day = out.index.normalize()
    out["bn"] = out.groupby(day).cumcount().astype(float)
    out["sess"] = 1.0
    out["lsig"] = 0.0 if lsig is None else pd.Series(lsig).reindex(out.index).fillna(0.0).to_numpy()
    out["lstop"] = 0.0 if lstop is None else tick_units(
        pd.Series(lstop).reindex(out.index).fillna(0.0).to_numpy(float), tick)
    out["regime"] = 0.0 if regime is None else pd.Series(regime).reindex(out.index).fillna(0.0).to_numpy()
    rth = out[out.index.strftime("%H:%M").isin(["09:45", "10:00", "10:15", "10:30"])]
    hh = rth.groupby(rth.index.normalize())["close"].max()
    ll = rth.groupby(rth.index.normalize())["close"].min()
    # first-hour ORB is provided by caller via orbh1/orbl1 when needed
    out["orbh1"] = day.map(hh).astype(float).to_numpy()
    out["orbl1"] = day.map(ll).astype(float).to_numpy()
    return out


def leg_feed(bars: pd.DataFrame, instrument: str, *, trig=None, stoppx=None, exitflag=None,
             dayfirst=None) -> pd.DataFrame:
    tick = spec(instrument)["tick"]
    raw = bars.copy()
    out = _prices_to_tick(raw, tick)
    out["rawclose"] = raw["close"].to_numpy(float)
    idx = out.index
    out["trig"] = 0.0 if trig is None else pd.Series(trig).reindex(idx).fillna(0.0).to_numpy()
    out["stoppx"] = 0.0 if stoppx is None else pd.Series(stoppx).reindex(idx).fillna(0.0).to_numpy()
    out["exitflag"] = 0.0 if exitflag is None else pd.Series(exitflag).reindex(idx).fillna(0.0).to_numpy()
    if dayfirst is None:
        df = pd.DataFrame({"d": idx.normalize(), "x": 1.0}, index=idx)
        out["dayfirst"] = (df.groupby("d")["x"].cumcount() == 0).astype(float).to_numpy()
    else:
        out["dayfirst"] = pd.Series(dayfirst).reindex(idx).fillna(0.0).to_numpy()
    return out


def cfg(arm: str, mode: str, instrument: str, group: str, *, exit_label: str = "16:00",
        down_days=(), up_days=(), b0_state=None, b0_first_stop=None, missed=frozenset()) -> RunCfg:
    return RunCfg(mode=mode, arm=arm, instrument=instrument, group=group, leg_exit_label=exit_label,
                  down_days=frozenset(down_days), up_days=frozenset(up_days), b0_state=b0_state,
                  b0_first_stop=b0_first_stop, missed=missed, allow_b0=(mode != "legonly"))


def run(mnq: pd.DataFrame, leg: pd.DataFrame | None, c: RunCfg, **kw) -> dict:
    return run_case(mnq, leg, c, arm=c.arm, with_leg=leg is not None, **kw)


def days(n: int, start: str = "2021-01-04") -> list[str]:
    """Real XNYS full sessions (holidays/half-days excluded) for daily_equity marks."""
    import common

    sess = common.full_sessions()
    sel = sess[sess >= pd.Timestamp(start)][:n]
    return [d.strftime("%Y-%m-%d") for d in sel]


def frame(day: str, labels: list[str], rows: dict[str, tuple]) -> pd.DataFrame:
    """rows: label -> (open, high, low, close) or label -> close (flat bar)."""
    out = []
    prev = None
    for lab in labels:
        r = rows.get(lab)
        if r is None:
            if prev is None:
                prev = 100.0
            o = prev
            c = prev
            hi, lo = o + 1e-9, o - 1e-9
        elif isinstance(r, (int, float)):
            o = prev if prev is not None else float(r)
            c = float(r)
            hi, lo = max(o, c), min(o, c)
        else:
            o, hi, lo, c = r
        out.append({"dt": label(day, lab), "open": float(o), "high": float(hi),
                    "low": float(lo), "close": float(c), "volume": 1.0})
        prev = c
    return pd.DataFrame(out).set_index("dt")


def flat_mnq(day: str, labels: list[str], price: float = 100.0) -> pd.DataFrame:
    b = frame(day, labels, {})
    b[["open", "high", "low", "close"]] = price
    return mnq_feed(b, regime=pd.Series(0.0, index=b.index))
