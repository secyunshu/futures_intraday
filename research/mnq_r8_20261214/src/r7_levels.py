"""R7 frozen L from per-bar candidate lsig (including gate-rejected candidates).

No B0 closed-trade table is used to decide which candidates exist.  For every
candidate bar (feed lsig>0) the level is built only from RTH bars at or before
the signal: ORB = max high of the four 09:45..10:30 bars of that session;
B = max high of the 78 RTH bars strictly before the signal bar.
"""
from __future__ import annotations
import numpy as np, pandas as pd

ORB_LABELS = ["09:45", "10:00", "10:15", "10:30"]


def candidate_levels(adj: pd.DataFrame, feed: pd.DataFrame) -> tuple[dict, pd.DataFrame]:
    rth = adj.between_time("09:45", "16:00")
    idx = rth.index
    cand = feed[feed["lsig"] > 0]
    rows = []
    for ts, row in cand.iterrows():
        ts = pd.Timestamp(ts)
        if ts not in idx:
            rows.append({"signal_dt": ts, "sleeve": "ORB" if row["lsig"] == 1 else "B", "L": np.nan, "close": np.nan,
                         "above": False, "reason": "bar_missing"})
            continue
        i = idx.get_loc(ts); close = float(rth.loc[ts, "close"])
        if row["lsig"] == 1:
            day = ts.normalize(); sub = rth[rth.index.normalize() == day]
            labs = sub[sub.index.strftime("%H:%M").isin(ORB_LABELS)]
            L = float(labs["high"].max()) if len(labs) == 4 else np.nan
            reason = "orb_first4" if len(labs) == 4 else "orb_missing"
            sleeve = "ORB"
        else:
            L = float(rth["high"].iloc[i - 78:i].max()) if i >= 78 else np.nan
            reason = "b_prior78" if i >= 78 else "b_missing"
            sleeve = "B"
        rows.append({"signal_dt": ts, "sleeve": sleeve, "L": L, "close": close,
                     "above": bool(np.isfinite(L) and close > L), "reason": reason})
    df = pd.DataFrame(rows)
    mp = {pd.Timestamp(r.signal_dt): float(r.L) for r in df.itertuples() if np.isfinite(r.L)}
    return mp, df
