#!/usr/bin/env python3
"""F01: full-history Python/Go gate parity.

Builds the canonical daily close series once, has Go compute its gate state for
every evaluation session via gate_dump_test.go, computes the independent Python
oracle states on the same input, and compares them session by session.
"""
from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/live_readiness_20261212"
sys.path.insert(0, str(HERE))
import gate_oracle as oracle  # noqa: E402
import run_v12_unified as rvu  # noqa: E402

def main() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    daily = rvu.canonical_daily()
    daily = daily[daily.index <= pd.Timestamp("2026-12-10")]
    fixture = CACHE / "f01_daily.csv"
    pd.DataFrame({"session": daily.index.strftime("%Y-%m-%d"),
                  "close_time": [f"{d.date()} 16:00:00" for d in daily.index],
                  "raw_close": [f"{float(c):.2f}" for c in daily.values]}).to_csv(fixture, index=False)
    go_out = CACHE / "f01_go_states.csv"
    env = dict(os.environ, GATE_HISTORY_DAILY=str(fixture), GATE_HISTORY_OUT=str(go_out))
    subprocess.run(["go", "test", "-count=1", "-run", "TestGateHistoryDump", "./..."],
                   cwd=REPO/"mnq-v11", env=env, check=True, capture_output=True, text=True)
    go = pd.read_csv(go_out, parse_dates=["evaluation_session"])
    cal, gaps = oracle.load_calendar(), oracle.load_gaps()
    # Evaluation-date completeness: every canonical session in the replay range
    # must appear exactly once and in order.
    last = pd.Timestamp(daily.index.max())
    expected_dates = [s.strftime("%Y-%m-%d") for s in cal if pd.Timestamp("2020-04-27") <= s <= last]
    got_dates = go.evaluation_session.dt.strftime("%Y-%m-%d").tolist()
    if got_dates != expected_dates:
        missing = sorted(set(expected_dates) - set(got_dates))
        extra = sorted(set(got_dates) - set(expected_dates))
        raise SystemExit(f"evaluation date set mismatch: missing={missing[:5]} extra={extra[:5]}")
    # The oracle must consume exactly what Go received (fixture values at 2dp).
    fixed = pd.read_csv(fixture, parse_dates=["session"]).set_index("session")["raw_close"]
    daily = fixed
    rows = []
    for _, g in go.iterrows():
        d = g.evaluation_session
        py = oracle.state_for(daily, cal, gaps, d)
        rows.append(dict(evaluation_session=d.strftime("%Y-%m-%d"),
                         go_state=g.state, py_state=py["state"],
                         go_reason=g.reason or "", py_reason=py["reason"],
                         go_close=g.close, py_close=py["close"],
                         go_sma=g.sma200, py_sma=py["sma"]))
    cmp = pd.DataFrame(rows)
    mismatch = cmp[cmp.go_state != cmp.py_state]
    numeric = cmp[(cmp.go_state != "UNKNOWN") & (cmp.py_state != "UNKNOWN")]
    close_ok = ((numeric.go_close - numeric.py_close).abs() < 1e-6).all()
    sma_ok = ((numeric.go_sma - numeric.py_sma).abs() < 1e-6).all()
    cmp.to_csv(CACHE / "f01_parity_full.csv", index=False)
    mismatch.to_csv(HERE / "f01_parity_mismatches.csv", index=False)
    summary = dict(
        sessions=len(cmp),
        state_matches=int((cmp.go_state == cmp.py_state).sum()),
        mismatches=int(len(mismatch)),
        go_up=int((cmp.go_state == "UP").sum()), go_down=int((cmp.go_state == "DOWN").sum()),
        go_unknown=int((cmp.go_state == "UNKNOWN").sum()),
        py_up=int((cmp.py_state == "UP").sum()), py_down=int((cmp.py_state == "DOWN").sum()),
        py_unknown=int((cmp.py_state == "UNKNOWN").sum()),
        numeric_close_equal=bool(close_ok), numeric_sma_equal=bool(sma_ok),
        mismatch_dates=mismatch.evaluation_session.tolist(),
    )
    (HERE / "f01_parity_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    if len(mismatch):
        print(mismatch.head(10).to_string(index=False))
        raise SystemExit(1)
    if not (close_ok and sma_ok):
        raise SystemExit("numeric close/SMA parity failed")

if __name__ == "__main__":
    main()
