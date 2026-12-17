"""PIT R5 state construction: V/D/VD from prior complete days, I from current path."""
from __future__ import annotations
import numpy as np, pandas as pd
import common, mnq_baseline as B

LABELS = common.required_labels("A")
OPEN_LABEL = "09:45"   # physical 09:30 open
CLOSE_LABEL = "16:00"


def day_bars(raw: pd.DataFrame, day) -> dict:
    day = pd.Timestamp(day).normalize()
    sub = raw[(raw.index >= day) & (raw.index < day + pd.Timedelta(days=1))]
    return {ts.strftime("%H:%M"): row for ts, row in sub.iterrows()}


def complete_days(raw, sessions):
    """Full 26-label 16:00 days only; half-days/missing are excluded."""
    out = []
    for d in sessions:
        b = day_bars(raw, d)
        if all(lab in b for lab in LABELS):
            out.append(pd.Timestamp(d).normalize())
    return pd.DatetimeIndex(out)


def day_metrics(raw, d):
    b = day_bars(raw, d)
    if not all(lab in b for lab in LABELS):
        return None
    hi = max(float(b[l]["high"]) for l in LABELS)
    lo = min(float(b[l]["low"]) for l in LABELS)
    op = float(b[OPEN_LABEL]["open"])
    cl = float(b[CLOSE_LABEL]["close"])
    return {"range": (hi - lo) / op if op > 0 else np.nan, "up": cl > op, "open": op, "close": cl}


def is_half_day(d) -> bool:
    """Decision-day half-day is known ex ante and must not intervene."""
    try:
        close = common.session_close_naive().get(pd.Timestamp(d).normalize())
        if close is None: return False
        return pd.Timestamp(close).strftime("%H:%M") < "16:00"
    except Exception:
        return False


def daily_states(raw, sessions):
    """V/D/VD use ONLY prior complete days; current-day completeness is irrelevant.
    Scheduled half-days are excluded ex ante. Doji is neither up nor down."""
    comp = complete_days(raw, sessions)
    metrics = {d: day_metrics(raw, d) for d in comp}
    rows = []
    for d in pd.DatetimeIndex(sessions):
        d = pd.Timestamp(d).normalize()
        prior = comp[comp < d]
        v = dd = False
        half = is_half_day(d)
        if len(prior) >= 20 and not half:
            r = [metrics[x]["range"] for x in prior]
            v = float(np.mean(r[-5:])) > float(np.mean(r[-20:]))
            down = [float(metrics[x]["close"]) < float(metrics[x]["open"]) for x in prior[-5:]]
            dd = sum(down) >= 3
        rows.append({"day": d, "V": bool(v), "D": bool(dd), "VD": bool(v and dd),
                     "prior_complete": int(len(prior)), "complete_today": bool(d in metrics),
                     "half_day": bool(half), "warmup": bool(len(prior) < 20)})
    return pd.DataFrame(rows).set_index("day")


def path_efficiency(raw, signal_dt):
    """Efficiency from 09:30 open to signal close using completed bars only."""
    sd = pd.Timestamp(signal_dt); day = sd.normalize(); b = day_bars(raw, day)
    need = [lab for lab in LABELS if lab <= sd.strftime("%H:%M")]
    if len(need) < 4 or OPEN_LABEL not in b or sd.strftime("%H:%M") not in b:
        return None
    if any(l not in b for l in need):
        return None  # missing intermediate bar => UNKNOWN, no intervention
    op = float(b[OPEN_LABEL]["open"]); closes = [float(b[l]["close"]) for l in need]
    num = closes[-1] - op
    den = abs(closes[0] - op) + sum(abs(closes[i] - closes[i - 1]) for i in range(1, len(closes)))
    if den <= 0: return None
    return num / den


def signal_states(raw, signal_dts):
    out = {}
    for s in pd.DatetimeIndex(pd.to_datetime(list(signal_dts))):
        e = path_efficiency(raw, s)
        out[pd.Timestamp(s)] = bool(e is not None and e <= 1.0 / 3.0)
    return out
