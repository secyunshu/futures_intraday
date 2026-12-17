"""Statistics, annual tables, frequency and per-timestamp risk series (R1.1).

R1.1 changes (REVIEW §3 item 5):
* 15-minute / all-time MTM keeps **every** mark including overnight (no 07:15-16:00
  filter), so the risk process is auditable end to end;
* risk series carries cash, both positions, notional, stop risk, margin, pending
  orders, available cash/notional and gate state;
* margin peak scales with the stress margin multiplier;
* frequency is split into total account frequency and incremental new-leg frequency,
  with weekly distribution, zero-trade weeks, eligible-day ceiling and longest wait.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from common import spec


def _safe_div(a: float, b: float) -> float:
    return float(a / b) if b else float("nan")


def stats(daily: pd.Series) -> dict[str, float]:
    d = daily.astype(float)
    ret = d.pct_change().dropna()
    days = (d.index[-1] - d.index[0]).days
    dd = d / d.cummax() - 1.0
    peak = d.cummax()
    under = (d < peak).to_numpy()
    longest, run = 0, 0
    for x in under:
        run = run + 1 if x else 0
        longest = max(longest, run)
    weekly = d.resample("W-FRI").last().pct_change().dropna()
    worst5 = ret.nsmallest(max(1, int(math.ceil(len(ret) * 0.05))))
    return {
        "days": int(len(d)), "start": str(d.index[0].date()), "end": str(d.index[-1].date()),
        "start_equity": float(d.iloc[0]), "ending_equity": float(d.iloc[-1]),
        "total_return_pct": float(100.0 * (d.iloc[-1] / d.iloc[0] - 1.0)),
        "cagr_pct": float(100.0 * ((d.iloc[-1] / d.iloc[0]) ** (365.25 / days) - 1.0)) if days > 0 else float("nan"),
        "max_dd_pct": float(100.0 * dd.min()),
        "sharpe": float(ret.mean() / ret.std() * np.sqrt(252)) if len(ret) > 1 and ret.std() > 0 else float("nan"),
        "ann_vol_pct": float(100.0 * ret.std() * np.sqrt(252)) if ret.std() > 0 else float("nan"),
        "worst_day_pct": float(100.0 * ret.min()) if len(ret) else float("nan"),
        "worst_week_pct": float(100.0 * weekly.min()) if len(weekly) else float("nan"),
        "longest_underwater_days": int(longest),
        "worst5pct_mean_pct": float(100.0 * worst5.mean()) if len(worst5) else float("nan"),
        "years": float(days / 365.25),
    }


def mtm_stats(marks: pd.DataFrame) -> dict[str, float]:
    """All-time MTM drawdown including overnight marks (R1.1)."""
    v = marks["value"].astype(float)
    dd = v / v.cummax() - 1.0
    return {"mtm_max_dd_pct": float(100.0 * dd.min()), "mtm_points": int(len(v))}


def trade_stats(trades: pd.DataFrame) -> dict[str, float]:
    if trades is None or len(trades) == 0:
        return {"closed_trades": 0, "win_rate_pct": float("nan"), "profit_factor": float("nan"),
                "net_expectancy": float("nan"), "gross_net": 0.0, "fees": 0.0,
                "stop_rate_pct": float("nan"), "avg_hold_min": float("nan"),
                "data_incomplete_trades": 0}
    net = trades["net"].astype(float)
    fees = trades["entry_fee"].astype(float) + trades["exit_fee"].astype(float)
    gain = float(net[net > 0].sum())
    loss = float(-net[net < 0].sum())
    hold = (pd.to_datetime(trades["exit_dt"]) - pd.to_datetime(trades["entry_dt"])).dt.total_seconds() / 60.0
    inc = int(trades["data_incomplete"].sum()) if "data_incomplete" in trades.columns else 0
    return {
        "closed_trades": int(len(trades)),
        "win_rate_pct": float(100.0 * (net > 0).mean()),
        "profit_factor": _safe_div(gain, loss) if loss > 0 else float("inf"),
        "net_expectancy": float(net.mean()), "gross_net": float(net.sum()), "fees": float(fees.sum()),
        "stop_rate_pct": float(100.0 * (trades["reason"] == "STOP").mean()),
        "avg_hold_min": float(hold.mean()),
        "data_incomplete_trades": inc,
    }


def annual_table(daily: pd.Series, label: str = "") -> pd.DataFrame:
    d = daily.astype(float)
    dates = pd.DatetimeIndex(d.index)
    rows = []
    years = list(dates[1:].year)
    pos = 0
    prior = float(d.iloc[0])
    for year in sorted(set(years)):
        vals = d.iloc[1 + pos: 1 + pos + years.count(year)]
        block = pd.concat([pd.Series([prior]), vals.reset_index(drop=True)])
        r = block.pct_change().dropna()
        rows.append({
            "case": label, "year": int(year), "days": int(len(vals)),
            "return_pct": float(100.0 * (vals.iloc[-1] / prior - 1.0)),
            "max_dd_pct": float(100.0 * (block / block.cummax() - 1.0).min()),
            "sharpe": float(r.mean() / r.std() * np.sqrt(252)) if len(r) > 1 and r.std() > 0 else float("nan"),
            "ending_equity": float(vals.iloc[-1]),
        })
        prior = float(vals.iloc[-1])
        pos += years.count(year)
    return pd.DataFrame(rows)


def margin_peak(marks: pd.DataFrame, leg_instrument: str | None, margin_mult: float = 1.0) -> float:
    mnq = marks["mnq_pos"].astype(float) * spec("MNQ")["margin"] * margin_mult
    if leg_instrument and leg_instrument != "MNQ" and "leg_margin" in marks.columns:
        return float((mnq + marks["leg_margin"].astype(float)).max())
    return float(mnq.max())


def risk_15m(marks: pd.DataFrame, leg_instrument: str | None) -> pd.DataFrame:
    """Full per-timestamp risk series (no time filter; includes overnight)."""
    v = marks["value"].astype(float)
    peak = v.cummax()
    out = pd.DataFrame({
        "equity": v,
        "cash": marks["cash"].astype(float),
        "mnq_pos": marks["mnq_pos"].astype(float),
        "leg_pos": marks["leg_pos"].astype(float),
        "mnq_price_raw": marks["mnq_price_raw"].astype(float),
        "leg_price_raw": marks["leg_price_raw"].astype(float),
        "mnq_notional": marks["mnq_notional"].astype(float),
        "leg_notional": marks["leg_notional"].astype(float),
        "mnq_margin": marks["mnq_margin"].astype(float),
        "leg_margin": marks["leg_margin"].astype(float),
        "mnq_stop_risk": marks["mnq_stop_risk"].astype(float),
        "leg_stop_risk": marks["leg_stop_risk"].astype(float),
        "pending_new_entries": marks["pending_new_entries"].astype(float),
        "pending_protection": marks["pending_protection"].astype(float),
        "pending_total": marks["pending_total"].astype(float),
        "pending_entry_qty": marks["pending_entry_qty"].astype(float),
        "pending_entry_notional": marks["pending_entry_notional"].astype(float),
        "pending_entry_margin": marks["pending_entry_margin"].astype(float),
        "pending_entry_commission": marks["pending_entry_commission"].astype(float),
        "entry_reserved_margin": marks["entry_reserved_margin"].astype(float),
        "available_cash": marks["available_cash"].astype(float),
        "available_notional": marks["available_notional"].astype(float),
        "strategy_allowed": marks["strategy_allowed"].astype(float),
        "gate": marks["gate"].astype(float),
        "record_note": marks["record_note"].astype(str),
        "peak": peak,
        "drawdown_pct": 100.0 * (v / peak - 1.0),
    })
    return out


def frequency_stats(trades: pd.DataFrame, daily: pd.Series, arm: str,
                    eligible_days: pd.DatetimeIndex,
                    prereq_days: int | None = None) -> dict:
    """Frequency stats.  R1.1a: separate the calendar ceiling from the REAL
    prerequisite ceiling (e.g. A arms only trade on eligible DOWN days; B1 needs
    MNQ flat at 07:00; C1 needs a same-day first-order stop with time left)."""
    """Total vs incremental frequency, weekly distribution, zero-trade weeks, ceiling."""
    years = (daily.index[-1] - daily.index[0]).days / 365.25
    total = int(len(trades)) if trades is not None and len(trades) else 0
    leg = trades[trades["kind"] == "LEG"] if total and "kind" in trades.columns else pd.DataFrame()
    inc = int(len(leg))
    inc_days = pd.DatetimeIndex(pd.to_datetime(leg["entry_dt"]).dt.normalize().unique()) if inc else pd.DatetimeIndex([])
    elig = pd.DatetimeIndex(eligible_days).normalize()
    elig = elig[(elig >= daily.index[0]) & (elig <= daily.index[-1])]
    weeks = pd.date_range(daily.index[0], daily.index[-1], freq="W-FRI")
    leg_weeks = set(pd.to_datetime(leg["entry_dt"]).dt.to_period("W-FRI")) if inc else set()
    zero_weeks = sum(1 for w in weeks if w.to_period("W-FRI") not in leg_weeks)
    # longest wait between incremental entries over eligible days
    longest_wait = 0
    if inc:
        days = sorted(set(inc_days))
        prev = elig.min()
        for d in days:
            longest_wait = max(longest_wait, len(elig[(elig > prev) & (elig < d)]) if prev is not None else 0)
            prev = d
    base_total = total - inc
    calendar_ceiling = (base_total + len(elig)) / years if years else float("nan")
    prereq = len(elig) if prereq_days is None else int(prereq_days)
    prereq_ceiling = (base_total + prereq) / years if years else float("nan")
    return {
        "arm": arm, "years": float(years),
        "total_closed": total, "total_per_year": float(total / years) if years else float("nan"),
        "increment_closed": inc, "increment_per_year": float(inc / years) if years else float("nan"),
        "increment_days": int(len(inc_days)),
        "eligible_days": int(len(elig)),
        "prereq_days": int(prereq),
        "calendar_ceiling_per_year": float(calendar_ceiling),
        "prereq_ceiling_per_year": float(prereq_ceiling),
        "eligible_ceiling_per_year": float(prereq_ceiling),  # legacy alias = real prereq
        "weeks": int(len(weeks)), "increment_weeks": int(len(leg_weeks)),
        "zero_increment_weeks": int(zero_weeks),
        "longest_wait_eligible_days": int(longest_wait),
        "gap_to_150_per_year": float(150.0 - total / years) if years else float("nan"),
    }
