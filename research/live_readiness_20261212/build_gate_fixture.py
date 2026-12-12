#!/usr/bin/env python3
"""Build the canonical gate parity fixture + an independent Python oracle (WP2).

Input: data/mnq_15m_full.csv (licensed, local only) + mnq-v11/sessions_full.csv +
research/trend_lab/results/audit/out/roll_dates_rth.csv.
Output (committed, small): mnq-v11/testdata/gate_daily_fixture.csv,
mnq-v11/testdata/gate_expected.csv, docs/live_readiness/WP2_PARITY.md evidence.
The oracle implements the frozen rule independently of Go: last 200 canonical
sessions < D, 16:00 closes, roll adjustment for close_timestamp < 09:45 cutoff.
"""
import hashlib
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "research/trend_direction_20261211"))
import prepare_trend_data as ptd  # noqa: E402

START = "2025-08-01"
OUT = REPO / "mnq-v11/testdata"


def main() -> None:
    raw = ptd.load_15m(REPO / "data/mnq_15m_full.csv")
    raw = raw[raw.volume > 0]
    closes = ptd.rth_daily(raw)
    closes = closes[closes.index >= pd.Timestamp(START)]
    canonical = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(REPO / "mnq-v11/sessions_full.csv", header=None)[0]))
    closes = closes[closes.index.isin(set(canonical))]
    gaps = pd.read_csv(REPO / "research/trend_lab/results/audit/out/roll_dates_rth.csv")
    gaps = gaps.sort_values("roll_day").reset_index(drop=True)

    def adjust(day: pd.Timestamp, raw_close: float) -> float:
        # frozen rule: adjust when the real 16:00 close is strictly before 09:45
        close_ts = pd.Timestamp(f"{day.date()} 16:00:00")
        delta = 0.0
        for roll_day, gap in zip(gaps.roll_day.astype(str), gaps.excess_gap.astype(float), strict=True):
            if close_ts < pd.Timestamp(f"{roll_day} 09:45:00"):
                delta += gap
        return raw_close + delta

    sessions = list(closes.index)
    rows = []
    for day in sessions:
        raw_close = round(float(closes.loc[day]), 2)  # fixture precision = test input
        rows.append({"session": day.strftime("%Y-%m-%d"), "close_time": f"{day.date()} 16:00:00",
                     "raw_close": raw_close})
    daily = pd.DataFrame(rows)
    daily.to_csv(OUT / "gate_daily_fixture.csv", index=False)

    by_session = daily.set_index("session")
    expected = []
    for d_str in daily.session:
        d = pd.Timestamp(d_str)
        pos = int(canonical.get_loc(d))
        if pos < 200:
            continue
        window_sessions = canonical[pos - 200:pos]
        if window_sessions[0] < pd.Timestamp(daily.session.iloc[0]):
            continue
        window = by_session.loc[[s_.strftime("%Y-%m-%d") for s_ in window_sessions]].reset_index()
        window = window[["session", "raw_close"]]
        adj = []
        h = hashlib.sha256()
        for _, r in window.iterrows():
            sd = pd.Timestamp(r.session)
            a = adjust(sd, float(r.raw_close))
            adj.append(a)
            h.update(f"{r.session},{float(r.raw_close):.10f},{a:.10f}\n".encode())
        sma = sum(adj) / 200
        last = adj[-1]
        expected.append({"evaluation_session": d.strftime("%Y-%m-%d"),
                         "expected_as_of": window.session.iloc[-1],
                         "close": f"{last:.10f}", "sma200": f"{sma:.10f}",
                         "delta": f"{last - sma:.10f}",
                         "state": "UP" if last > sma else "DOWN",
                         "data_hash": h.hexdigest()})
    exp = pd.DataFrame(expected)
    exp.to_csv(OUT / "gate_expected.csv", index=False)
    src = hashlib.sha256((REPO / "data/mnq_15m_full.csv").read_bytes()).hexdigest()
    cal = hashlib.sha256((REPO / "mnq-v11/sessions_full.csv").read_bytes()).hexdigest()
    print(f"fixture sessions={len(daily)} expected_days={len(exp)} window={START}..{daily.session.iloc[-1]}")
    print(f"source_sha256={src}")
    print(f"calendar_sha256={cal}")
    print(f"state_counts={exp.state.value_counts().to_dict()}")


if __name__ == "__main__":
    main()
