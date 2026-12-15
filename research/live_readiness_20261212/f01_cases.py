#!/usr/bin/env python3
"""F01 abnormal-input cases for the Python oracle (mirrors the Go unit tests)."""
from __future__ import annotations
import sys
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gate_oracle as oracle  # noqa


def main() -> None:
    cal, gaps = oracle.load_calendar(), oracle.load_gaps()
    base = pd.Series(10000.0 + 10.0 * i for i in range(len(cal)))
    base.index = cal
    d = pd.Timestamp("2026-12-11")
    # valid normal case
    ok = oracle.state_for(base, cal, gaps, d)
    assert ok["state"] in ("UP", "DOWN"), ok
    # missing latest session -> UNKNOWN
    r = oracle.state_for(base.drop(pd.Timestamp("2026-12-10")), cal, gaps, d)
    assert r["state"] == "UNKNOWN" and "missing complete session" in r["reason"], r
    # missing middle session -> UNKNOWN
    mid = cal[cal.searchsorted(d) - 100]
    r = oracle.state_for(base.drop(mid), cal, gaps, d)
    assert r["state"] == "UNKNOWN", r
    # invalid prices -> UNKNOWN
    last_used = pd.Timestamp("2026-12-10")
    for bad in (float("nan"), -1.0, 0.0):
        b = base.copy()
        b.loc[last_used] = bad
        r = oracle.state_for(b, cal, gaps, d)
        assert r["state"] == "UNKNOWN", (bad, r)
    # evaluation-day close present or absent must not change the state (PIT)
    d_close = pd.Timestamp("2026-12-11")
    with_day = base.copy()
    with_day.loc[d_close] = 12345.0
    assert oracle.state_for(with_day, cal, gaps, d)["state"] == ok["state"]
    without_day = base.drop(d_close, errors="ignore")
    assert oracle.state_for(without_day, cal, gaps, d)["state"] == ok["state"]
    # duplicate inputs are not representable in an indexed Series by contract;
    # Go covers conflicting duplicates (fails closed) and identical duplicates.
    # reviewed 2026-12-14 switch must now be valid
    r = oracle.state_for(base, cal, gaps, pd.Timestamp("2026-12-14"))
    assert r["state"] in ("UP", "DOWN"), r
    # an unregistered future switch -> UNKNOWN (2027Q1 has no reviewed record)
    r = oracle.state_for(base, cal, gaps, pd.Timestamp("2027-04-15"))
    assert r["state"] == "UNKNOWN" and "switch" in r["reason"], r
    print("F01 abnormal cases: PASS (normal/missing-latest/missing-middle/invalid-price/unreviewed-switch)")


if __name__ == "__main__":
    main()
