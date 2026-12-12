#!/usr/bin/env python3
"""F04: build the reviewed roll schedule and the 2019-2022 gap rows.

The main daily series is the frozen splice: NQ 15m (2019-01..2020-04) followed by
the MNQ 15m archive. Auditing that splice with the frozen RTH/QQQ method exposes
quarterly switches before 2022-09 that the old roll_gaps.csv table omitted; this
script rebuilds the full reviewed schedule (2019-2026) from the same inputs.
QQQ daily OHLC for 2019-2020 is fetched once (read-only App) into the git-ignored
cache; the committed outputs are the schedule and the gap values.
"""
from __future__ import annotations
import sys
from pathlib import Path
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/live_readiness_20261212"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "data"))
import roll_gap_review as rg  # noqa

TABLE = REPO / "research/trend_lab/results/audit/out/roll_dates_rth.csv"
OUT = REPO / "mnq-v11/roll_schedule.csv"
GAPS = REPO / "mnq-v11/roll_gaps.csv"


def qqq_ohlc() -> pd.DataFrame:
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / "qqq_daily_ohlc_2019.csv"
    if cache.exists():
        q = pd.read_csv(cache, parse_dates=["dt"])
    else:
        from futu_app import history
        res = history("US.QQQ", "day", begin="2018-12-01", end="2020-05-01", page=900, max_pages=4, rehab=1)
        if res.get("error"):
            raise SystemExit(f"QQQ fetch failed: {res['error']}")
        q = pd.DataFrame(res["bars"])
        q["dt"] = pd.to_datetime(q["time"])
        q = q.rename(columns={"open_price": "open", "close_price": "close"})[["dt", "open", "close"]]
        q.to_csv(cache, index=False)
    local = pd.read_csv(REPO / "data/qqq_daily_ohlc.csv", parse_dates=["dt"])
    q = pd.concat([q[["dt", "open", "close"]], local[["dt", "open", "close"]]]).drop_duplicates("dt").sort_values("dt")
    q["day"] = q.dt.dt.date
    return q.set_index("day")


def combined_rth():
    nq = pd.read_csv(REPO / "data/nq_15m_2019_2020.csv", parse_dates=["dt"])
    mnq = pd.read_csv(REPO.parent / ".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv", parse_dates=["dt"])
    nq, mnq = nq[nq.volume > 0], mnq[mnq.volume > 0]
    d = pd.concat([nq[nq.dt < mnq.dt.min()], mnq]).sort_values("dt")
    x = d.copy(); x["day"] = x.dt.dt.date; x["hm"] = x.dt.dt.strftime("%H:%M")
    return x[x.hm == "09:45"].groupby("day").first(), x[x.hm == "16:00"].groupby("day").last()


def main() -> None:
    first, last = combined_rth()
    q = qqq_ohlc()
    table = pd.read_csv(TABLE, parse_dates=["roll_day"])
    reviewed = {d.date() for d in table.roll_day}
    days = sorted(set(first.index) & set(last.index)); pos = {d: i for i, d in enumerate(days)}
    rows = []
    for y in range(2019, 2027):
        for m in (3, 6, 9, 12):
            exp = rg.third_friday(y, m).date()
            prior = [d for d in days if d <= exp]
            if not prior:
                continue
            exp = prior[-1]; i = pos[exp]; best = None
            for j in range(max(1, i - 6), i):
                d, p = days[j], days[j - 1]
                if d not in q.index or p not in q.index:
                    continue
                base = float(last.loc[p, "close"]); actual = float(first.loc[d, "open"]) - base
                expected = base * float(q.loc[d, "open"] / q.loc[p, "close"] - 1); excess = actual - expected
                if best is None or excess > best[1]:
                    best = (d, excess, excess / base * 100)
            if best is None:
                continue
            d, excess, pct = best
            if d in reviewed:
                canonical = float(table.loc[table.roll_day == pd.Timestamp(d), "excess_gap"].iloc[0])
                rows.append({"switch_date": d, "excess_gap": round(canonical, 10), "excess_pct": round(pct, 6),
                             "status": "reviewed_gap", "source": "roll_dates_rth.csv (reviewed)"})
            elif abs(pct) >= 0.3:
                rows.append({"switch_date": d, "excess_gap": round(excess, 10), "excess_pct": round(pct, 6),
                             "status": "reviewed_gap", "source": "new audit: NQ-MNQ splice; method_version=2026-12-12"})
            else:
                rows.append({"switch_date": d, "excess_gap": round(excess, 10), "excess_pct": round(pct, 6),
                             "status": "reviewed_no_gap", "source": "audit/RTH+NQ-MNQ splice; method_version=2026-12-12"})
    # The provider has not switched yet, so a pre-switch detection in the same
    # quarter is not a real switch; the pending CME record supersedes it.
    pending = pd.Timestamp("2026-12-14").date()
    pending_quarter = f"{pending.year}Q{(pending.month - 1) // 3 + 1}"
    rows = [r for r in rows if f"{r['switch_date'].year}Q{(r['switch_date'].month - 1) // 3 + 1}" != pending_quarter]
    rows.append({"switch_date": pending, "excess_gap": None, "excess_pct": None,
                 "status": "pending", "source": "CME roll date; gap must be reviewed after the switch"})
    sch = pd.DataFrame(rows).sort_values("switch_date").reset_index(drop=True)
    sch.to_csv(OUT, index=False)
    # rebuild roll_gaps.csv (full precision) from the reviewed_gap rows
    gaps = sch[sch.status == "reviewed_gap"][["switch_date", "excess_gap"]].copy()
    gaps.columns = ["roll_day", "excess_gap"]
    gaps.to_csv(GAPS, index=False, float_format="%.12f")
    print(sch.to_string(index=False))
    print(f"\nschedule rows={len(sch)} gaps={len(gaps)}")
    print(f"new gaps vs old table: {sorted(set(pd.to_datetime(gaps.roll_day).dt.date) - reviewed)}")


if __name__ == "__main__":
    main()
