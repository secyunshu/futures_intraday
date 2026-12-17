"""R1.1 frozen experiment matrix: fixes + full re-acceptance.

    python src/matrix.py <run_id> [--arms ...] [--no-stress]

Runs, per R1.1 PROTOCOL:
  main   : 6 arms x {paired B0, diagnostic leg, shared} + 9 stress scenarios
  instart: paired B0 / shared / diagnostic restarted at each instrument's first
           complete available session (no pre-listing compounding)
  mountctl: external leg feed mounted but trading disabled -> must match single-stream B0
  alt    : scenario-cost-sized B0 ledger (kept as a separate column)
Everything is written into the R1.1 run cache; the R1 cache is read-only.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd

import attrib
import bootstrap
import common
import datagate
import feeds
import ledger
import metrics
import mnq_baseline as B
from common import CASH, FROZEN, WINDOW, spec
from lab_engine import RunCfg, run_case

EXT_END = pd.Timestamp(WINDOW["external_end"])
BASE_START = pd.Timestamp(WINDOW["external_start"])
ARM_ORDER = ["A1", "A2", "A3", "A4", "B1", "C1"]
SCENARIOS = {
    "base": dict(commission_mult=1.0, slip_ticks=1.0, margin_mult=1.0),
    "comm2": dict(commission_mult=2.0, slip_ticks=1.0, margin_mult=1.0),
    "slip2": dict(commission_mult=1.0, slip_ticks=2.0, margin_mult=1.0),
    "comm2_slip2": dict(commission_mult=2.0, slip_ticks=2.0, margin_mult=1.0),
    "margin1.5": dict(commission_mult=1.0, slip_ticks=1.0, margin_mult=1.5),
    "margin2": dict(commission_mult=1.0, slip_ticks=1.0, margin_mult=2.0),
}
COST_SCENS = ("comm2", "slip2", "comm2_slip2", "margin1.5", "margin2")
MISS_SEEDS = (1, 2, 3)
OLD = common.CACHE_ROOT.parent / "incremental_20261212/round1_20261212"
ORIG_R11 = common.CACHE_ROOT.parent / "incremental_r11/round1_r11"
OPEN_ROWS: list[dict] = []


# --------------------------------------------------------------------------- #
# context
# --------------------------------------------------------------------------- #
class Ctx:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.regime = B.regime_series()
        self.raw = B.raw_bars()
        self.down = frozenset(pd.Timestamp(d).date() for d, v in self.regime.items() if v < 0)
        self.up = frozenset(pd.Timestamp(d).date() for d, v in self.regime.items() if v > 0)
        t0 = time.time()
        self.mnq_full = feeds.build_mnq_feed(self.regime, None, self.raw.close)
        self.mnq_ext = feeds.build_mnq_feed(self.regime, EXT_END, self.raw.close)
        print(f"[ctx] MNQ feeds built in {time.time() - t0:.1f}s", flush=True)
        self.leg: dict[str, pd.DataFrame] = {}
        self.opp: dict[str, pd.DataFrame] = {}
        self.leg_pad2: dict[str, pd.DataFrame] = {}
        self.starts: dict[str, pd.Timestamp] = {}
        self.eligible: dict[str, pd.DatetimeIndex] = {}
        for arm in ARM_ORDER:
            cfg = FROZEN["arms"][arm]
            if cfg["group"] == "C":
                self.starts[arm] = BASE_START
                # C1 trades MNQ: use MNQ's own complete valid calendar through 2026-12-10
                self.eligible[arm] = datagate.mnq_eligible_sessions()
                continue
            self.leg[arm], self.opp[arm] = feeds.build_leg_feed(arm, pad=0)
            self.leg_pad2[arm], _ = feeds.build_leg_feed(arm, pad=2)
            self.starts[arm] = max(BASE_START, common.first_complete_session(cfg["instrument"]))
            self.eligible[arm] = datagate.eligible_sessions(cfg["instrument"])
        print("[ctx] leg feeds built", flush=True)

    def mnq_for(self, arm: str, start: pd.Timestamp | None = None) -> pd.DataFrame:
        base = self.mnq_ext if FROZEN["arms"][arm]["window"] == "external" else self.mnq_full
        if start is None or start <= base.index[0]:
            return base
        return base[base.index >= start]

    def window_end(self, arm: str) -> pd.Timestamp:
        return EXT_END if FROZEN["arms"][arm]["window"] == "external" else pd.Timestamp(WINDOW["full_end"])


# --------------------------------------------------------------------------- #
# one run
# --------------------------------------------------------------------------- #
def make_cfg(ctx: Ctx, arm: str, mode: str, *, missed=frozenset(), b0_state=None,
             b0_first_stop=None, scen: dict | None = None, allow_leg: bool = True,
             b0_scenario_sizing: bool = False) -> RunCfg:
    cfg = FROZEN["arms"][arm]
    sc = scen or SCENARIOS["base"]
    return RunCfg(
        mode=mode, arm=arm, instrument=cfg["instrument"], group=cfg["group"],
        leg_exit_label=FROZEN["b1"]["exit_label"] if cfg["group"] == "B" else FROZEN["a_group"]["exit_label"],
        down_days=ctx.down, up_days=ctx.up, b0_state=b0_state, b0_first_stop=b0_first_stop,
        missed=missed, mnq_margin=spec("MNQ")["margin"],
        margin_mult=sc["margin_mult"], commission_mult=sc["commission_mult"],
        slip_mult=sc["slip_ticks"], allow_b0=True, allow_leg=allow_leg,
        b0_scenario_sizing=b0_scenario_sizing,
    )


def execute(ctx: Ctx, arm: str, mode: str, *, scen_name: str = "base", leg_pad: int = 0,
            missed=frozenset(), b0_state=None, b0_first_stop=None, tag: str = "",
            with_leg: bool = True, start: pd.Timestamp | None = None,
            allow_leg: bool = True, b0_scenario_sizing: bool = False,
            leg_override: pd.DataFrame | None = None) -> dict:
    sc = SCENARIOS[scen_name]
    cfg = make_cfg(ctx, arm, mode, missed=missed, b0_state=b0_state, b0_first_stop=b0_first_stop,
                   scen=sc, allow_leg=allow_leg, b0_scenario_sizing=b0_scenario_sizing)
    leg = None
    if FROZEN["arms"][arm]["group"] != "C":
        leg = ctx.leg_pad2[arm] if leg_pad == 2 else ctx.leg[arm]
    if leg_override is not None:
        leg = leg_override
    t0 = time.time()
    res = run_case(ctx.mnq_for(arm, start), leg, cfg, arm=arm, name=tag or f"{arm}_{mode}_{scen_name}",
                   with_leg=with_leg, commission_mult=sc["commission_mult"],
                   slip_ticks=sc["slip_ticks"], margin_mult=sc["margin_mult"])
    res.update(seconds=round(time.time() - t0, 2), tag=tag or f"{arm}_{mode}_{scen_name}",
               mode=mode, scen=scen_name, leg_pad=leg_pad, missed_n=len(missed),
               start=(str(start) if start is not None else None),
               allow_leg=allow_leg, b0_scenario_sizing=b0_scenario_sizing)
    add_metrics(res, arm)
    for p_ in res.get("open_positions", []):
        OPEN_ROWS.append({**p_, "case": tag})
    print(f"  {res['tag']:38s} trades {len(res['trades']):4d} end {res['ending_equity']:12.2f} "
          f"cagr {res['m']['cagr_pct']:7.2f} dd {res['m']['max_dd_pct']:7.2f} "
          f"sharpe {res['m']['sharpe']:.3f} leg {res['m']['leg_net']:9.2f} "
          f"{'DATA_BLOCKED' if res['data_blocked'] else ''} {res['seconds']:.1f}s", flush=True)
    return res


def add_metrics(res: dict, arm: str) -> None:
    m = metrics.stats(res["daily"])
    m.update(metrics.mtm_stats(res["marks"]))
    m["margin_peak"] = metrics.margin_peak(res["marks"], res["cfg"].instrument, res["cfg"].margin_mult)
    tr = res["trades"]
    if len(tr):
        leg = tr[tr["kind"] == "LEG"]
        m.update({f"leg_{k}": v for k, v in metrics.trade_stats(leg).items()})
        m["mnq_net"] = attrib.realized_net(tr, "MNQ")
        m["leg_net"] = attrib.realized_net(tr, "LEG")
        m["leg_trades"] = int(len(leg))
        m["mnq_trades"] = int((tr["kind"] == "MNQ").sum())
        post_col = "post_entry_risk_pct" if "post_entry_risk_pct" in leg else "actual_risk_pct"
        m["risk_planned_over_pct"] = int((leg["planned_risk_pct"] > 0.005 + 1e-12).sum()) if "planned_risk_pct" in leg else 0
        m["risk_post_over_count"] = int((leg[post_col] > 0.005 + 1e-12).sum()) if post_col in leg else 0
        m["risk_realized_over_count"] = int((leg["realized_loss_pct"] > 0.005 + 1e-12).sum()) if "realized_loss_pct" in leg else 0
        m["risk_post_max_pct"] = float(leg[post_col].max()) if len(leg) and post_col in leg else float("nan")
        m["risk_realized_max_pct"] = float(leg["realized_loss_pct"].max()) if len(leg) and "realized_loss_pct" in leg else float("nan")
        m["risk_actual_over_pct"] = m["risk_post_over_count"]  # legacy alias
        m["risk_actual_max_pct"] = m["risk_post_max_pct"]
    else:
        m.update({"leg_net": 0.0, "mnq_net": 0.0, "leg_trades": 0, "mnq_trades": 0,
                  "risk_planned_over_pct": 0, "risk_actual_over_pct": 0,
                  "risk_actual_max_pct": float("nan"), "leg_closed_trades": 0,
                  "leg_win_rate_pct": float("nan"), "leg_profit_factor": float("nan"),
                  "leg_net_expectancy": float("nan"), "leg_gross_net": 0.0, "leg_fees": 0.0,
                  "leg_stop_rate_pct": float("nan"), "leg_avg_hold_min": float("nan"),
                  "leg_data_incomplete_trades": 0})
    m["errors"] = len(res["errors"])
    m["data_issues"] = len(res["data_issues"])
    m["data_blocked"] = bool(res["data_blocked"])
    m["risk_anomalies"] = int(m.get("risk_planned_over_pct", 0))
    years = m["years"]
    m["leg_trades_per_year"] = float(m["leg_trades"] / years) if years > 0 else float("nan")
    res["m"] = m


# --------------------------------------------------------------------------- #
# b0 state / first-stop / masks
# --------------------------------------------------------------------------- #
def build_b0_state(b0: dict) -> dict:
    pos = {dt: (int(p), 0) for dt, p in zip(b0["marks"].index, b0["marks"]["mnq_pos"])}
    sig = b0["signals"]
    if len(sig):
        armed = sig[sig["outcome"] == "ARMED"] if "outcome" in sig.columns else sig
        for dt in pd.to_datetime(armed["signal_dt"]):
            cur = pos.get(dt, (0, 0))
            pos[dt] = (cur[0], 1)
    return pos


def build_b0_first_stop(b0: dict) -> dict:
    out: dict = {}
    tr = b0["trades"]
    if tr is None or len(tr) == 0:
        return out
    for _, t in tr.iterrows():
        d = pd.Timestamp(t["entry_dt"]).date()
        if d in out:
            continue
        if pd.Timestamp(t["exit_dt"]).date() == d and t["reason"] == "STOP":
            out[d] = {"stop_label": pd.Timestamp(t["exit_dt"]).strftime("%H:%M"),
                      "entry_ref": int(t["entry_ref"]) if np.isfinite(t.get("entry_ref", np.nan)) else None}
        else:
            out[d] = {"stop_label": None, "entry_ref": None}
    return out


def signal_day_mask(opp: pd.DataFrame, seeds: tuple[int, ...]) -> dict[int, list[str]]:
    trig = sorted(opp.loc[opp["outcome"] == "TRIGGER", "session"].astype(str).tolist())
    n = len(trig)
    k = int(math.floor(0.10 * n))
    out: dict[int, list[str]] = {}
    for seed in seeds:
        rng = np.random.RandomState(seed)
        pick = sorted(rng.choice(np.arange(n), size=k, replace=False).tolist()) if k else []
        out[seed] = [trig[i] for i in pick]
    return out


def arm_prereq_days(ctx: "Ctx", arm: str, b0: dict) -> int:
    """Number of eligible days on which THIS arm could actually open a new leg.

    R1.1a item 3: the 150-trade ceiling must use real prerequisites, not the whole
    calendar.  A arms need an eligible DOWN day; B1 needs MNQ flat at 07:00; C1
    needs a same-day first-order stop with enough session left for a re-entry.
    """
    cfg = FROZEN["arms"][arm]
    window_start = pd.Timestamp("2020-04-27")
    window_end = ctx.window_end(arm)
    elig = ctx.eligible[arm]
    elig = elig[(elig >= window_start) & (elig <= window_end)]
    if cfg["group"] == "A":
        down = pd.DatetimeIndex(sorted(ctx.down))
        return int(len(elig.intersection(down)))
    if cfg["group"] == "B":
        marks = b0["marks"]
        flat_0700 = set()
        for ts, pos in zip(marks.index, marks["mnq_pos"]):
            if ts.strftime("%H:%M") == "07:00" and int(pos) == 0:
                flat_0700.add(pd.Timestamp(ts).normalize())
        return int(sum(1 for d in elig if pd.Timestamp(d) in flat_0700))
    # C1: same-day first order STOP with exit label <= 14:45 (room before 15:15)
    tr = b0["trades"]
    if tr is None or len(tr) == 0:
        return 0
    cnt = 0
    seen = set()
    for _, t in tr.iterrows():
        d = pd.Timestamp(t["entry_dt"]).normalize()
        if d in seen or d not in set(pd.Timestamp(x) for x in elig):
            continue
        seen.add(d)
        if pd.Timestamp(t["exit_dt"]).normalize() == d and t["reason"] == "STOP":
            if pd.Timestamp(t["exit_dt"]).strftime("%H:%M") <= "14:45":
                cnt += 1
    return int(cnt)


def c1_trigger_sessions(diag: dict) -> list[str]:
    sig = diag["signals"]
    if sig is None or len(sig) == 0 or "outcome" not in sig.columns:
        return []
    return sorted(sig.loc[sig["outcome"] == "ARMED", "session"].astype(str).tolist())


# --------------------------------------------------------------------------- #
# verdict
# --------------------------------------------------------------------------- #
def subperiod_nets(trades: pd.DataFrame) -> dict:
    if trades is None or len(trades) == 0:
        return {"n_2020_2022": 0.0, "n_2023_plus": 0.0, "n_ex_best_year": 0.0, "per_year": {}}
    leg = trades[trades["kind"] == "LEG"].copy()
    if len(leg) == 0:
        return {"n_2020_2022": 0.0, "n_2023_plus": 0.0, "n_ex_best_year": 0.0, "per_year": {}}
    leg["year"] = pd.to_datetime(leg["exit_dt"]).dt.year
    per_year = {int(y): float(v) for y, v in leg.groupby("year")["net"].sum().items()}
    best = max(per_year.values()) if per_year else 0.0
    return {
        "n_2020_2022": float(leg[leg["year"] <= 2022]["net"].sum()),
        "n_2023_plus": float(leg[leg["year"] >= 2023]["net"].sum()),
        "n_ex_best_year": float(sum(per_year.values()) - best) if per_year else 0.0,
        "best_year": int(max(per_year, key=per_year.get)) if per_year else None,
        "per_year": per_year,
    }


def decide(arm: str, base_b0: dict, base_shared: dict, diag: dict, stress: dict[str, dict],
           diff: pd.DataFrame, bridge: dict, instart: dict | None = None) -> dict:
    b0, sh = base_b0["m"], base_shared["m"]
    leg_trades = int(sh.get("leg_trades", 0))
    reasons: list[str] = []
    exec_status = "VERIFIED"
    if base_shared["errors"]:
        exec_status = "ENGINE_BLOCKED"
        reasons.append(f"engine errors: {base_shared['errors'][:2]}")
    if abs(bridge["residual"]) > 0.01 or abs(bridge["shared_recon_error"]) > 0.01 or abs(bridge["b0_recon_error"]) > 0.01:
        exec_status = "RECON_FAILED"
        reasons.append(f"bridge residual {bridge['residual']:.4f}")
    if sh.get("risk_planned_over_pct", 0) > 0:
        exec_status = "ENGINE_BLOCKED"
        reasons.append(f"{sh['risk_planned_over_pct']} new-leg orders exceeded 0.5% planned risk")
    if base_shared["data_blocked"]:
        exec_status = "DATA_BLOCKED"
        reasons.append(f"data issues: {base_shared['data_issues'][:2]}")
    if leg_trades == 0:
        return {"arm": arm, "role": FROZEN["arms"][arm]["role"], "exec_status": exec_status,
                "verdict": "NO_TRADES", "reasons": reasons + ["no new-leg closed trades"],
                "evidence": "PROXY_ONLY"}
    cagr_delta = sh["cagr_pct"] - b0["cagr_pct"]
    sharpe_delta = sh["sharpe"] - b0["sharpe"]
    dd_delta_abs = abs(sh["max_dd_pct"]) - abs(b0["max_dd_pct"])
    crowded = int((diff["category"] == "CROWDED").sum()) if len(diff) else 0
    rejected = []
    if sh["leg_net"] <= 0:
        rejected.append(f"new-leg net <= 0 ({sh['leg_net']:.2f})")
    if cagr_delta <= 0:
        rejected.append(f"CAGR not improved ({cagr_delta:+.3f} pp)")
    if sharpe_delta < 0:
        rejected.append(f"Sharpe decreased ({sharpe_delta:+.4f})")
    if dd_delta_abs > 1.0:
        rejected.append(f"daily DD worsened by {dd_delta_abs:.2f} pp")
    if crowded > 0:
        rejected.append(f"{crowded} original MNQ signals crowded out")
    if rejected:
        return {"arm": arm, "role": FROZEN["arms"][arm]["role"], "exec_status": exec_status,
                "verdict": "REJECT", "reasons": reasons + rejected, "evidence": "PROXY_ONLY",
                "cagr_delta_pp": cagr_delta, "sharpe_delta": sharpe_delta,
                "dd_delta_abs_pp": dd_delta_abs, "leg_net": sh["leg_net"]}
    sp = subperiod_nets(base_shared["trades"])
    yc = pd.to_datetime(base_shared["trades"][base_shared["trades"]["kind"] == "LEG"]["exit_dt"]).dt.year.value_counts()
    checks = {
        "closed_ge_100": leg_trades >= 100,
        "years_ge10_ge_3": int((yc >= 10).sum()) >= 3,
        "cagr_gain_ge_2pp": cagr_delta >= 2.0,
        "sharpe_gain_ge_0.10": sharpe_delta >= 0.10,
        "daily_dd_not_worse": sh["max_dd_pct"] >= b0["max_dd_pct"] - 1e-9,
        "mtm_dd_not_worse": sh["mtm_max_dd_pct"] >= b0["mtm_max_dd_pct"] - 1e-9,
        "worst5_not_lower": sh["worst5pct_mean_pct"] >= b0["worst5pct_mean_pct"] - 1e-9,
        "new_leg_both_subperiods_positive": sp["n_2020_2022"] > 0 and sp["n_2023_plus"] > 0,
        "new_leg_ex_best_year_positive": sp["n_ex_best_year"] > 0,
    }
    for scen in ("comm2_slip2", "margin1.5"):
        st = stress.get(scen)
        checks[f"stress_{scen}_cagr_positive"] = bool(st and st["cagr_delta"] > 0)
    if instart is not None:
        checks["instart_new_leg_net_positive"] = float(instart["leg_net"]) > 0
    verdict = "REVIEW_CANDIDATE" if all(checks.values()) else "INCONCLUSIVE"
    return {"arm": arm, "role": FROZEN["arms"][arm]["role"], "exec_status": exec_status,
            "verdict": verdict, "reasons": reasons, "checks": checks, "evidence": "PROXY_ONLY",
            "cagr_delta_pp": cagr_delta, "sharpe_delta": sharpe_delta,
            "dd_delta_abs_pp": dd_delta_abs, "leg_net": sh["leg_net"], "subperiods": sp}


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(run_id: str, arms: list[str], do_stress: bool = True) -> dict:
    run_dir = common.CACHE_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "logs").mkdir(exist_ok=True)
    (run_dir / "failures").mkdir(exist_ok=True)
    t_start = time.time()
    log = open(run_dir / "logs" / "matrix.log", "w")

    def say(msg: str) -> None:
        print(msg, flush=True)
        log.write(msg + "\n")
        log.flush()

    common.verify_input_hashes()
    ctx = Ctx(run_dir)
    say(f"[matrix] R1.1 run_id={run_id} arms={arms} stress={do_stress}")

    b0_cache: dict[str, dict] = {}
    b0_stress: dict[str, dict[str, dict]] = {}
    b0_alt: dict[str, dict] = {}
    for win in ("external", "full"):
        arm0 = "A1" if win == "external" else "C1"
        b0_cache[win] = execute(ctx, arm0, "b0", tag=f"B0_{win}_base", with_leg=False)
        b0_stress[win] = {}
        if do_stress:
            for scen in COST_SCENS:
                b0_stress[win][scen] = execute(ctx, arm0, "b0", scen_name=scen,
                                               tag=f"B0_{win}_{scen}", with_leg=False)
            b0_alt[win] = {}
            for scen in ("comm2_slip2", "margin1.5", "margin2"):
                b0_alt[win][scen] = execute(ctx, arm0, "b0", scen_name=scen,
                                            tag=f"B0_{win}_altsized_{scen}", with_leg=False,
                                            b0_scenario_sizing=True)
    b0_state = {win: build_b0_state(res) for win, res in b0_cache.items()}
    b0_first = {win: build_b0_first_stop(res) for win, res in b0_cache.items()}
    common.json_write(run_dir / "failures" / "b0_first_stop.json",
                      {w: {str(k): v for k, v in s.items()} for w, s in b0_first.items()})

    summary_rows: list[dict] = []
    annual_frames: list[pd.DataFrame] = []
    stress_rows: list[dict] = []
    trade_frames: list[pd.DataFrame] = []
    signal_frames: list[pd.DataFrame] = []
    order_frames: list[pd.DataFrame] = []
    daily_frames: list[pd.DataFrame] = []
    diff_frames: list[pd.DataFrame] = []
    recon: dict = {}
    verdicts: list[dict] = []
    boot_pairs: list[tuple[str, pd.Series, pd.Series]] = []
    masks_all: dict = {}
    opp_frames: list[pd.DataFrame] = []
    data_issue_rows: list[dict] = []
    freq_rows: list[dict] = []
    mountctl_rows: list[dict] = []
    control_rows: list[dict] = []
    instart_rows: list[dict] = []
    alt_rows: list[dict] = []

    for arm in arms:
        cfg = FROZEN["arms"][arm]
        win = cfg["window"]
        b0 = b0_cache[win]
        say(f"\n[matrix] === arm {arm} ({cfg['instrument']}, {win}) start={ctx.starts[arm]} ===")

        diag = execute(ctx, arm, "legonly", b0_state=b0_state[win], b0_first_stop=b0_first[win],
                       tag=f"{arm}_diag_leg_base")
        assigned = execute(ctx, arm, "shared", tag=f"{arm}_shared_base")
        diff = attrib.classify_mnq(assigned["trades"], b0["trades"])
        br = attrib.bridge(assigned, b0)
        recon[arm] = br
        data_issue_rows.extend([{**d, "case": f"{arm}_shared_base"} for d in assigned["data_issues"]])

        # instrument-start control (only when it differs from the main window start)
        instart = None
        if cfg["group"] != "C" and ctx.starts[arm] > BASE_START:
            b0_i = execute(ctx, arm, "b0", with_leg=False, start=ctx.starts[arm],
                           tag=f"{arm}_instart_paired_b0")
            diag_i = execute(ctx, arm, "legonly", b0_state=build_b0_state(b0_i),
                             b0_first_stop=build_b0_first_stop(b0_i), start=ctx.starts[arm],
                             tag=f"{arm}_instart_diag_leg")
            shared_i = execute(ctx, arm, "shared", start=ctx.starts[arm], tag=f"{arm}_instart_shared")
            instart = {"shared": shared_i["m"], "b0": b0_i["m"], "diag": diag_i["m"],
                       "leg_net": shared_i["m"]["leg_net"], "leg_trades": shared_i["m"]["leg_trades"]}
            instart_rows.append({"arm": arm, "window": "instart", "start": str(ctx.starts[arm]),
                                 "b0_cagr_pct": b0_i["m"]["cagr_pct"],
                                 "shared_cagr_pct": shared_i["m"]["cagr_pct"],
                                 "b0_sharpe": b0_i["m"]["sharpe"], "shared_sharpe": shared_i["m"]["sharpe"],
                                 "b0_dd_pct": b0_i["m"]["max_dd_pct"], "shared_dd_pct": shared_i["m"]["max_dd_pct"],
                                 "leg_trades": shared_i["m"]["leg_trades"], "leg_net": shared_i["m"]["leg_net"],
                                 "diag_leg_net": diag_i["m"]["leg_net"],
                                 "diag_leg_trades": diag_i["m"]["leg_trades"]})
            for label, res in (("instart_paired_b0", b0_i), ("instart_diag_leg", diag_i),
                               ("instart_shared", shared_i)):
                summary_rows.append(_summary_row(arm, label, res["m"], b0_i["m"]))
                trade_frames.append(_tag_trades(res, f"{arm}_{label}"))
                daily_frames.append(_tag_daily(res, f"{arm}_{label}"))
                if len(res["signals"]):
                    s = res["signals"].copy(); s["case"] = f"{arm}_{label}"; signal_frames.append(s)
                if len(res["orders"]):
                    o = res["orders"].copy(); o["case"] = f"{arm}_{label}"; order_frames.append(o)
            data_issue_rows.extend([{**d, "case": f"{arm}_instart_shared"} for d in shared_i["data_issues"]])
        else:
            instart_rows.append({"arm": arm, "window": "instart", "start": str(ctx.starts[arm]),
                                 "note": "same start as main window; main result reused",
                                 "b0_cagr_pct": b0["m"]["cagr_pct"], "shared_cagr_pct": assigned["m"]["cagr_pct"],
                                 "leg_trades": assigned["m"]["leg_trades"], "leg_net": assigned["m"]["leg_net"],
                                 "diag_leg_net": diag["m"]["leg_net"]})
            instart = {"leg_net": assigned["m"]["leg_net"], "leg_trades": assigned["m"]["leg_trades"]}

        # 15:45 single-item control (A group): feed without the 15:45 label vs full feed
        if cfg["group"] == "A":
            old_leg = ctx.leg[arm][ctx.leg[arm].index.strftime("%H:%M") != "15:45"]
            res_old = execute(ctx, arm, "shared", leg_override=old_leg, tag=f"{arm}_shared_no1545")
            control_rows.append({
                "arm": arm, "control": "drop_15:45_bar",
                "daily_max_abs_diff": float((res_old["daily"].reindex(assigned["daily"].index)
                                             - assigned["daily"]).abs().max()),
                "trades_changed": int((len(res_old["trades"]) != len(assigned["trades"])) or
                                      (res_old["trades"][["signal_dt", "exit_dt", "reason", "net"]]
                                       .reset_index(drop=True).astype(str)
                                       != assigned["trades"][["signal_dt", "exit_dt", "reason", "net"]]
                                       .reset_index(drop=True).astype(str)).any().any()),
                "new_leg_net_drop1545": res_old["m"]["leg_net"],
                "new_leg_net_full": assigned["m"]["leg_net"],
                "expectation": "daily equity diff < 0.01 USD",
                "passed": bool(abs(float((res_old["daily"].reindex(assigned["daily"].index)
                                          - assigned["daily"]).abs().max())) < 0.01),
            })
            trade_frames.append(_tag_trades(res_old, f"{arm}_shared_no1545"))
            daily_frames.append(_tag_daily(res_old, f"{arm}_shared_no1545"))
            _append_orders_signals(order_frames, signal_frames, res_old, f"{arm}_shared_no1545")

        # mount control: external feed mounted, leg trading disabled -> equals paired B0
        if cfg["group"] != "C":
            mount = execute(ctx, arm, "shared", allow_leg=False, tag=f"{arm}_mountctl_b0")
            _append_orders_signals(order_frames, signal_frames, mount, f"{arm}_mountctl_b0")
            same = _same_ledger(mount, b0)
            mountctl_rows.append({"arm": arm, "trades_match": same["trades"], "daily_max_diff": same["daily"],
                                  "mnq_trades": len(mount["trades"]), "b0_trades": len(b0["trades"])})

        stress_metrics: dict[str, dict] = {}
        if do_stress:
            for scen in COST_SCENS:
                res_s = execute(ctx, arm, "shared", scen_name=scen, tag=f"{arm}_shared_{scen}")
                b0_s = b0_stress[win][scen]
                stress_metrics[scen] = {"shared": res_s["m"], "b0": b0_s["m"],
                                        "cagr_delta": res_s["m"]["cagr_pct"] - b0_s["m"]["cagr_pct"],
                                        "sharpe_delta": res_s["m"]["sharpe"] - b0_s["m"]["sharpe"],
                                        "leg_net": res_s["m"]["leg_net"]}
                stress_rows.append(_stress_row(arm, scen, "shared", res_s["m"], b0_s["m"], res_s))
                stress_rows.append(_stress_row(arm, scen, "paired_b0", b0_s["m"], b0_s["m"], b0_s))
                trade_frames.append(_tag_trades(res_s, f"{arm}_shared_{scen}"))
                daily_frames.append(_tag_daily(res_s, f"{arm}_shared_{scen}"))
                _append_orders_signals(order_frames, signal_frames, res_s, f"{arm}_shared_{scen}")
                data_issue_rows.extend([{**d, "case": f"{arm}_shared_{scen}"} for d in res_s["data_issues"]])
            for scen, alt in b0_alt.get(win, {}).items():
                alt_rows.append({"arm": arm, "scenario": scen,
                                 "b0_frozen_cagr_pct": b0_stress[win][scen]["m"]["cagr_pct"],
                                 "b0_scen_sized_cagr_pct": alt["m"]["cagr_pct"],
                                 "b0_frozen_dd_pct": b0_stress[win][scen]["m"]["max_dd_pct"],
                                 "b0_scen_sized_dd_pct": alt["m"]["max_dd_pct"],
                                 "note": "main ledger keeps frozen MNQ sizing; this is the alternate column"})
            if cfg["group"] != "C":
                res_r = execute(ctx, arm, "shared", leg_pad=2, tag=f"{arm}_shared_rollpad2")
                stress_metrics["rollpad2"] = {"shared": res_r["m"], "b0": b0["m"],
                                              "cagr_delta": res_r["m"]["cagr_pct"] - b0["m"]["cagr_pct"],
                                              "sharpe_delta": res_r["m"]["sharpe"] - b0["m"]["sharpe"],
                                              "leg_net": res_r["m"]["leg_net"]}
                stress_rows.append(_stress_row(arm, "rollpad2", "shared", res_r["m"], b0["m"], res_r))
                stress_rows.append(_stress_row(arm, "rollpad2", "paired_b0", b0["m"], b0["m"], b0))
                trade_frames.append(_tag_trades(res_r, f"{arm}_shared_rollpad2"))
                daily_frames.append(_tag_daily(res_r, f"{arm}_shared_rollpad2"))
                _append_orders_signals(order_frames, signal_frames, res_r, f"{arm}_shared_rollpad2")
            opp_src = c1_trigger_sessions(diag) if cfg["group"] == "C" else None
            if cfg["group"] == "C":
                opp_tmp = pd.DataFrame({"outcome": ["TRIGGER"] * len(opp_src), "session": opp_src})
            else:
                opp_tmp = ctx.opp[arm]
            masks = signal_day_mask(opp_tmp, MISS_SEEDS)
            masks_all[arm] = {str(k): v for k, v in masks.items()}
            for seed, days in masks.items():
                missed = frozenset(pd.Timestamp(d).date() for d in days)
                res_m = execute(ctx, arm, "shared", missed=missed, tag=f"{arm}_shared_miss10_s{seed}")
                stress_metrics[f"miss10_s{seed}"] = {"shared": res_m["m"], "b0": b0["m"],
                                                     "cagr_delta": res_m["m"]["cagr_pct"] - b0["m"]["cagr_pct"],
                                                     "sharpe_delta": res_m["m"]["sharpe"] - b0["m"]["sharpe"],
                                                     "leg_net": res_m["m"]["leg_net"], "missed_n": len(missed)}
                stress_rows.append(_stress_row(arm, f"miss10_s{seed}", "shared", res_m["m"], b0["m"], res_m))
                stress_rows.append(_stress_row(arm, f"miss10_s{seed}", "paired_b0", b0["m"], b0["m"], b0))
                trade_frames.append(_tag_trades(res_m, f"{arm}_shared_miss10_s{seed}"))
                daily_frames.append(_tag_daily(res_m, f"{arm}_shared_miss10_s{seed}"))
                _append_orders_signals(order_frames, signal_frames, res_m, f"{arm}_shared_miss10_s{seed}")

        v = decide(arm, b0, assigned, diag, stress_metrics, diff, br, instart)
        v.update(window=win, start=str(ctx.starts[arm]),
                 diagnostic_leg_net=diag["m"]["leg_net"], diagnostic_leg_trades=diag["m"]["leg_trades"],
                 shared_leg_net=assigned["m"]["leg_net"], shared_leg_trades=assigned["m"]["leg_trades"],
                 trades_per_year=assigned["m"]["leg_trades_per_year"],
                 b0_cagr_pct=b0["m"]["cagr_pct"], shared_cagr_pct=assigned["m"]["cagr_pct"],
                 b0_sharpe=b0["m"]["sharpe"], shared_sharpe=assigned["m"]["sharpe"],
                 b0_dd_pct=b0["m"]["max_dd_pct"], shared_dd_pct=assigned["m"]["max_dd_pct"],
                 mtm_dd_shared_pct=assigned["m"]["mtm_max_dd_pct"],
                 mtm_dd_b0_pct=b0["m"]["mtm_max_dd_pct"],
                 risk_planned_over_pct=assigned["m"]["risk_planned_over_pct"],
                 risk_post_over_count=assigned["m"]["risk_post_over_count"],
                 risk_realized_over_count=assigned["m"]["risk_realized_over_count"],
                 risk_post_max_pct=assigned["m"]["risk_post_max_pct"],
                 risk_realized_max_pct=assigned["m"]["risk_realized_max_pct"],
                 risk_actual_over_pct=assigned["m"]["risk_actual_over_pct"],
                 risk_actual_max_pct=assigned["m"]["risk_actual_max_pct"],
                 data_issues=assigned["m"]["data_issues"],
                 instart_leg_net=instart["leg_net"] if instart else None,
                 instart_leg_trades=instart["leg_trades"] if instart else None,
                 total_trades=len(assigned["trades"]))
        verdicts.append(v)

        for label, res in (("paired_b0", b0), ("diag_leg", diag), ("shared", assigned)):
            summary_rows.append(_summary_row(arm, label, res["m"], b0["m"]))
            annual_frames.append(metrics.annual_table(res["daily"], f"{arm}__{label}"))
        for res, suffix in ((b0, "paired_b0"), (diag, "diag_leg_base"), (assigned, "shared_base")):
            trade_frames.append(_tag_trades(res, f"{arm}_{suffix}"))
            daily_frames.append(_tag_daily(res, f"{arm}_{suffix}"))
            data_issue_rows.extend([{**d, "case": f"{arm}_{suffix}"} for d in res["data_issues"]])
            if len(res["signals"]):
                s = res["signals"].copy(); s["case"] = f"{arm}_{suffix}"; signal_frames.append(s)
            if len(res["orders"]):
                o = res["orders"].copy(); o["case"] = f"{arm}_{suffix}"; order_frames.append(o)
        d = diff.copy(); d["arm"] = arm; diff_frames.append(d)
        boot_pairs.append((f"{arm}_shared_vs_b0", assigned["daily"], b0["daily"]))
        opp_frames.append(_opportunity(arm, ctx, assigned, diag, v, br))
        prereq = arm_prereq_days(ctx, arm, b0)
        freq_rows.append(metrics.frequency_stats(
            assigned["trades"], assigned["daily"], arm, ctx.eligible[arm],
            prereq_days=prereq))
        metrics.risk_15m(assigned["marks"], cfg["instrument"]).to_csv(
            run_dir / f"risk_15m_{arm}.csv", index_label="dt")
        metrics.risk_15m(b0["marks"], cfg["instrument"]).to_csv(
            run_dir / f"risk_15m_b0_{win}.csv", index_label="dt")

    # ---------------- writes -------------------------------------------------
    pd.DataFrame(summary_rows).to_csv(run_dir / "summary.csv", index=False)
    if annual_frames:
        pd.concat(annual_frames, ignore_index=True).to_csv(run_dir / "annual.csv", index=False)
    if stress_rows:
        pd.DataFrame(stress_rows).to_csv(run_dir / "stress.csv", index=False)
    pd.concat(trade_frames, ignore_index=True).to_csv(run_dir / "trades.csv", index=False)
    if signal_frames:
        pd.concat(signal_frames, ignore_index=True).to_csv(run_dir / "signals.csv", index=False)
    if order_frames:
        pd.concat(order_frames, ignore_index=True).to_csv(run_dir / "orders.csv", index=False)
    pd.concat(daily_frames, ignore_index=True).to_csv(run_dir / "daily.csv", index=False)
    pd.concat(diff_frames, ignore_index=True).to_csv(run_dir / "mnq_diff.csv", index=False)
    pd.concat(opp_frames, ignore_index=True).to_csv(run_dir / "opportunity.csv", index=False)
    pd.DataFrame(verdicts).to_csv(run_dir / "verdicts.csv", index=False)
    pd.DataFrame(freq_rows).to_csv(run_dir / "freq.csv", index=False)
    pd.DataFrame(mountctl_rows).to_csv(run_dir / "mount_control.csv", index=False)
    pd.DataFrame(OPEN_ROWS, columns=["case", "kind", "instrument", "qty", "entry_dt", "entry",
                                     "entry_fee", "last_close", "stop"]).to_csv(
        run_dir / "open_positions.csv", index=False)
    pd.DataFrame(control_rows).to_csv(run_dir / "control_1545.csv", index=False)
    pd.DataFrame(instart_rows).to_csv(run_dir / "instart.csv", index=False)
    if alt_rows:
        pd.DataFrame(alt_rows).to_csv(run_dir / "stress_alt_b0.csv", index=False)
    if data_issue_rows:
        pd.DataFrame(data_issue_rows).to_csv(run_dir / "data_issues.csv", index=False)
    else:
        pd.DataFrame(columns=["arm", "day", "reason", "kind", "blocked", "case"]).to_csv(
            run_dir / "data_issues.csv", index=False)
    common.json_write(run_dir / "reconciliation.json", recon)
    common.json_write(run_dir / "failures" / "missed_signal_masks.json", masks_all)
    bs = bootstrap.block_bootstrap_rows(boot_pairs, block=20, draws=10000, seed=20261212)
    bs.to_csv(run_dir / "bootstrap.csv", index=False)

    anomalies = datagate.build(run_dir)
    manifest = {
        "run_id": run_id, "revision": "R1.1",
        "protocol_sha256": _sha_of(common.RESEARCH / "PROTOCOL_R11.md"),
        "frozen_r11_sha256": _sha_of(common.RESEARCH / "config" / "frozen_r11.json"),
        "source_head": common.source_head(),
        "git_status": common.git_status_porcelain().splitlines(),
        "python": FROZEN["python"], "window": FROZEN["window"], "arms": arms,
        "scenarios": list(SCENARIOS) + ["rollpad2", "miss10_s1", "miss10_s2", "miss10_s3"],
        "inputs": {k: v["sha256"] for k, v in common.INPUTS.items()},
        "outputs": sorted(p.name for p in run_dir.glob("*") if p.is_file()),
        "not_run": ["tick/book replay, latency, real impact",
                    "real broker fees / maintenance margin / liquidation",
                    "true per-month contract rolls"],
        "seconds": round(time.time() - t_start, 1),
    }
    common.json_write(run_dir / "manifest.json", manifest)
    common.json_write(run_dir / "data_anomalies.json", anomalies)
    say(f"\n[matrix] done in {manifest['seconds']}s -> {run_dir}")
    log.close()
    return {"run_dir": str(run_dir), "verdicts": verdicts}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _same_ledger(a: dict, b: dict) -> dict:
    ta, tb = a["trades"], b["trades"]
    cols = ["signal_dt", "entry_dt", "exit_dt", "size", "entry", "exit", "net", "reason", "kind"]
    if len(ta) != len(tb):
        return {"trades": False, "daily": float("nan")}
    ok = all((ta[c].astype(str).reset_index(drop=True) == tb[c].astype(str).reset_index(drop=True)).all()
             for c in cols if c in ta.columns)
    daily = float((a["daily"].reindex(b["daily"].index) - b["daily"]).abs().max())
    return {"trades": bool(ok), "daily": daily}


def _stress_row(arm: str, scen: str, account: str, m: dict, base: dict, res: dict | None = None) -> dict:
    return {
        "arm": arm, "scenario": scen, "account": account,
        "cagr_pct": m["cagr_pct"], "max_dd_pct": m["max_dd_pct"], "sharpe": m["sharpe"],
        "ending_equity": m["ending_equity"], "leg_net": m.get("leg_net", 0.0),
        "leg_trades": m.get("leg_trades", 0),
        "risk_planned_over_pct": m.get("risk_planned_over_pct", 0),
        "risk_post_over_count": m.get("risk_post_over_count", 0),
        "risk_realized_over_count": m.get("risk_realized_over_count", 0),
        "risk_post_max_pct": m.get("risk_post_max_pct", float("nan")),
        "risk_realized_max_pct": m.get("risk_realized_max_pct", float("nan")),
        "risk_actual_over_pct": m.get("risk_actual_over_pct", 0),
        "rejected_orders": sum(1 for e in (res["errors"] if res else []) if e.get("status") in ("Margin", "Rejected")),
        "margin_peak": m.get("margin_peak", 0.0),
        "cagr_delta_vs_base_b0_pp": m["cagr_pct"] - base["cagr_pct"],
        "sharpe_delta_vs_base_b0": m["sharpe"] - base["sharpe"],
    }


def _summary_row(arm: str, account: str, m: dict, b0: dict) -> dict:
    row = {"arm": arm, "account": account}
    row.update(m)
    row["cagr_delta_vs_b0_pp"] = m["cagr_pct"] - b0["cagr_pct"]
    row["sharpe_delta_vs_b0"] = m["sharpe"] - b0["sharpe"]
    row["dd_delta_abs_vs_b0_pp"] = abs(m["max_dd_pct"]) - abs(b0["max_dd_pct"])
    return row


def _tag_trades(res: dict, case: str) -> pd.DataFrame:
    t = res["trades"]
    if t is None or len(t) == 0:
        return pd.DataFrame(columns=["case"])
    t = t.copy(); t["case"] = case
    return t


def _append_orders_signals(order_frames: list, signal_frames: list, res: dict, case: str) -> None:
    if len(res["orders"]):
        o = res["orders"].copy(); o["case"] = case; order_frames.append(o)
    if len(res["signals"]):
        sig = res["signals"].copy(); sig["case"] = case; signal_frames.append(sig)


def _tag_daily(res: dict, case: str) -> pd.DataFrame:
    return pd.DataFrame({"case": case, "dt": res["daily"].index, "equity": res["daily"].to_numpy()})


def _opportunity(arm: str, ctx: Ctx, assigned: dict, diag: dict | None, v: dict | None,
                 br: dict | None) -> pd.DataFrame:
    """Session-level opportunity table; runtime columns must come from THIS arm's
    leg module only (never from interleaved B0 signals)."""
    cfg = FROZEN["arms"][arm]
    if cfg["group"] == "C":
        sig = assigned["signals"]
        sig = sig[sig["arm"] == arm] if (len(sig) and "arm" in sig.columns) else sig
        rows = []
        if len(sig):
            for _, s in sig.iterrows():
                rows.append({"arm": arm, "instrument": cfg["instrument"], "session": s.get("session"),
                             "outcome": s.get("outcome"), "eligibility": s.get("eligibility"),
                             "signal_dt": s.get("signal_dt"), "price_orig": s.get("price_orig"),
                             "stop_orig": s.get("stop_orig"), "qty": s.get("qty"),
                             "planned_risk_pct": s.get("planned_risk_pct"),
                             "related_b0_ref": s.get("related_b0_ref")})
        return pd.DataFrame(rows)
    opp = ctx.opp[arm].copy()
    runtime = assigned["signals"]
    if len(runtime) and "arm" in runtime.columns:
        runtime = runtime[runtime["arm"] == arm]
    if len(runtime):
        want = ["session", "outcome", "eligibility", "signal_dt", "price_orig", "stop_orig",
                "qty", "planned_risk_pct"]
        rt = runtime[[c for c in want if c in runtime.columns]].copy()
        for c in want:
            if c not in rt.columns:
                rt[c] = np.nan
        rt = rt.rename(columns={"outcome": "runtime_outcome", "eligibility": "runtime_eligibility"})
        opp["session"] = opp["session"].astype(str)
        rt["session"] = rt["session"].astype(str)
        rt = rt.sort_values("signal_dt").drop_duplicates("session", keep="first")
        opp = opp.merge(rt, on="session", how="left")
    opp["arm"] = arm
    return opp


def _sha_of(p: Path) -> str:
    return common.sha256_file(p) if p.exists() else "MISSING"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run_id")
    ap.add_argument("--arms", default=",".join(ARM_ORDER))
    ap.add_argument("--no-stress", action="store_true")
    args = ap.parse_args()
    arms = [a for a in args.arms.split(",") if a]
    out = main(args.run_id, arms, do_stress=not args.no_stress)
    print(json.dumps(out["verdicts"], indent=2, ensure_ascii=False, default=str)[:5000])
