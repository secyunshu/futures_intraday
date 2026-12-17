"""Item 2: independent financial decomposition of the frozen 600 B0 trades.

Segments (actual fills, actual timestamps; no end-label shortcuts):
  intraday : entry fill -> entry-session NYSE close mark
  overnight: entry-session close -> actual exit fill (next 09:30 open or earlier stop)
  residual : any remaining mark-to-exit period (normally zero; reported if present)
Fees: entry fee in intraday, exit fee in the segment containing the exit.
Slippage is already inside the native fills and is never charged twice.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import common
import mnq_baseline as B

TICK = common.spec("MNQ")["tick"]
MULT = common.spec("MNQ")["point_value"]
COMM = common.COMMISSION


def _close_mark(bars: pd.DataFrame, close_ts: pd.Timestamp) -> tuple[pd.Timestamp, float]:
    sub = bars[bars.index <= close_ts]
    if len(sub) == 0:
        raise ValueError(f"no bar at/before {close_ts}")
    ts = sub.index[-1]
    return ts, float(sub.loc[ts, "close"])


def _next_session_open(bars: pd.DataFrame, day: pd.Timestamp, sessions: pd.DatetimeIndex,
                       label: str = "09:45") -> tuple[pd.Timestamp, float]:
    """Next NYSE open = the next session's 09:45 label OPEN (physical 09:30).

    No silent fallback to another timestamp: a missing bar is a data problem and
    must be surfaced by the caller.
    """
    later = sessions[sessions > day]
    if len(later) == 0:
        raise ValueError("no next session")
    nxt = later[0]
    ts = nxt + pd.Timedelta(hours=int(label[:2]), minutes=int(label[3:]))
    if ts not in bars.index:
        raise ValueError(f"missing next-open bar {ts}")
    return ts, float(bars.loc[ts, "open"])


def decompose(trades: pd.DataFrame, bars: pd.DataFrame | None = None,
              sessions: pd.DatetimeIndex | None = None) -> dict:
    bars = B.adjusted() if bars is None else bars
    sessions = common.full_sessions() if sessions is None else sessions
    closes = common.session_close_naive()
    rows = []
    for i, t in trades.reset_index(drop=True).iterrows():
        entry_dt = pd.Timestamp(t["entry_dt"])
        exit_dt = pd.Timestamp(t["exit_dt"])
        size = int(t["size"])
        entry_fee = COMM * size
        exit_fee = COMM * size
        entry_price = float(t["entry"])
        exit_price = float(t["exit"])
        day = entry_dt.normalize()
        close_ts = pd.Timestamp(closes.get(day, day + pd.Timedelta(hours=16)))
        close_ts, close_mark = _close_mark(bars, close_ts)
        price_intraday = 0.0
        price_overnight = 0.0
        price_residual = 0.0
        overnight = exit_dt > close_ts
        if not overnight:
            price_intraday = (exit_price - entry_price) * MULT * size
            intraday = price_intraday - entry_fee - exit_fee
            over = 0.0
            res = 0.0
            exit_seg = "intraday"
        else:
            price_intraday = (close_mark - entry_price) * MULT * size
            intraday = price_intraday - entry_fee
            if exit_dt.normalize() == day:
                # after-close stop on the entry day: split at close, no next open needed
                price_overnight = (exit_price - close_mark) * MULT * size
                over = price_overnight - exit_fee
                res = 0.0
                exit_seg = "overnight"
                next_open_ts = None
            else:
                next_open_ts, _ = _next_session_open(bars, day, sessions)
            if next_open_ts is not None and exit_dt > next_open_ts and exit_dt.normalize() > next_open_ts.normalize():
                # exit after the following session's open: carry a residual segment
                nxt_close_ts = pd.Timestamp(closes.get(next_open_ts.normalize(),
                                                       next_open_ts.normalize() + pd.Timedelta(hours=16)))
                nxt_close_ts, nxt_close = _close_mark(bars, nxt_close_ts)
                price_overnight = (nxt_close - close_mark) * MULT * size
                over = price_overnight
                price_residual = (exit_price - nxt_close) * MULT * size
                res = price_residual - exit_fee
                exit_seg = "residual"
            else:
                price_overnight = (exit_price - close_mark) * MULT * size
                over = price_overnight - exit_fee
                res = 0.0
                exit_seg = "overnight"
        net = float(t["net"])
        recon = intraday + over + res
        rows.append(dict(
            trade_id=i + 1, signal_dt=t["signal_dt"], entry_dt=entry_dt, exit_dt=exit_dt,
            sleeve=t.get("sleeve", ""), reason=t.get("reason", ""), size=size,
            entry=entry_price, exit=exit_price, stop=float(t.get("stop", np.nan)),
            entry_close_ts=close_ts, entry_close_mark=close_mark,
            overnight=bool(overnight), days_held=int((exit_dt.normalize() - day).days),
            intraday_price=price_intraday, overnight_price=price_overnight,
            residual_price=price_residual, entry_fee=entry_fee, exit_fee=exit_fee,
            intraday_pnl=intraday, overnight_pnl=over, residual_pnl=res,
            net_native=net, net_recon=recon, residual=net - recon, exit_segment=exit_seg,
            year=int(entry_dt.year)))
    df = pd.DataFrame(rows)
    return {"trades": df, "summary": _summarise(df)}


def _summarise(df: pd.DataFrame) -> dict:
    out: dict = {"trades": int(len(df)), "net_native": float(df["net_native"].sum()),
                 "net_recon": float(df["net_recon"].sum()),
                 "total_residual": float(df["residual"].sum()),
                 "max_abs_residual": float(df["residual"].abs().max())}
    out["intraday_pnl"] = float(df["intraday_pnl"].sum())
    out["overnight_pnl"] = float(df["overnight_pnl"].sum())
    out["residual_pnl"] = float(df["residual_pnl"].sum())
    out["entry_fees"] = float(df["entry_fee"].sum())
    out["exit_fees"] = float(df["exit_fee"].sum())
    out["overnight_trades"] = int(df["overnight"].sum())
    out["overnight_share"] = float(df["overnight"].mean())
    by_year = df.groupby("year").agg(
        n=("net_native", "size"), net=("net_native", "sum"),
        intraday=("intraday_pnl", "sum"), overnight=("overnight_pnl", "sum"),
        per_lot=("net_native", lambda s: float(s.sum() / df.loc[s.index, "size"].sum())),
        overnight_n=("overnight", "sum"), max_abs_res=("residual", lambda s: float(s.abs().max())))
    by_sleeve = df.groupby("sleeve").agg(
        n=("net_native", "size"), net=("net_native", "sum"),
        intraday=("intraday_pnl", "sum"), overnight=("overnight_pnl", "sum"),
        per_lot=("net_native", lambda s: float(s.sum() / df.loc[s.index, "size"].sum())))
    top5 = df.nlargest(5, "net_native")
    out["top5_net"] = float(top5["net_native"].sum())
    out["ex_top5_net"] = float(df["net_native"].sum() - top5["net_native"].sum())
    out["stop_intraday"] = int(((df["reason"] == "STOP") & (~df["overnight"])).sum())
    out["stop_overnight"] = int(((df["reason"] == "STOP") & (df["overnight"])).sum())
    out["exit_segments"] = df["exit_segment"].value_counts().to_dict()
    return {"summary": out, "annual": by_year.reset_index(), "sleeve": by_sleeve.reset_index(),
            "top5": top5[["trade_id", "entry_dt", "exit_dt", "size", "net_native", "intraday_pnl",
                          "overnight_pnl"]].to_dict("records")}
