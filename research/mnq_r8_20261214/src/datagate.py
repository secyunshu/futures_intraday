"""P1 data gate: instrument coverage, roll exclusion, anomalies, eligible sessions.

Frozen rules: PROTOCOL.md section 4.  Writes coverage.csv / anomalies.json / hashes
under the run cache.  Never fills prices and never loads unknown pickles.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from common import (
    required_labels,
    AUD,
    CONTRACTS,
    H_CACHE,
    INPUTS,
    MES_CSV,
    RTH_FIRST,
    RTH_LAST,
    TRADES,
    WINDOW,
    full_sessions,
    instrument_ohlc,
    rth_bars,
    roll_gate,
    roll_gate_padded,
    sha256_file,
    source_head,
    spec,
)

EXT_FIRST = WINDOW["external_start"]
EXT_LAST = WINDOW["external_end"]
# label grids required by each arm family
A_LABELS = required_labels("A")
B1_LABELS = required_labels("B")


def ext_window() -> tuple[pd.Timestamp, pd.Timestamp]:
    return pd.Timestamp(EXT_FIRST), pd.Timestamp(EXT_LAST)


def instrument_window(name: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    start = max(pd.Timestamp(EXT_FIRST), pd.Timestamp(CONTRACTS[name]["listing"]))
    return start, pd.Timestamp(EXT_LAST)


def mnq_full_window() -> tuple[pd.Timestamp, pd.Timestamp]:
    """MNQ tradeable window for the C1 arm (full window through 2026-12-10)."""
    return pd.Timestamp(WINDOW["full_start"]), pd.Timestamp(WINDOW["full_end"])


def mnq_eligible_sessions(labels: list[str] | None = None) -> pd.DatetimeIndex:
    """Complete valid MNQ RTH sessions for the C1 arm (own instrument, not MGC).

    A session is eligible when every required RTH label is present, the OHLC row is
    valid, and the day is a real XNYS full session inside [full_start, full_end].
    The MNQ data extends to 2026-12-10, so C1 eligibility is NOT capped by the
    external-instrument end (2025-12-31).
    """
    import mnq_baseline as B  # local import keeps datagate import-light

    labels = list(labels or required_labels("A"))
    raw = B.raw_bars()
    start, end = mnq_full_window()
    raw = raw[(raw.index >= start) & (raw.index <= end)]
    hhmm = raw.index.strftime("%H:%M")
    sub = raw[hhmm.isin(labels)].copy()
    valid = ((sub["high"] >= sub[["open", "close"]].max(axis=1) - 1e-9)
             & (sub["low"] <= sub[["open", "close"]].min(axis=1) + 1e-9)
             & np.isfinite(sub["close"]) & (sub["close"] > 0))
    sub = sub[valid]
    sub["day"] = sub.index.normalize()
    sub["lab"] = sub.index.strftime("%H:%M")
    uniq = sub.drop_duplicates(["day", "lab"]).groupby("day").size()
    ok = pd.DatetimeIndex(sorted(uniq[uniq >= len(labels)].index))
    sess = full_sessions()
    ok = ok.intersection(pd.DatetimeIndex(sess))
    return pd.DatetimeIndex(sorted(d for d in ok if start.normalize() <= d <= end.normalize()))


def eligible_sessions(name: str, pad: int = 0) -> pd.DatetimeIndex:
    """Ex-ante session eligibility (no future bar-completeness look-ahead)."""
    start, end = instrument_window(name)
    sess = full_sessions()
    sess = sess[(sess >= start) & (sess <= end)]
    gated = roll_gate_padded(name, sess, pad) if pad else roll_gate(name, sess)
    return pd.DatetimeIndex(gated)


def presence_table(name: str, labels: list[str]) -> pd.DataFrame:
    df = instrument_ohlc(name)
    start, end = instrument_window(name)
    df = df[(df.index >= start) & (df.index <= end)]
    hhmm = df.index.strftime("%H:%M")
    sub = df[hhmm.isin(labels)]
    days = pd.DatetimeIndex(sub.index.normalize().unique())
    out = pd.DataFrame(False, index=days, columns=labels)
    for ts in sub.index:
        out.at[ts.normalize(), ts.strftime("%H:%M")] = True
    return out.sort_index()


def _invalid_ohlc(df: pd.DataFrame) -> int:
    hi = df[["open", "close", "low"]].max(axis=1)
    lo = df[["open", "close", "high"]].min(axis=1)
    return int(((df["high"] < hi - 1e-9) | (df["low"] > lo + 1e-9)).sum())


def required_label_coverage(name: str, labels: list[str]) -> dict:
    """Sessions where every required label exists, inside the eligible window."""
    start, end = instrument_window(name)
    df = instrument_ohlc(name)
    df = df[(df.index >= start) & (df.index <= end)]
    hhmm = df.index.strftime("%H:%M")
    sub = df[hhmm.isin(labels)]
    days = pd.DatetimeIndex(sub.index.normalize().unique())
    have = pd.DataFrame(False, index=days, columns=labels)
    for ts in sub.index:
        have.at[ts.normalize(), ts.strftime("%H:%M")] = True
    ok = set(have.index[have.all(axis=1)])
    sess = eligible_sessions(name)
    sess = sess[(sess >= start.normalize()) & (sess <= end.normalize())]
    return {"sessions_eligible": int(len(sess)),
            "sessions_with_all_required": int(len(ok)),
            "eligible_with_all_required": int(len([d for d in sess if d in ok])),
            "eligible_missing_required": [str(d.date()) for d in sess if d not in ok]}


def instrument_report(name: str) -> dict:
    df = instrument_ohlc(name)
    start, end = instrument_window(name)
    win = df[(df.index >= start) & (df.index <= end)]
    rth = rth_bars(win)
    days = pd.DatetimeIndex(rth.index.normalize().unique())
    counts = rth.groupby(rth.index.normalize()).size()
    sess = eligible_sessions(name)
    full = sessions_in(full_sessions(), start, end)
    # sessions with complete 26 RTH bars (diagnostic only; not used as early filter)
    complete = set(counts[counts == 26].index)
    missing = [d for d in full if d not in set(days)]
    incomplete = [d for d in full if d in set(days) and d not in complete]
    years = sorted({d.year for d in full})
    yearly = []
    for y in years:
        ys = full[full.year == y]
        have = sum(1 for d in ys if d in complete)
        yearly.append({"year": int(y), "sessions": int(len(ys)), "complete": int(have),
                       "complete_rate": float(have / len(ys)) if len(ys) else float("nan")})
    return {
        "instrument": name,
        "source": CONTRACTS[name]["source"],
        "sha256": source_sha(name),
        "rows_all": int(len(df)),
        "rows_window": int(len(win)),
        "rth_rows_window": int(len(rth)),
        "first_bar": str(df.index[0]) if len(df) else None,
        "last_bar": str(df.index[-1]) if len(df) else None,
        "window_first": str(start), "window_last": str(end),
        "sessions_in_window": int(len(full)),
        "sessions_with_any_rth": int(len(days)),
        "sessions_complete_26": int(len(complete)),
        "sessions_missing_entirely": [str(d.date()) for d in missing],
        "sessions_incomplete": [str(d.date()) for d in incomplete],
        "zero_volume_flat_dropped": int(df.attrs.get("dropped_flat_placeholders", 0)),
        "invalid_ohlc_rows": _invalid_ohlc(win),
        "duplicate_timestamps": int(df.index.duplicated().sum()),
        "eligible_sessions": int(len(sess)),
        "roll_excluded_sessions": int(len(full) - len(roll_gate(name, full))),
        # R1.1: reporting bug fixed -- eligible_after_roll_gate must be the actual
        # roll-gated session count, not the count of 26-bar complete sessions.
        "eligible_after_roll_gate": int(len(sess)),
        "sessions_complete_26": int(len(complete)),
        "yearly_complete_rate": yearly,
        "spec": spec(name),
        "data_quality_flags": [
            "PROXY_ONLY: continuous micro contract, no per-month contract data",
            "PROXY_ONLY: margin and fee are model assumptions, not broker evidence",
        ],
    }


def sessions_in(sess: pd.DatetimeIndex, start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    return sess[(sess >= start) & (sess <= end)]


def source_sha(name: str) -> str:
    rec = INPUTS.get({"MGC": "MGC_app", "MCL": "MCL_app", "M6E": "M6E_app", "MES": "MES_15m"}[name])
    return rec["sha256"] if rec else "UNKNOWN"


def mnq_item() -> dict:
    """MNQ input audit row (source of record is L; not gated here)."""
    return {
        "instrument": "MNQ",
        "source": "L_mnq_ext",
        "sha256": INPUTS["mnq_ext"]["sha256"],
        "rows_all": None,
        "first_bar": None,
        "last_bar": None,
        "spec": spec("MNQ"),
        "data_quality_flags": ["PROXY_ONLY: continuous roll-adjusted series from frozen L inputs"],
    }


def build(run_dir: Path) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    reports = []
    req_a = [f"{h:02d}:{m:02d}" for h in range(9, 17) for m in (45, 0, 15, 30)]
    req_a = sorted(x for x in req_a if "09:45" <= x <= "16:00")
    req_b = ["07:15", "07:30", "07:45", "08:00", "08:15", "08:30", "08:45", "09:00", "09:15", "09:30"]
    req_rows = []
    for name in ("MGC", "MCL", "M6E", "MES"):
        rec = instrument_report(name)
        rec["required_A"] = required_label_coverage(name, req_a)
        rec["required_B"] = required_label_coverage(name, req_b) if name == "MGC" else None
        reports.append(rec)
        sess = eligible_sessions(name)
        for y in rec["yearly_complete_rate"]:
            ys = sess[sess.year == y["year"]]
            rows.append({
                "instrument": name, "year": y["year"],
                "sessions_in_window": y["sessions"],
                "sessions_complete_26": y["complete"],
                "complete_rate": round(y["complete_rate"], 6),
                # corrected: actual roll-gated eligible sessions for that year
                "eligible_after_roll_gate": int(len(ys)),
            })
        for tag, cov in (("A26", rec["required_A"]), ("B10", rec["required_B"])):
            if cov is None:
                continue
            req_rows.append({"instrument": name, "group": tag, **cov,
                             "missing_labels": "|".join(cov["eligible_missing_required"])})
    pd.DataFrame(rows).to_csv(run_dir / "coverage.csv", index=False)
    anomalies = {
        "generated_from_head": source_head(),
        "inputs": {k: INPUTS[k]["sha256"] for k in INPUTS},
        "instruments": reports,
        "notes": [
            "M6E raw wall-clock lags America/New_York by 60 minutes; UTC timestamp is authoritative (verified all rows).",
            "MCL only from 2021-07-12 (CME micro WTI listing).",
            "Micro caches end 2025-12-31; external arms therefore end there.",
            "Half-days excluded because eligibility starts from canonical XNYS full sessions.",
            "Roll windows excluded verbatim from H/inputs.py:67-77; sensitivity pads +/-2 sessions.",
        ],
    }
    (run_dir / "data_anomalies.json").write_text(json.dumps(anomalies, indent=2, ensure_ascii=False, default=str) + "\n")
    pd.DataFrame(req_rows).to_csv(run_dir / "coverage_required.csv", index=False)

    # presence matrices (per arm family) for opportunity accounting
    for name in ("MGC", "MCL", "M6E", "MES"):
        pres = presence_table(name, sorted(set(A_LABELS) | set(B1_LABELS)))
        pres.to_csv(run_dir / f"presence_{name}.csv")
    return anomalies


if __name__ == "__main__":
    import sys

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/tmp/datagate_probe")
    print(json.dumps(build(out), indent=2, ensure_ascii=False)[:4000])
