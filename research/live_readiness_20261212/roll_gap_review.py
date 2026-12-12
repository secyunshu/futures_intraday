#!/usr/bin/env python3
"""Roll-gap review helper (WP2/G05).

Recomputes a quarterly main-contract excess gap with the frozen audit method
(RTH 09:45 open vs prior 16:00 close, QQQ-adjusted), validates the method on
the historical roll table, and prepares the review row for the next switch.

The script never edits mnq-v11/roll_gaps.csv: the owner must review the evidence
and update the table (see docs/live_readiness/ROLL_GAP_REVIEW_TEMPLATE.md).
"""
from __future__ import annotations
import argparse, hashlib, json, sys
from pathlib import Path
import numpy as np, pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
DATA = REPO / "data"
ROLL_TABLE = REPO / "research/trend_lab/results/audit/out/roll_dates_rth.csv"


def load_main(path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    d = pd.read_csv(path, parse_dates=["dt"])
    d = d[d.volume > 0].sort_values("dt").reset_index(drop=True)
    x = d.copy()
    x["day"] = x.dt.dt.date
    x["hm"] = x.dt.dt.strftime("%H:%M")
    first = x[x.hm == "09:45"].groupby("day").first()
    last = x[x.hm == "16:00"].groupby("day").last()
    return first, last


def load_qqq(path: Path = DATA / "qqq_daily_ohlc.csv") -> pd.DataFrame:
    q = pd.read_csv(path, parse_dates=["dt"])
    q["day"] = q.dt.dt.date
    return q.set_index("day")


def third_friday(y: int, m: int) -> pd.Timestamp:
    t = pd.Timestamp(year=y, month=m, day=1)
    return t + pd.Timedelta(days=(4 - t.day_of_week) % 7) + pd.Timedelta(days=14)


def detect(first: pd.DataFrame, last: pd.DataFrame, q: pd.DataFrame) -> pd.DataFrame:
    days = sorted(set(first.index) & set(last.index))
    pos = {d: i for i, d in enumerate(days)}
    rows = []
    for y in range(2020, 2027):
        for m in (3, 6, 9, 12):
            exp = third_friday(y, m).date()
            prior = [d for d in days if d <= exp]
            if not prior:
                continue
            exp = prior[-1]
            i = pos[exp]
            best = None
            for j in range(max(1, i - 6), i):
                d, p = days[j], days[j - 1]
                if d not in q.index or p not in q.index:
                    continue
                base = float(last.loc[p, "close"])
                actual = float(first.loc[d, "open"]) - base
                expected = base * float(q.loc[d, "open"] / q.loc[p, "close"] - 1)
                excess = actual - expected
                if best is None or excess > best["excess_gap"]:
                    best = {"expiry": exp, "roll_day": d, "prev_day": p, "base_close": base,
                            "actual_gap": actual, "expected_gap": expected,
                            "excess_gap": excess, "excess_pct": excess / base * 100}
            if best and best["excess_pct"] >= 0.3:
                rows.append(best)
    return pd.DataFrame(rows)


def evidence(first, last, q, roll_day, prev_day) -> dict:
    sym = "US.MNQmain"
    base = float(last.loc[prev_day, "close"])
    actual = float(first.loc[roll_day, "open"]) - base
    qqq_ret = float(q.loc[roll_day, "open"] / q.loc[prev_day, "close"] - 1)
    expected = base * qqq_ret
    excess = actual - expected
    return {
        "roll_day": str(roll_day), "prev_day": str(prev_day), "symbol": sym,
        "prev_close": base, "roll_open": float(first.loc[roll_day, "open"]),
        "actual_gap": round(actual, 6), "qqq_ret": round(qqq_ret, 8),
        "expected_gap": round(expected, 6), "excess_gap": round(excess, 6),
        "excess_pct": round(excess / base * 100, 6),
        "prev_close_ts": str(last.loc[prev_day, "dt"]),
        "roll_open_ts": str(first.loc[roll_day, "dt"]),
        "method": "audit/RTH: 09:45 open - prior 16:00 close - base*QQQ_gap; method_version=2026-12-12",
        "available_at": str(first.loc[roll_day, "dt"]),
    }


def load_from_app(roll_day: str):
    """Fetch the switch window from Futu App (read-only history) for a live review."""
    import time
    sys.path.insert(0, str(REPO / "data"))
    from futu_app import history
    d = pd.Timestamp(roll_day)
    begin, end = (d - pd.Timedelta(days=25)).strftime("%Y-%m-%d"), (d + pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    res = history("US.MNQmain", "15m", begin=begin, end=end, page=900, max_pages=8, rehab=0)
    if res.get("error"):
        raise SystemExit(f"App history failed: {res['error']}")
    b = pd.DataFrame(res["bars"])
    b["dt"] = pd.to_datetime(b["time"])
    b = b.rename(columns={"open_price": "open", "high_price": "high", "low_price": "low", "close_price": "close"})
    b = b[b.volume > 0].sort_values("dt").reset_index(drop=True)
    x = b.copy(); x["day"] = x.dt.dt.date; x["hm"] = x.dt.dt.strftime("%H:%M")
    first = x[x.hm == "09:45"].groupby("day").first()
    last = x[x.hm == "16:00"].groupby("day").last()
    qres = history("US.QQQ", "day", begin=(d - pd.Timedelta(days=40)).strftime("%Y-%m-%d"),
                   end=end, page=900, max_pages=4, rehab=1)
    if qres.get("error"):
        raise SystemExit(f"App QQQ history failed: {qres['error']}")
    q = pd.DataFrame(qres["bars"])
    q = q.rename(columns={"open_price": "open", "close_price": "close"})
    q["day"] = pd.to_datetime(q["time"]).dt.date
    q = q.set_index("day")
    return first, last, q


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(DATA / "mnq_15m_full.csv"))
    ap.add_argument("--date", help="review a specific roll day (YYYY-MM-DD)")
    ap.add_argument("--fetch", action="store_true", help="fetch the switch window from Futu App instead of local CSV")
    ap.add_argument("--out", default=str(HERE / "roll_gap_validation.csv"))
    args = ap.parse_args()
    if args.fetch:
        if not args.date:
            raise SystemExit("--fetch requires --date")
        first, last, q = load_from_app(args.date)
    else:
        first, last = load_main(Path(args.data))
        q = load_qqq()
    table = pd.read_csv(ROLL_TABLE, parse_dates=["roll_day", "prev_day"])
    table["roll_day"] = table.roll_day.dt.date

    if args.date:
        d = pd.Timestamp(args.date).date()
        prev = max(x for x in last.index if x < d)
        if d not in first.index or prev not in q.index or d not in q.index:
            raise SystemExit(f"data does not cover {args.date}/QQQ for this review (history may not be available yet)")
        row = evidence(first, last, q, d, prev)
        print(json.dumps(row, indent=2))
        return

    rows = detect(first, last, q)
    cmp = table[["expiry", "roll_day", "excess_gap"]].merge(
        rows[["roll_day", "excess_gap"]], on="roll_day", how="inner", suffixes=("_table", "_recomputed"))
    cmp["diff"] = cmp.excess_gap_recomputed - cmp.excess_gap_table
    cmp["ok"] = cmp["diff"].abs() < 0.5
    cmp.to_csv(args.out, index=False)
    print(cmp.round(4).to_string(index=False))
    print(f"\nvalidated {int(cmp.ok.sum())}/{len(cmp)} rolls; max |diff| = {cmp['diff'].abs().max():.4f} pts")
    print(f"source sha256 = {hashlib.sha256(Path(args.data).read_bytes()).hexdigest()}")
    print("\nnext review (dry-run, after the switch data is available):")
    print(f"  python {Path(__file__).name} --date 2026-12-14")


if __name__ == "__main__":
    main()
