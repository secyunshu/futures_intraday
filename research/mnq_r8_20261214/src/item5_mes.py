"""Item 5: MES / A4 attribution on the 2020-2025 development window.

Four accounts (all native, same window/costs/margin):
  dynamic_shared : A4 shared account as frozen (reproduces 127 legs / +9222.50, 512 B0)
  locked_shared  : B0 qty = standalone B0 decision at the signal bar (no future info),
                   capped by the shared account's own margin/leverage
  mes_only       : A4 leg-only diagnostic account
  b0_same        : same-window B0 account
No independent data is claimed; 2026 is inventoried and marked DATA_BLOCKED for the
minimum-observation rule (3 sections / >=10 each / >=60 total).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import common
import lab_engine
import matrix
import r2_metrics
import mnq_baseline as B
from common import spec


def lock_from_signals(signals: pd.DataFrame) -> dict:
    """B0 decision-time lots keyed by the FULL signal timestamp (not closed trades)."""
    if signals is None or len(signals) == 0:
        return {}
    sig = signals[(signals["arm"] == "B0") & (signals["outcome"] == "ARMED")].copy()
    sig["signal_dt"] = pd.to_datetime(sig["signal_dt"])
    out = {}
    for r in sig.itertuples():
        out[pd.Timestamp(r.signal_dt)] = int(r.qty)
    return out


def _legs(res: dict) -> pd.DataFrame:
    t = res["trades"]
    return t[t["kind"] == "LEG"] if len(t) else t


def _b0s(res: dict) -> pd.DataFrame:
    t = res["trades"]
    return t[t["kind"] == "MNQ"] if len(t) else t


def _sections(down_days: set, start: pd.Timestamp, end: pd.Timestamp) -> list[dict]:
    sess = common.full_sessions()
    sess = [d for d in sess if start <= d <= end]
    out = []
    cur = None
    for d in sess:
        if d.date() in down_days:
            if cur is None:
                cur = {"start": d, "days": []}
            cur["days"].append(d)
        else:
            if cur is not None:
                cur["end"] = cur["days"][-1]
                out.append(cur); cur = None
    if cur is not None:
        cur["end"] = cur["days"][-1]
        out.append(cur)
    return out


def _drawdown_buffer(b0_daily: pd.Series, shared_daily: pd.Series) -> dict:
    b0 = b0_daily.copy(); sh = shared_daily.reindex(b0.index).ffill()
    peak = b0.cummax()
    dd = b0 / peak - 1
    intervals = []
    in_dd = False; peak_date = None
    for dt, v in dd.items():
        if v < -1e-12 and not in_dd:
            in_dd = True
            peak_date = b0.loc[:dt].idxmax()
        elif v >= -1e-12 and in_dd:
            in_dd = False
            trough_date = b0.loc[peak_date:dt].idxmin()
            intervals.append((peak_date, trough_date))
    if in_dd and peak_date is not None:
        intervals.append((peak_date, b0.loc[peak_date:].idxmin()))
    rows = []
    for p, t in intervals:
        if p in b0.index and t in b0.index and p in sh.index and t in sh.index:
            rows.append({"peak": str(p.date()), "trough": str(t.date()),
                         "b0_change": float(b0.loc[t] - b0.loc[p]),
                         "shared_change": float(sh.loc[t] - sh.loc[p])})
    df = pd.DataFrame(rows)
    return {"intervals": df.to_dict("records"),
            "b0_total": float(df["b0_change"].sum()) if len(df) else 0.0,
            "shared_total": float(df["shared_change"].sum()) if len(df) else 0.0,
            "buffer": float((df["shared_change"] - df["b0_change"]).sum()) if len(df) else 0.0}


def _interval_change(b0_daily: pd.Series, shared_daily: pd.Series, peak, trough) -> dict:
    sh = shared_daily.reindex(b0_daily.index).ffill()
    if peak not in b0_daily.index or trough not in b0_daily.index:
        return {}
    return {"peak": str(peak.date()), "trough": str(trough.date()),
            "b0_change": float(b0_daily.loc[trough] - b0_daily.loc[peak]),
            "shared_change": float(sh.loc[trough] - sh.loc[peak]),
            "buffer": float((sh.loc[trough] - sh.loc[peak]) - (b0_daily.loc[trough] - b0_daily.loc[peak]))}


def _main_drawdowns(b0_daily: pd.Series, shared_daily: pd.Series) -> dict:
    peak_series = b0_daily.cummax()
    dd = b0_daily / peak_series - 1
    trough = dd.idxmin()
    peak = b0_daily.loc[:trough].idxmax()
    out = {"max_dd": _interval_change(b0_daily, shared_daily, peak, trough),
           "max_dd_pct": float(dd.min() * 100)}
    # 2022 drawdown: last B0 high before 2022, lowest point in 2022
    pre = b0_daily.loc[:pd.Timestamp("2021-12-31")]
    if len(pre):
        p22 = pre.idxmax()
        y22 = b0_daily.loc[(b0_daily.index >= pd.Timestamp("2022-01-01"))
                           & (b0_daily.index <= pd.Timestamp("2022-12-31"))]
        if len(y22):
            t22 = y22.idxmin()
            out["y2022_dd"] = _interval_change(b0_daily, shared_daily, p22, t22)
            out["y2022_dd"]["b0_dd_pct"] = float((b0_daily.loc[t22] / b0_daily.loc[p22] - 1) * 100)
    return out


def _section_rows(legs: pd.DataFrame, shared_daily: pd.Series, b0_daily: pd.Series,
                  sections: list[dict], start: pd.Timestamp, end: pd.Timestamp,
                  b0_trades: pd.DataFrame | None = None) -> list[dict]:
    rows = []
    sd = shared_daily.copy(); bd = b0_daily.copy()
    for i, sec in enumerate(sections, 1):
        s, e = sec["start"], sec["end"]
        prior = sd.index[sd.index < s]
        anchor = sd.loc[prior[-1]] if len(prior) else sd.iloc[0]
        sh = sd[(sd.index >= s) & (sd.index <= e)]
        b0 = bd[(bd.index >= s) & (bd.index <= e)]
        if len(legs):
            mask = (pd.to_datetime(legs["entry_dt"]).dt.normalize() >= s) & \
                   (pd.to_datetime(legs["entry_dt"]).dt.normalize() <= e)
            sub = legs[mask]
        else:
            sub = legs
        fees = float(sub["entry_fee"].sum() + sub["exit_fee"].sum()) if len(sub) and "entry_fee" in sub else 0.0
        peak = float(sh.max()) if len(sh) else np.nan
        trough = float(sh.min()) if len(sh) else np.nan
        dd = float((sh / sh.cummax() - 1).min() * 100) if len(sh) else np.nan
        ret = sh.pct_change().dropna()
        worst5 = float(ret.nsmallest(max(1, int(np.ceil(len(ret) * .05)))).mean()) if len(ret) else np.nan
        common_days = extra_days = 0
        if len(sub) and b0_trades is not None and len(b0_trades):
            leg_days = set(pd.to_datetime(sub["entry_dt"]).dt.normalize())
            b0_days = set(pd.to_datetime(b0_trades["entry_dt"]).dt.normalize())
            occupied = set()
            for r in b0_trades.itertuples():
                for d in pd.date_range(pd.Timestamp(r.entry_dt).normalize(),
                                       pd.Timestamp(r.exit_dt).normalize()):
                    occupied.add(d)
            common_days = len(leg_days & occupied)
            extra_days = len(leg_days - occupied)
        rows.append({"section": i, "start": str(s.date()), "end": str(e.date()),
                     "sessions": len(sec["days"]), "leg_trades": int(len(sub)),
                     "leg_net": float(sub["net"].sum()) if len(sub) else 0.0,
                     "leg_fees": fees,
                     "leg_top": float(sub["net"].max()) if len(sub) else 0.0,
                     "shared_anchor_equity": float(anchor),
                     "shared_end_equity": float(sh.iloc[-1]) if len(sh) else np.nan,
                     "b0_anchor_equity": float(bd.loc[prior[-1]]) if len(prior) and prior[-1] in bd.index else np.nan,
                     "shared_change": float(sh.iloc[-1] - anchor) if len(sh) else np.nan,
                     "b0_change": float(b0.iloc[-1] - bd.loc[prior[-1]]) if len(b0) and len(prior)
                     and prior[-1] in bd.index else np.nan,
                     "shared_peak": peak, "shared_trough": trough,
                     "shared_dd_pct": dd,
                     "b0_dd_pct": float((b0 / b0.cummax() - 1).min() * 100) if len(b0) else np.nan,
                     "worst5": worst5, "common_leg_b0_days": common_days,
                     "extra_leg_days": extra_days})
    return rows


def independent_inventory(ctx: "matrix.Ctx") -> dict:
    df = common.instrument_ohlc("MES")
    rth = common.rth_bars(df)
    start, end = common.WINDOW["external_end"], common.WINDOW["full_end"]
    unused = rth[(rth.index > pd.Timestamp(start)) & (rth.index <= pd.Timestamp(end))]
    days = pd.DatetimeIndex(unused.index.normalize().unique())
    reg = B.regime_series()
    down = [d for d in days if reg.get(pd.Timestamp(d), 0) < 0]
    # contiguous DOWN sections in the unused period
    secs = _sections(set(d.date() for d in down), pd.Timestamp(start), pd.Timestamp(end))
    # ex-ante upper bound of A4 triggers: historical trigger rate x unused DOWN days
    return {"mes_data_range": [str(df.index.min()), str(df.index.max())],
            "unused_rth_sessions": int(len(days)),
            "unused_down_sessions": int(len(down)),
            "unused_down_sections": len(secs),
            "unused_window": [str(pd.Timestamp(start).date()), str(pd.Timestamp(end).date())],
            "min_observation_rule": "3 ended DOWN sections, each >=10 legs, total >=60 legs",
            "data_blocked": True,
            "reason": "2020-2025 window was used to select/hypothesise A4; 2026 has too few "
                      "DOWN sections/trades to meet the pre-registered minimum; no independent "
                      "MES period is used as evidence",
            "prospective_record_spec": [
                "freeze signal/stop/size rules and account constraints before start",
                "record every DOWN section start/end, legs, net, fees, truncations, account DD",
                "record true monthly contracts, margins, tick/latency and paper fills",
                "minimum 3 ended DOWN sections, each >=10 legs, total >=60 before any promotion",
                "no threshold tuning on the independent period"]}


def run(ctx: "matrix.Ctx", run_dir) -> dict:
    start, end = pd.Timestamp(common.WINDOW["external_start"]), pd.Timestamp(common.WINDOW["external_end"])
    b0 = matrix.execute(ctx, "A4", "b0", with_leg=False, tag="b0_same")
    dyn = matrix.execute(ctx, "A4", "shared", tag="dynamic_shared")
    only = matrix.execute(ctx, "A4", "legonly", tag="mes_only")
    # locked B0 size: standalone B0 decision at each signal day, no future information
    lock = lock_from_signals(b0.get("signals"))
    cfg = matrix.make_cfg(ctx, "A4", "shared")
    cfg.b0_qty_lock = lock
    locked = lab_engine.run_case(ctx.mnq_for("A4"), ctx.leg["A4"], cfg, arm="A4",
                                 with_leg=True, name="locked_shared")
    dyn_legs = _legs(dyn); lock_legs = _legs(locked); only_legs = _legs(only)
    dyn_b0 = _b0s(dyn); lock_b0 = _b0s(locked); base_b0 = _b0s(b0)
    # locked truncations: lock qty vs actual B0 qty in the locked account
    trunc = []
    if len(lock_b0) and len(base_b0):
        m = lock_b0.merge(base_b0[["signal_dt", "size"]], on="signal_dt", suffixes=("_lock", "_base"))
        trunc = m[m["size_lock"] < m["size_base"]].to_dict("records")
    sections = _sections(set(pd.Timestamp(d).date() for d in ctx.down), start, end)
    sec_rows = _section_rows(dyn_legs, dyn["daily"], b0["daily"], sections, start, end,
                             b0_trades=dyn_b0)
    buffer = _drawdown_buffer(b0["daily"], dyn["daily"])
    mes_net = float(dyn_legs["net"].sum()) if len(dyn_legs) else 0.0
    out = {
        "accounts": {
            "dynamic_shared": {"metrics": r2_metrics.account_metrics(dyn["daily"]),
                               "yearly": r2_metrics.yearly_metrics(dyn["daily"]),
                               "legs": r2_metrics.trade_metrics(dyn_legs),
                               "b0": r2_metrics.trade_metrics(dyn_b0)},
            "locked_shared": {"metrics": r2_metrics.account_metrics(locked["daily"]),
                              "yearly": r2_metrics.yearly_metrics(locked["daily"]),
                              "legs": r2_metrics.trade_metrics(lock_legs),
                              "b0": r2_metrics.trade_metrics(lock_b0)},
            "mes_only": {"metrics": r2_metrics.account_metrics(only["daily"]),
                         "yearly": r2_metrics.yearly_metrics(only["daily"]),
                         "legs": r2_metrics.trade_metrics(only_legs)},
            "b0_same": {"metrics": r2_metrics.account_metrics(b0["daily"]),
                        "yearly": r2_metrics.yearly_metrics(b0["daily"]),
                        "b0": r2_metrics.trade_metrics(base_b0)},
        },
        "reproduction": {
            "dynamic_legs": int(len(dyn_legs)), "dynamic_leg_net": mes_net,
            "dynamic_b0_trades": int(len(dyn_b0)),
            "target_legs_127": len(dyn_legs) == 127, "target_net_9222_50": abs(mes_net - 9222.50) < 0.01,
            "target_b0_512": len(dyn_b0) == 512,
            "delta_equity": float(dyn["ending_equity"] - b0["ending_equity"]),
            "locked_legs": int(len(lock_legs)),
            "locked_leg_net": float(lock_legs["net"].sum()) if len(lock_legs) else 0.0,
            "locked_truncations": len(trunc),
            "locked_truncation_examples": trunc[:5],
            "mes_only_legs": int(len(only_legs)),
            "mes_only_net": float(only_legs["net"].sum()) if len(only_legs) else 0.0,
        },
        "down_sections": sec_rows,
        "ex_best_section": sorted(sec_rows, key=lambda r: r["leg_net"])[:-1] if len(sec_rows) > 1 else sec_rows,
        "drawdown_buffer": buffer,
        "main_drawdowns": _main_drawdowns(b0["daily"], dyn["daily"]),
        "ex_best_section": {
            "total_leg_net": mes_net,
            "best_section_net": max((r["leg_net"] for r in sec_rows), default=0.0),
            "ex_best_section_net": mes_net - max((r["leg_net"] for r in sec_rows), default=0.0)},
        "resize": {
            "dynamic_b0_qty_sum": int(dyn_b0["size"].sum()) if len(dyn_b0) else 0,
            "standalone_b0_qty_sum": int(base_b0["size"].sum()) if len(base_b0) else 0,
            "dynamic_vs_locked_ending": float(dyn["ending_equity"] - locked["ending_equity"]),
            "locked_vs_dynamic_leg_net": float((lock_legs["net"].sum() if len(lock_legs) else 0)
                                               - mes_net)},
        "independent_data": independent_inventory(ctx),
    }
    pd.DataFrame(sec_rows).to_csv(run_dir / "mes_sections.csv", index=False)
    dyn_legs.assign(account="dynamic").to_csv(run_dir / "mes_dynamic_legs.csv", index=False)
    lock_legs.assign(account="locked").to_csv(run_dir / "mes_locked_legs.csv", index=False)
    only_legs.assign(account="mes_only").to_csv(run_dir / "mes_only_legs.csv", index=False)
    for k, v in (("b0", b0), ("dynamic", dyn), ("locked", locked), ("only", only)):
        v["daily"].rename("equity").to_csv(run_dir / f"mes_{k}_daily.csv", index_label="dt")
        v["orders"].to_csv(run_dir / f"mes_{k}_orders.csv", index=False)
        v["trades"].to_csv(run_dir / f"mes_{k}_trades.csv", index=False)
    common.json_write(run_dir / "mes_summary.json", out)
    return out
