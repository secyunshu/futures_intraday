"""R6 frozen breakout levels L from the original RTH sequence (no future info)."""
from __future__ import annotations
import numpy as np, pandas as pd
import common, mnq_baseline as B

RTH_FIRST = "09:45"; RTH_LAST = "16:00"
ORB_LABELS = ["09:45", "10:00", "10:15", "10:30"]


def rth(adj: pd.DataFrame) -> pd.DataFrame:
    return adj.between_time(RTH_FIRST, RTH_LAST).copy()


def levels_for_signals(adj: pd.DataFrame, signals: pd.DataFrame) -> dict:
    r = rth(adj)
    idx = pd.Series(range(len(r)), index=r.index)
    out = {}
    for row in signals.itertuples():
        ts = pd.Timestamp(row.signal_dt); sleeve = str(row.sleeve)
        if ts not in r.index:
            out[ts] = {"L": np.nan, "reason": "signal_bar_missing", "close": np.nan}
            continue
        i = int(idx.loc[ts]); close = float(r.loc[ts, "close"])
        if sleeve == "ORB":
            day = ts.normalize(); sub = r[r.index.normalize() == day]
            labs = sub[sub.index.strftime("%H:%M").isin(ORB_LABELS)]
            L = float(labs["high"].max()) if len(labs) == 4 else np.nan
            reason = "orb_four_bars" if len(labs) == 4 else "orb_bars_missing"
        else:
            if i < 78: L = np.nan; reason = "b_prior78_missing"
            else:
                L = float(r["high"].iloc[i - 78:i].max()); reason = "b_prior78"
        out[ts] = {"L": L, "reason": reason, "close": close, "above": bool(close > L) if np.isfinite(L) else False}
    return out
