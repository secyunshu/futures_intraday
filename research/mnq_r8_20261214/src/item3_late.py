"""Item 3 (rework): 15:45 decision -> 15:45/16:00-label entry, next 09:45-label exit.

All bar labels are END labels; physical times are stored explicitly.  Bootstrap is
a circular 20-trading-day block bootstrap over the FULL trading calendar (including
DOWN/empty days), with replacement and duplicates preserved; group means use only
real trades.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

import common
import lab_engine
import r2_metrics
import scenarios


def full_calendar_sessions() -> pd.DatetimeIndex:
    """All XNYS sessions incl half days from B0 start through the ex-ante sample end."""
    cal = common.xnys()
    return pd.DatetimeIndex(cal.sessions_in_range("2020-04-27",
                                                  scenarios.SAMPLE_END)).normalize()


def roll_affected_entry_days(entry_days, rolls: pd.DatetimeIndex,
                             sessions: pd.DatetimeIndex) -> set:
    """Ex-ante: entry day whose next NYSE session window contains a roll switch date."""
    sec = pd.DatetimeIndex(sorted(pd.DatetimeIndex(sessions).normalize()))
    out = set()
    for d in entry_days:
        d = pd.Timestamp(d).normalize()
        later = sec[sec > d]
        if len(later) == 0:
            continue
        target = later[0]
        if any((r > d) and (r <= target) for r in rolls):
            out.add(d)
    return out


def build_groups(df: pd.DataFrame, regime: pd.Series) -> dict:
    cls = scenarios.build_late_days(df, regime)
    days = list(cls["days"])
    latest = {}
    conflicts = []
    for d in days:
        sub = df[(df.index.normalize() == d) & (df.index.strftime("%H:%M") <= "15:45")]
        sig = sub[sub["lsig"] > 0]
        if len(sig):
            latest[d] = sig.index[-1].strftime("%H:%M")
            if latest[d] >= "15:45":
                conflicts.append((str(d.date()), latest[d]))
    cls["latest_signal"] = latest
    cls["conflicts"] = conflicts
    return cls


def run_late(df: pd.DataFrame, days: set, *, commission_mult: float = 1.0,
             slip_mult: float = 1.0) -> dict:
    entry_days = frozenset(pd.Timestamp(d).date() for d in days)
    return scenarios.run_scenario(df, scenarios.LateOvernight,
                                  {"entry_days": entry_days, "qty": 1},
                                  commission_mult=commission_mult, slip_mult=slip_mult,
                                  name="late")


def circular_block_indices(N: int, block: int, n_boot: int, seed: int) -> np.ndarray:
    rng = np.random.RandomState(seed)
    n_blocks = int(math.ceil(N / block))
    starts = rng.randint(0, N, size=(n_boot, n_blocks))
    out = np.empty((n_boot, N), dtype=np.int64)
    for i in range(n_boot):
        seq = []
        for s in starts[i]:
            seq.extend([(int(s) + k) % N for k in range(block)])
        out[i] = seq[:N]
    return out


def block_bootstrap(signal_t: pd.DataFrame, nosig_t: pd.DataFrame, sessions: list,
                    block: int = 20, n_boot: int = 10000, seed: int = 20261213) -> dict:
    """Circular block bootstrap over the full trading calendar (duplicates kept)."""
    sess = pd.DatetimeIndex([pd.Timestamp(d).normalize() for d in sessions])
    N = len(sess)

    def per_session(t: pd.DataFrame) -> np.ndarray:
        arr = np.full(N, np.nan)
        if len(t) == 0:
            return arr
        g = t.assign(day=pd.to_datetime(t["entry_dt"]).dt.normalize()).groupby("day")["net"].mean()
        pos = sess.get_indexer(g.index)
        ok = pos >= 0
        arr[pos[ok]] = g.to_numpy()[ok]
        return arr

    sig_arr = per_session(signal_t)
    nos_arr = per_session(nosig_t)
    point = float(np.nanmean(sig_arr) - np.nanmean(nos_arr))
    idx = circular_block_indices(N, block, n_boot, seed)
    diffs = np.full(n_boot, np.nan)
    for i in range(n_boot):
        s = sig_arr[idx[i]]; n = nos_arr[idx[i]]
        if np.isfinite(s).any() and np.isfinite(n).any():
            diffs[i] = np.nanmean(s) - np.nanmean(n)
    arr = diffs[np.isfinite(diffs)]
    first = idx[0]
    return {
        "point": point,
        "boot_mean": float(arr.mean()),
        "ci_low": float(np.percentile(arr, 2.5)),
        "ci_high": float(np.percentile(arr, 97.5)),
        "p_two_sided_approx": float(2 * min((arr <= 0).mean(), (arr >= 0).mean())),
        "n_boot": int(len(arr)), "block": block, "seed": seed,
        "n_sessions": int(N), "n_blocks_per_draw": int(math.ceil(N / block)),
        "algorithm": "circular 20-trading-session blocks with replacement over the full "
                     "calendar; duplicate sessions kept; group means over real trades only",
        "sample_check": {"first_row_first10": [int(x) for x in first[:10]],
                         "first_row_unique": int(len(set(first.tolist()))),
                         "first_row_first3_dates": [str(sess[x].date()) for x in first[:3]]},
        "signal_sessions_with_trades": int(np.isfinite(sig_arr).sum()),
        "nosignal_sessions_with_trades": int(np.isfinite(nos_arr).sum()),
    }


def _trade_stats(trades: pd.DataFrame) -> dict:
    if trades is None or len(trades) == 0:
        return {"n": 0, "mean_net": np.nan, "total_net": 0.0, "win_rate": np.nan}
    t = trades[trades["blocked"] == False] if "blocked" in trades else trades  # noqa: E712
    if len(t) == 0:
        return {"n": 0, "mean_net": np.nan, "total_net": 0.0, "win_rate": np.nan,
                "blocked": int(len(trades))}
    return {"n": int(len(t)), "mean_net": float(t["net"].mean()),
            "total_net": float(t["net"].sum()), "win_rate": float((t["net"] > 0).mean()),
            "per_lot_mean": float((t["net"] / t["size"]).mean()),
            "blocked": int(len(trades) - len(t))}


def _subperiods(trades: pd.DataFrame) -> dict:
    t = trades[trades["blocked"] == False].copy() if "blocked" in trades else trades.copy()
    t["year"] = pd.to_datetime(t["entry_dt"]).dt.year
    yearly = t.groupby("year")["net"].agg(["size", "mean", "sum"]).reset_index()
    cut = pd.Timestamp("2023-07-01")
    early = t[pd.to_datetime(t["entry_dt"]) < cut]["net"]
    late = t[pd.to_datetime(t["entry_dt"]) >= cut]["net"]
    top = t.nlargest(5, "net")
    return {"yearly": yearly.to_dict("records"),
            "first_half": {"n": int(len(early)), "mean": float(early.mean()) if len(early) else np.nan},
            "second_half": {"n": int(len(late)), "mean": float(late.mean()) if len(late) else np.nan},
            "ex_best5_mean": float(t["net"].sum() - top["net"].sum()) / max(1, len(t) - 5)}


def _roll_dates() -> pd.DatetimeIndex:
    path = common.REPO / "mnq-v11/roll_schedule.csv"
    if not path.exists():
        return pd.DatetimeIndex([])
    df = pd.read_csv(path)
    col = "switch_date" if "switch_date" in df.columns else df.columns[0]
    d = pd.to_datetime(df[col], errors="coerce").dropna().dt.normalize()
    return pd.DatetimeIndex(sorted(set(d)))


def _roll_sensitivity(df, cls, groups) -> dict:
    rolls = _roll_dates()
    sessions = full_calendar_sessions()
    out = {"roll_dates_in_sample": int(len([d for d in rolls if d in set(sessions)])),
           "algorithm": "ex-ante: entry day excluded if a known roll switch date lies in "
                        "(entry session, next NYSE session] from the calendar; never from exits"}
    mapping = {"up_signal": cls["signal_days"], "up_nosignal": cls["no_signal_days"],
               "up_all": cls["up_days"]}
    for key, days in mapping.items():
        affected = roll_affected_entry_days(days, rolls, sessions)
        t = groups[key]["trades"]
        at = t[pd.to_datetime(t["signal_dt"]).dt.normalize().isin(list(affected))] if len(t) else t
        out[key] = {"affected": int(len(at)), "net": float(at["net"].sum()) if len(at) else 0.0,
                    "excluded_days": len(affected)}
        keep = {pd.Timestamp(d).date() for d in days} - {pd.Timestamp(d).date() for d in affected}
        sens = run_late(df, keep)
        out[key]["excluded_stats"] = _trade_stats(sens["trades"])
        sens["trades"].to_csv(common.CACHE_ROOT / "roll_tmp.csv", index=False)
    return out


def run(df: pd.DataFrame, regime: pd.Series, run_dir) -> dict:
    cls = build_groups(df, regime)
    up, sig_days, nosig_days = cls["up_days"], cls["signal_days"], cls["no_signal_days"]
    groups = {"up_signal": run_late(df, sig_days),
              "up_nosignal": run_late(df, nosig_days),
              "up_all": run_late(df, up)}
    doubled = {"up_signal_double": run_late(df, sig_days, commission_mult=2.0, slip_mult=2.0),
               "up_nosignal_double": run_late(df, nosig_days, commission_mult=2.0, slip_mult=2.0),
               "up_all_double": run_late(df, up, commission_mult=2.0, slip_mult=2.0)}
    stats = {k: _trade_stats(v["trades"]) for k, v in groups.items()}
    stats_double = {k: _trade_stats(v["trades"]) for k, v in doubled.items()}
    sessions = list(full_calendar_sessions())
    boot = block_bootstrap(groups["up_signal"]["trades"], groups["up_nosignal"]["trades"], sessions)
    boot_double = block_bootstrap(doubled["up_signal_double"]["trades"],
                                  doubled["up_nosignal_double"]["trades"], sessions)
    yearly = {k: r2_metrics.yearly_metrics(v["daily"]) for k, v in groups.items()}
    sub = {k: _subperiods(v["trades"]) for k, v in groups.items()}
    # native B0 intraday-flat ablation: original entries/stops, exit at 16:00 label (physical 15:45)
    cfg = lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                            leg_exit_label="16:00", down_days=frozenset(), up_days=frozenset(),
                            allow_b0=True, b0_exit_label="16:00")
    abl = lab_engine.run_case(df, None, cfg, arm="B0", with_leg=False, name="b0_flat16")
    abl2 = lab_engine.run_case(df, None, cfg, arm="B0", with_leg=False,
                               commission_mult=2.0, slip_ticks=2.0, name="b0_flat16_double")
    roll = _roll_sensitivity(df, cls, groups)
    # classification / conflicts
    latest_dist = pd.Series(list(cls["latest_signal"].values())).value_counts().sort_index()
    out = {
        "groups": {k: {"stats": stats[k], "subperiods": sub[k],
                       "yearly_metrics": yearly[k]} for k in groups},
        "doubled_cost": {"stats": stats_double, "bootstrap": boot_double},
        "bootstrap": boot,
        "roll_sensitivity": roll,
        "classification": {
            "complete_days": int(len(cls["days"])), "up_days": int(len(up)),
            "up_signal_days": int(len(sig_days)), "up_nosignal_days": int(len(nosig_days)),
            "excluded": [{"day": str(d.date()), "reason": r} for d, r in cls["excluded"]],
            "excluded_n": len(cls["excluded"]),
            "latest_signal_labels": {str(k): int(v) for k, v in latest_dist.items()},
            "same_bar_conflicts": cls["conflicts"],
            "sample_end": scenarios.SAMPLE_END,
            "signal_earliest_latest": {"max": max(cls["latest_signal"].values(), default=None)},
        },
        "ablation": {
            "trades": int(len(abl["trades"])),
            "net_sum": float(abl["trades"]["net"].sum()) if len(abl["trades"]) else 0.0,
            "daily": r2_metrics.account_metrics(abl["daily"]),
            "by_reason": abl["trades"]["reason"].value_counts().to_dict() if len(abl["trades"]) else {},
            "skipped_no_room": int(abl["funnel"].get("ABLATION_NO_ROOM", 0)),
            "doubled_cost": {"trades": int(len(abl2["trades"])),
                             "net_sum": float(abl2["trades"]["net"].sum()) if len(abl2["trades"]) else 0.0,
                             "daily": r2_metrics.account_metrics(abl2["daily"])},
        },
    }
    for k, v in {**groups, **doubled}.items():
        v["trades"].to_csv(run_dir / f"late_{k}_trades.csv", index=False)
        v["orders"].to_csv(run_dir / f"late_{k}_orders.csv", index=False)
        v["daily"].rename("equity").to_csv(run_dir / f"late_{k}_daily.csv", index_label="dt")
    abl["trades"].assign(group="ablation").to_csv(run_dir / "late_ablation_trades.csv", index=False)
    abl["orders"].to_csv(run_dir / "late_ablation_orders.csv", index=False)
    abl["daily"].rename("equity").to_csv(run_dir / "late_ablation_daily.csv", index_label="dt")
    abl2["trades"].assign(group="ablation_double").to_csv(
        run_dir / "late_ablation_double_trades.csv", index=False)
    pd.DataFrame(cls["excluded"], columns=["day", "reason"]).to_csv(
        run_dir / "late_excluded.csv", index=False)
    common.json_write(run_dir / "late_summary.json", out)
    return out
