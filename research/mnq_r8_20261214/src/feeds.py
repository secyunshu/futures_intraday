"""Feed builders R1.1: full-session bars, no future-availability lookahead.

R1.1 (REVIEW §3 items 1 and 2):
* A-group feeds carry **all 26** session bars 09:45..16:00, including the 15:45
  label (= 15:30-15:45 protection/valuation bar); B1 carries all 10 early bars
  07:15..09:30 including the 09:15 label.
* Signal construction never inspects a future bar.  The trigger is recorded on the
  signal bar; the engine fills on the next real bar.  There is no exit-bar
  backfill: scheduled exits are resolved by label time inside the engine, and a
  missing bar while holding is flagged instead of being silently replaced.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from common import FROZEN, WINDOW, instrument_ohlc, label, required_labels, spec, tick_units
from datagate import eligible_sessions

A_ORB = FROZEN["a_group"]["orb_labels"]
A_OBS = FROZEN["a_group"]["observe_labels"]
A_EXIT = FROZEN["a_group"]["exit_label"]
B1_ORB = FROZEN["b1"]["orb_labels"]
B1_OBS = FROZEN["b1"]["observe_labels"]
B1_EXIT = FROZEN["b1"]["exit_label"]
C1_ORB = FROZEN["c1"]["orb_labels"]


def arm_window(arm: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    w = FROZEN["arms"][arm]
    if w["window"] == "external":
        return pd.Timestamp(WINDOW["external_start"]), pd.Timestamp(WINDOW["external_end"])
    return pd.Timestamp(WINDOW["full_start"]), pd.Timestamp(WINDOW["full_end"])


def _scan_breakout(bars: dict[str, pd.Series], orb_labels: list[str], obs_labels: list[str]) -> dict:
    """A/B first-touch breakout scan using only bars that already exist.

    Missing observation bars are historical facts (a gap that already occurred at
    that time), never a look-ahead.  Entry/exit bar existence is deliberately NOT
    checked here: that decision belongs to the engine at fill time.
    """
    out = {"orb_ok": False, "outcome": "", "trig_label": None, "entry_label": None,
           "H": np.nan, "L": np.nan, "first_break_label": None, "missing_obs": []}
    if any(lab not in bars for lab in orb_labels):
        out["outcome"] = "DATA_MISSING_ORB"
        return out
    out["orb_ok"] = True
    H = max(float(bars[lab]["high"]) for lab in orb_labels)
    L = min(float(bars[lab]["low"]) for lab in orb_labels)
    out["H"], out["L"] = H, L
    for lab in obs_labels:
        if lab not in bars:
            out["missing_obs"].append(lab)
            out["outcome"] = "DATA_GAP_BEFORE_TRIGGER"
            return out
        c = float(bars[lab]["close"])
        if c < L:
            out["outcome"] = "ABANDONED_BREAKDOWN"
            out["first_break_label"] = lab
            return out
        if c > H:
            out["outcome"] = "TRIGGER"
            out["trig_label"] = lab
            break
    if out["trig_label"] is None:
        out["outcome"] = "NO_BREAKOUT"
        return out
    out["entry_label"] = (pd.Timestamp(f"2000-01-01 {out['trig_label']}")
                          + pd.Timedelta(minutes=15)).strftime("%H:%M")
    return out


def build_leg_feed(arm: str, pad: int = 0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Precompute the new-leg signal feed + per-session opportunity table."""
    cfg = FROZEN["arms"][arm]
    name = cfg["instrument"]
    s = spec(name)
    tick = s["tick"]
    start, end = arm_window(arm)
    if cfg["group"] == "A":
        orb, obs, exit_lab = A_ORB, A_OBS, A_EXIT
    elif cfg["group"] == "B":
        orb, obs, exit_lab = B1_ORB, B1_OBS, B1_EXIT
    else:
        raise ValueError(arm)
    need = required_labels(cfg["group"])

    sessions = eligible_sessions(name, pad)
    sessions = sessions[(sessions >= start.normalize()) & (sessions <= end.normalize())]
    df = instrument_ohlc(name)
    hhmm = df.index.strftime("%H:%M")
    sub = df[(df.index >= start) & (df.index <= end) & hhmm.isin(need)]

    bar_map: dict[pd.Timestamp, dict[str, pd.Series]] = {}
    for ts, row in sub.iterrows():
        bar_map.setdefault(ts.normalize(), {})[ts.strftime("%H:%M")] = row

    rows: list[dict] = []
    opp: list[dict] = []
    for day in sessions:
        bars = bar_map.get(day, {})
        missing = [lab for lab in need if lab not in bars]
        res = _scan_breakout(bars, orb, obs)
        trig_lab = res["trig_label"]
        stop_px = res["L"] if trig_lab else np.nan
        labs = sorted(bars)
        for i, lab in enumerate(labs):
            row = bars[lab]
            rows.append(
                {
                    "dt": label(day, lab),
                    "open": float(row["open"]) / tick,
                    "high": float(row["high"]) / tick,
                    "low": float(row["low"]) / tick,
                    "close": float(row["close"]) / tick,
                    "volume": float(row["volume"]),
                    "trig": 1.0 if lab == trig_lab else 0.0,
                    "stoppx": float(stop_px) if lab == trig_lab else 0.0,
                    "rawclose": float(row["close"]),
                    "dayfirst": 1.0 if i == 0 else 0.0,
                    "dataok": 0.0 if missing else 1.0,
                }
            )
        opp.append(
            {
                "arm": arm, "instrument": name, "session": str(day.date()),
                "session_eligible": 1, "required_bars": len(need),
                "missing_bars": len(missing), "missing_labels": "|".join(missing),
                "session_complete": int(not missing),
                "orb_ok": int(res["orb_ok"]), "orb_high": res["H"], "orb_low": res["L"],
                "outcome": res["outcome"], "signal_label": trig_lab,
                "entry_label": res["entry_label"], "exit_label_target": exit_lab,
            }
        )
    cols = ["open", "high", "low", "close", "volume", "trig", "stoppx", "rawclose",
            "dayfirst", "dataok"]
    feed = pd.DataFrame(rows).set_index("dt") if rows else pd.DataFrame(columns=cols)
    opportunity = pd.DataFrame(opp)
    return feed, opportunity


def build_mnq_feed(regime: pd.Series, end: pd.Timestamp | None, raw_close: pd.Series,
                   start: pd.Timestamp | None = None) -> pd.DataFrame:
    """MNQ B0 feed in tick units with first-hour ORB columns (original coords) for C1."""
    from mnq_baseline import build_feed_adj

    df = build_feed_adj()
    if end is not None:
        df = df[df.index <= end].copy()
    else:
        df = df.copy()
    if start is not None:
        df = df[df.index >= start].copy()
    # L sizes MNQ notional on the UNADJUSTED raw close; keep both coordinates.
    df["rawclose"] = raw_close.reindex(df.index).to_numpy(dtype=float)
    if not np.isfinite(df["rawclose"]).all():
        raise RuntimeError("raw_close does not cover the MNQ feed index")
    # first-hour ORB in ORIGINAL coordinates before the tick transform
    rth = df[df.index.strftime("%H:%M").isin(C1_ORB)]
    highs = rth.groupby(rth.index.normalize())["high"].max()
    lows = rth.groupby(rth.index.normalize())["low"].min()
    df["orbh1"] = df.index.normalize().map(highs).astype(float).to_numpy()
    df["orbl1"] = df.index.normalize().map(lows).astype(float).to_numpy()
    tick = spec("MNQ")["tick"]
    for col in ("open", "high", "low", "close"):
        df[col] = tick_units(df[col].to_numpy(dtype=float), tick)
    df["lstop"] = tick_units(df["lstop"].to_numpy(dtype=float), tick)
    df["regime"] = regime.reindex(df.index.normalize()).fillna(0.0).to_numpy()
    df["sess"] = df.pop("session")
    # Kept for compatibility/audit only; R1.1 exit logic resolves scheduled exits
    # by label time inside the engine (never by a pre-filled flag).
    df["exitflag"] = (df.index.strftime("%H:%M") == "16:00").astype(float)
    return df
