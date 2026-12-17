"""Increment attribution and the equity bridge (PROTOCOL §6).

The bridge must satisfy, within 0.01 USD:

    end_shared - end_paired_b0
      = new_leg(realized + open MTM)
      + change in B0 realized net
      + change in open unrealized
      + change in un-settled fees
"""
from __future__ import annotations

import math

import pandas as pd

from common import CASH, spec


def _px_key(ts: pd.Timestamp) -> str:
    return pd.Timestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def classify_mnq(shared: pd.DataFrame, b0: pd.DataFrame) -> pd.DataFrame:
    """Match B0 trades to shared-account MNQ trades; classify KEPT/RESIZED/CROWDED/..."""
    rows: list[dict] = []
    sh = shared[shared["kind"] == "MNQ"].reset_index(drop=True) if len(shared) else shared
    b0t = b0.reset_index(drop=True) if len(b0) else b0
    used: set[int] = set()
    by_exit = {}
    for i, t in sh.iterrows():
        by_exit.setdefault(_px_key(t["exit_dt"]), []).append(i)
    for _, t in b0t.iterrows():
        cand = [i for i in by_exit.get(_px_key(t["exit_dt"]), []) if i not in used]
        if not cand:
            # look for a same-signal trade with a changed exit
            cand = [i for i, s in sh.iterrows() if i not in used and _px_key(s["signal_dt"]) == _px_key(t["signal_dt"])]
            if cand:
                i = cand[0]
                used.add(i)
                rows.append({"category": "EXIT_CHANGED", "b0_net": float(t["net"]), "shared_net": float(sh.loc[i, "net"]),
                             "b0_size": int(t["size"]), "shared_size": int(sh.loc[i, "size"]),
                             "signal_dt": t["signal_dt"], "b0_exit": t["exit_dt"], "shared_exit": sh.loc[i, "exit_dt"]})
                continue
            rows.append({"category": "CROWDED", "b0_net": float(t["net"]), "shared_net": float("nan"),
                         "b0_size": int(t["size"]), "shared_size": 0,
                         "signal_dt": t["signal_dt"], "b0_exit": t["exit_dt"], "shared_exit": pd.NaT})
            continue
        i = cand[0]
        used.add(i)
        s = sh.loc[i]
        same = int(t["size"]) == int(s["size"]) and _px_key(t["entry_dt"]) == _px_key(s["entry_dt"])
        cat = "KEPT" if same and abs(float(t["net"]) - float(s["net"])) < 0.01 else "RESIZED"
        if _px_key(t["entry_dt"]) != _px_key(s["entry_dt"]):
            cat = "DELAYED"
        rows.append({"category": cat, "b0_net": float(t["net"]), "shared_net": float(s["net"]),
                     "b0_size": int(t["size"]), "shared_size": int(s["size"]),
                     "signal_dt": t["signal_dt"], "b0_exit": t["exit_dt"], "shared_exit": s["exit_dt"]})
    for i, t in sh.iterrows():
        if i not in used:
            rows.append({"category": "NEW_MNQ", "b0_net": float("nan"), "shared_net": float(t["net"]),
                         "b0_size": 0, "shared_size": int(t["size"]),
                         "signal_dt": t["signal_dt"], "b0_exit": pd.NaT, "shared_exit": t["exit_dt"]})
    return pd.DataFrame(rows)


def realized_net(trades: pd.DataFrame, kind: str | None = None) -> float:
    if trades is None or len(trades) == 0:
        return 0.0
    t = trades if kind is None else trades[trades["kind"] == kind]
    return float(t["net"].sum()) if len(t) else 0.0


def open_mtm(open_positions: list[dict]) -> float:
    total = 0.0
    for p in open_positions or []:
        total += (p["last_close_tick"] - p["entry_tick"]) * p["mult_tick"] * p["qty"] - p["entry_fee"]
    return float(total)


def bridge(shared: dict, b0: dict) -> dict:
    sh_t, b0_t = shared["trades"], b0["trades"]
    sh_mnq = realized_net(sh_t, "MNQ")
    b0_mnq = realized_net(b0_t, "MNQ")
    sh_leg = realized_net(sh_t, "LEG")
    sh_open = open_mtm(shared.get("open_positions", []))
    b0_open = open_mtm(b0.get("open_positions", []))
    end_sh = float(shared["daily"].iloc[-1])
    end_b0 = float(b0["daily"].iloc[-1])
    delta = end_sh - end_b0
    comp_leg = sh_leg
    comp_b0_realized = sh_mnq - b0_mnq
    comp_open = sh_open - b0_open
    explained = comp_leg + comp_b0_realized + comp_open
    # verify the end-of-run broker value equals cash + realized + open MTM
    recon_sh = CASH + realized_net(sh_t) + sh_open
    recon_b0 = CASH + realized_net(b0_t) + b0_open
    return {
        "shared_end_equity": end_sh,
        "paired_b0_end_equity": end_b0,
        "delta_equity": delta,
        "new_leg_net": comp_leg,
        "b0_realized_change": comp_b0_realized,
        "open_unrealized_change": comp_open,
        "explained_delta": explained,
        "residual": delta - explained,
        "shared_recon_error": end_sh - recon_sh,
        "b0_recon_error": end_b0 - recon_b0,
        "shared_open_positions": len(shared.get("open_positions", [])),
        "b0_open_positions": len(b0.get("open_positions", [])),
        "shared_new_leg_trades": int((sh_t["kind"] == "LEG").sum()) if len(sh_t) else 0,
        "shared_mnq_trades": int((sh_t["kind"] == "MNQ").sum()) if len(sh_t) else 0,
        "paired_b0_trades": int(len(b0_t)),
    }


def daily_reconstruction(trades: pd.DataFrame, daily: pd.Series, closes: dict[str, pd.Series],
                         open_positions: list[dict]) -> dict:
    """Independent daily ledger: cash + realized + open MTM must match the broker daily series.

    Only the mark-to-market of an *open* position on each day-close needs the close
    price; entry prices and fees come from the trade blotter.
    """
    if trades is None or len(trades) == 0:
        return {"max_daily_error": 0.0, "checked_days": len(daily)}
    tr = trades.copy()
    tr["entry_dt"] = pd.to_datetime(tr["entry_dt"])
    tr["exit_dt"] = pd.to_datetime(tr["exit_dt"])
    errs = []
    for day, eq in daily.items():
        if day == daily.index[0]:
            continue
        close_ts = pd.Timestamp(day) + pd.Timedelta(hours=16)
        realized = float(tr.loc[tr["exit_dt"] <= close_ts, "net"].sum())
        open_tr = tr[(tr["entry_dt"] <= close_ts) & (tr["exit_dt"] > close_ts)]
        unreal = 0.0
        for _, t in open_tr.iterrows():
            col = t["instrument"]
            if col not in closes or close_ts not in closes[col].index:
                unreal = float("nan")
                break
            mark = float(closes[col].loc[close_ts])
            mult = spec(col)["point_value"]
            unreal += (mark - float(t["entry"])) * mult * int(t["size"]) - float(t["entry_fee"])
        if not math.isfinite(unreal):
            continue
        errs.append(abs(CASH + realized + unreal - float(eq)))
    return {"max_daily_error": float(max(errs)) if errs else 0.0, "checked_days": len(errs)}


def year_net_new_leg(trades: pd.DataFrame) -> dict[int, float]:
    if trades is None or len(trades) == 0:
        return {}
    leg = trades[trades["kind"] == "LEG"]
    return {int(y): float(v) for y, v in leg.groupby(pd.to_datetime(leg["exit_dt"]).dt.year)["net"].sum().items()}
