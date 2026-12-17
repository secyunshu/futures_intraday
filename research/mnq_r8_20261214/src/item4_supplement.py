"""Item 4: supplemental native explorations (idle overnight leg, short ORB60, B0 risk cap)."""
from __future__ import annotations
import numpy as np
import pandas as pd

import common
import lab_engine
import mnq_baseline as B
import r2_metrics
import scenarios
from common import spec


def _b0_cfg(**kw) -> lab_engine.RunCfg:
    reg = B.regime_series()
    down = frozenset(pd.Timestamp(d).date() for d, v in reg.items() if v < 0)
    up = frozenset(pd.Timestamp(d).date() for d, v in reg.items() if v > 0)
    return lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                             leg_exit_label="16:00", down_days=down, up_days=up,
                             allow_b0=True, **kw)


def _idle_run(df, idle_days, commission_mult=1.0, slip_mult=1.0):
    dates = frozenset(pd.Timestamp(d).date() for d in idle_days)
    cfg = _b0_cfg(idle_overnight=True, idle_days=dates)
    return lab_engine.run_case(df, None, cfg, arm="B0", with_leg=False,
                               commission_mult=commission_mult, slip_ticks=slip_mult,
                               name="b0_idle")


def _short_setups(df, regime) -> dict:
    """DOWN-day short setups from the first-hour four bars only; no full-day pre-check."""
    sessions = common.xnys().sessions_in_range(pd.Timestamp(common.WINDOW["full_start"]),
                                               pd.Timestamp(scenarios.SAMPLE_END))
    out = {}
    for d in sessions:
        d = pd.Timestamp(d).normalize()
        if regime.get(d, 0) >= 0:
            continue
        fh = scenarios.short_first_hour(df, d)
        if fh is None:
            continue
        setup = scenarios.build_short_setup(df, d, fh[0], fh[1])
        if setup is not None:
            out[d.date()] = setup
    return out


def run(df, regime, run_dir, baseline_trades, baseline_daily, late_class) -> dict:
    out: dict = {}
    # (a) shared-account idle overnight leg on UP days with no original signal
    idle_days = set(late_class["no_signal_days"])
    idle = _idle_run(df, idle_days)
    idle2 = _idle_run(df, idle_days, commission_mult=2.0, slip_mult=2.0)
    idle_trades = idle["trades"]
    added = idle_trades[idle_trades["kind"] == "IDLE"] if len(idle_trades) else idle_trades
    mnq = idle_trades[idle_trades["kind"] == "MNQ"] if len(idle_trades) else idle_trades
    base_mnq = baseline_trades
    base_sig = pd.to_datetime(base_mnq["signal_dt"]).sort_values().reset_index(drop=True)
    comb_sig = pd.to_datetime(mnq["signal_dt"]).sort_values().reset_index(drop=True) if len(mnq) else pd.Series(dtype="datetime64[ns]")
    b0_same = bool(len(mnq) == len(base_mnq) and base_sig.equals(comb_sig))
    out["idle_overnight"] = {
        "combined": r2_metrics.account_metrics(idle["daily"]),
        "baseline": r2_metrics.account_metrics(baseline_daily),
        "added_trade_metrics": r2_metrics.trade_metrics(added),
        "added_trades": int(len(added)),
        "b0_trades_unchanged": b0_same,
        "doubled_cost": {"combined": r2_metrics.account_metrics(idle2["daily"]),
                         "added": r2_metrics.trade_metrics(idle2["trades"][idle2["trades"]["kind"] == "IDLE"]
                                                           if len(idle2["trades"]) else idle2["trades"])},
        "yearly": r2_metrics.yearly_metrics(idle["daily"]),
        "baseline_yearly": r2_metrics.yearly_metrics(baseline_daily),
        "b0_resize_effect": float(mnq["net"].sum() - base_mnq["net"].sum()) if len(mnq) else np.nan,
        "idle_net": float(added["net"].sum()) if len(added) else 0.0,
        "idle_max_single_loss": float(added["net"].min()) if len(added) else np.nan,
        "idle_worst5_mean": float(added["net"].nsmallest(max(1, int(np.ceil(len(added) * .05)))).mean())
        if len(added) else np.nan,
        "crowded_skips": int((idle["signals"]["eligibility"] == "ORIGINAL_BUSY").sum())
        if len(idle["signals"]) else 0,
    }
    # compare shared IDLE against the independent late_up_nosignal ledger (same 1-lot rules)
    def _compare(ind_path: Path, idl: pd.DataFrame) -> dict:
        if not ind_path.exists() or len(idl) == 0:
            return {"available": False}
        ind = pd.read_csv(ind_path)
        cols = ["signal_dt", "entry_dt", "exit_dt", "entry", "exit", "entry_fee", "exit_fee", "net"]
        ind = ind.sort_values("signal_dt").reset_index(drop=True)
        idl = idl.sort_values("signal_dt").reset_index(drop=True)
        out = {"available": True, "n_independent": int(len(ind)), "n_idle": int(len(idl)),
               "dates_equal": bool(pd.to_datetime(ind["signal_dt"]).equals(pd.to_datetime(idl["signal_dt"]))
                                   if len(ind) == len(idl) else False)}
        for c in cols:
            a = pd.to_datetime(ind[c]) if c.endswith("_dt") else ind[c].astype(float)
            b = pd.to_datetime(idl[c]) if c.endswith("_dt") else idl[c].astype(float)
            if len(a) == len(b):
                out[f"max_diff_{c}"] = float((a.to_numpy() != b.to_numpy()).sum()) if c.endswith("_dt") else float((a - b).abs().max())
        out["equal"] = bool(out.get("dates_equal") and all(
            out.get(f"max_diff_{c}", 9) == 0 for c in cols))
        return out
    ind_base = _compare(run_dir / "late_up_nosignal_trades.csv", added)
    ind_double = _compare(run_dir / "late_up_nosignal_double_trades.csv",
                          idle2["trades"][idle2["trades"]["kind"] == "IDLE"]
                          if len(idle2["trades"]) else idle2["trades"])
    out["idle_overnight"]["idle_vs_independent"] = {"base": ind_base, "double": ind_double}
    # (b) independent short direction on DOWN days: mirrored ORB60
    setups = _short_setups(df, regime)
    short = scenarios.run_scenario(df, scenarios.ShortOrb60, {"setup": setups, "qty": 1},
                                   name="short_orb60")
    short2 = scenarios.run_scenario(df, scenarios.ShortOrb60, {"setup": setups, "qty": 1},
                                    commission_mult=2.0, slip_mult=2.0, name="short_orb60_double")
    out["short_orb60"] = {
        "days_setup": int(len(setups)),
        "metrics": r2_metrics.account_metrics(short["daily"]),
        "trades": r2_metrics.trade_metrics(short["trades"]),
        "by_reason": short["trades"]["reason"].value_counts().to_dict() if len(short["trades"]) else {},
        "yearly": r2_metrics.yearly_metrics(short["daily"]),
        "rejections": short.get("rejections", []), "blocks": short.get("blocks", []),
        "doubled_cost": {"metrics": r2_metrics.account_metrics(short2["daily"]),
                         "trades": r2_metrics.trade_metrics(short2["trades"])},
    }
    # (c) B0 original entries with a 1% planned-risk structural cap (qty never increases)
    risk = lab_engine.run_case(df, None, _b0_cfg(b0_risk_cap_pct=0.01), arm="B0", with_leg=False,
                               name="b0_riskcap")
    risk2 = lab_engine.run_case(df, None, _b0_cfg(b0_risk_cap_pct=0.01), arm="B0", with_leg=False,
                                commission_mult=2.0, slip_ticks=2.0, name="b0_riskcap_double")
    b0_double = lab_engine.run_case(df, None, _b0_cfg(), arm="B0", with_leg=False,
                                    commission_mult=2.0, slip_ticks=2.0, name="b0_double")
    risk_trades = risk["trades"]
    _marks = risk["marks"]["value"] if "marks" in risk else risk["daily"]
    _eq = _marks.reindex(pd.to_datetime(risk_trades["signal_dt"])).ffill()
    _risk_dollars = risk_trades["planned_risk_pct"] * _eq.to_numpy()
    risk_pct = (_risk_dollars / _eq.to_numpy()).fillna(0.0)
    base = baseline_trades.copy()
    base["signal_dt"] = pd.to_datetime(base["signal_dt"])
    risk_trades = risk_trades.copy()
    risk_trades["signal_dt"] = pd.to_datetime(risk_trades["signal_dt"])
    merged = risk_trades.merge(base[["signal_dt", "size"]], on="signal_dt",
                               how="left", suffixes=("_risk", "_base"))
    out["b0_riskcap"] = {
        "baseline": r2_metrics.account_metrics(baseline_daily),
        "riskcap": r2_metrics.account_metrics(risk["daily"]),
        "trades": r2_metrics.trade_metrics(risk_trades),
        "size_changed": int((merged["size_risk"] != merged["size_base"]).sum()) if len(merged) else 0,
        "size_lower": int((merged["size_risk"] < merged["size_base"]).sum()) if len(merged) else 0,
        "skipped_zero": int(risk["funnel"].get("RISK_CAP_ZERO", 0)),
        "qty_sum_base": int(baseline_trades["size"].sum()),
        "qty_sum_risk": int(risk_trades["size"].sum()) if len(risk_trades) else 0,
        "planned_risk_max_pct": 0.0 if len(risk_trades) == 0 else float(
            (risk_pct.max())),
        "planned_risk_over_1pct": 0 if len(risk_trades) == 0 else int((risk_pct > 0.01).sum()),
        "planned_risk_mean_pct": 0.0 if len(risk_trades) == 0 else float(risk_pct.mean()),
        "yearly": r2_metrics.yearly_metrics(risk["daily"]),
        "doubled_cost": {"metrics": r2_metrics.account_metrics(risk2["daily"]),
                         "planned_risk_max_pct": 0.0 if len(risk2["trades"]) == 0 else float(
                             (risk2["trades"]["planned_risk_pct"]).max()),
                         "planned_risk_over_1pct": 0 if len(risk2["trades"]) == 0 else int(
                             (risk2["trades"]["planned_risk_pct"] > 0.01).sum())},
        "baseline_double": r2_metrics.account_metrics(b0_double["daily"]),
    }
    for key, res in (("idle", idle), ("idle_double", idle2), ("short", short),
                     ("short_double", short2), ("riskcap", risk), ("riskcap_double", risk2),
                     ("b0_double", b0_double)):
        res["trades"].to_csv(run_dir / f"supp_{key}_trades.csv", index=False)
        res["orders"].to_csv(run_dir / f"supp_{key}_orders.csv", index=False)
        res["daily"].rename("equity").to_csv(run_dir / f"supp_{key}_daily.csv", index_label="dt")
    common.json_write(run_dir / "supplement_summary.json", out)
    return out
