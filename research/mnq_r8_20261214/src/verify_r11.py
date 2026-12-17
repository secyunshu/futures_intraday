"""Independent R1.1 verification.

    python src/verify_r11.py <run_id>

Checks: frozen inputs -> run checksums -> P0 reproduction in a temp dir -> full-window
paired-B0 ledger hash -> primary-arm replay hash -> bridge residuals -> mount control ->
15:45 single-item control -> planned-risk budget -> data-block consistency.
Exit 0 only if everything passes.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

import common
import ledger
import matrix
import repro
from common import CACHE_ROOT, spec


CORE_FILES = ("trades.csv", "orders.csv", "daily.csv", "summary.csv",
              "verdicts.csv", "data_issues.csv")
_POINT_VALUE = {"MNQ": 2.0, "MGC": 10.0, "MCL": 100.0, "M6E": 12500.0, "MES": 5.0}


def check_gap_alignment(trades: pd.DataFrame, orders: pd.DataFrame,
                        adj_close: pd.Series | None = None,
                        raw_close: pd.Series | None = None) -> dict:
    """R1.1a-rework item 1: verify same-coordinate gap/slippage decomposition.

    - entry_gap_points == entry_bar_open - signal_price (both adjusted coordinates)
    - STOP exits: exit_gap_points == exit_trigger_price - stop and <= 0
    - scheduled exits: exit_gap_points == 0
    - order gap/fill/slippage align with the matching trade leg
    - for MNQ: signal_price == adjusted close, signal_price_raw == unadjusted close
    """
    errors: list[str] = []
    if len(trades) == 0:
        return {"ok": True, "errors": errors}
    filled = orders[orders["status"] == "FILLED"].set_index("ref", drop=False)
    by_ref = {int(r.ref): r for r in filled.itertuples()}
    work = trades[trades["case"].astype(str).str.contains("no1545") == False].copy()
    for t in work.itertuples():
        tag = f"{getattr(t, 'case', '')}/{getattr(t, 'kind', '')}@{getattr(t, 'entry_dt', '')}"
        try:
            entry_gap = float(t.entry_gap_points)
            if abs(entry_gap - (float(t.entry_bar_open) - float(t.signal_price))) > 1e-9:
                errors.append(f"{tag}: entry_gap != bar_open - signal_price")
            e = by_ref.get(int(t.entry_ref)) if pd.notna(getattr(t, "entry_ref", np.nan)) else None
            if e is not None:
                if abs(float(e.gap_points) - entry_gap) > 1e-9:
                    errors.append(f"{tag}: order entry gap != trade entry_gap")
                if abs(float(e.fill_price) - float(t.entry)) > 1e-9:
                    errors.append(f"{tag}: order entry fill != trade entry")
                if abs(float(e.slippage_points) - float(t.entry_slip_points)) > 1e-9:
                    errors.append(f"{tag}: order entry slippage != trade")
            reason = str(t.reason)
            if reason == "STOP":
                expected = float(t.exit_trigger_price) - float(t.stop)
                if abs(float(t.exit_gap_points) - expected) > 1e-9:
                    errors.append(f"{tag}: STOP exit_gap != trigger - stop")
                if float(t.exit_gap_points) > 1e-9:
                    errors.append(f"{tag}: STOP exit_gap positive")
                po = by_ref.get(int(t.protect_ref)) if pd.notna(getattr(t, "protect_ref", np.nan)) else None
                if po is None:
                    errors.append(f"{tag}: missing filled protect order")
                else:
                    if abs(float(po.gap_points) - float(t.exit_gap_points)) > 1e-9:
                        errors.append(f"{tag}: protect order gap != trade exit_gap")
                    if abs(float(po.fill_price) - float(t.exit)) > 1e-9:
                        errors.append(f"{tag}: protect fill != trade exit")
                    if abs(float(po.slippage_points) - float(t.exit_slip_points)) > 1e-9:
                        errors.append(f"{tag}: protect slippage != trade")
            else:
                if abs(float(t.exit_gap_points)) > 1e-9:
                    errors.append(f"{tag}: scheduled exit_gap != 0")
                xo = by_ref.get(int(t.exit_ref)) if pd.notna(getattr(t, "exit_ref", np.nan)) else None
                if xo is not None:
                    if abs(float(xo.gap_points)) > 1e-9:
                        errors.append(f"{tag}: scheduled exit order gap != 0")
                    if abs(float(xo.fill_price) - float(t.exit)) > 1e-9:
                        errors.append(f"{tag}: scheduled exit fill != trade exit")
                    if abs(float(xo.slippage_points) - float(t.exit_slip_points)) > 1e-9:
                        errors.append(f"{tag}: scheduled exit slippage != trade")
            if adj_close is not None and raw_close is not None and str(t.instrument) == "MNQ":
                sig = pd.Timestamp(t.signal_dt)
                if sig in adj_close.index and abs(float(t.signal_price) - float(adj_close.loc[sig])) > 1e-6:
                    errors.append(f"{tag}: MNQ signal_price != adjusted close")
                if sig in raw_close.index and abs(float(t.signal_price_raw) - float(raw_close.loc[sig])) > 1e-6:
                    errors.append(f"{tag}: MNQ signal_price_raw != raw close")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{tag}: gap alignment error {exc}")
    return {"ok": not errors, "errors": errors}


def check_data_consistency(run_dir: Path, require_risk_files: bool = False,
                           adj_close: pd.Series | None = None,
                           raw_close: pd.Series | None = None) -> dict:
    """R1.1a item 4: actually validate data-block/order/position consistency.

    Fails (ok=False) on: missing core files, empty data_issues.csv masking blocked
    trades, arm/verdict state conflicts, stale `data_issues` counts in summary,
    open new-leg positions without a terminal issue, order/trade price/qty/fee/net
    mismatches, and any ex-ante planned risk > 0.5%.

    The deliberate `*_no1545` bar-deletion ablation is excluded from the normal
    consistency rules (it is expected to look data-blocked by construction).
    """
    d = Path(run_dir)
    errors: list[str] = []
    details: dict = {}
    missing = [f for f in CORE_FILES if not (d / f).exists()]
    if missing:
        return {"ok": False, "errors": [f"missing core file(s): {missing}"], "details": {}}
    if require_risk_files:
        vv = pd.read_csv(d / "verdicts.csv")
        need = [f"risk_15m_{a}.csv" for a in vv["arm"].astype(str)] + ["open_positions.csv"]
        miss2 = [f for f in need if not (d / f).exists()]
        if miss2:
            return {"ok": False, "errors": [f"missing risk/position file(s): {miss2}"], "details": {}}
    trades = pd.read_csv(d / "trades.csv")
    orders = pd.read_csv(d / "orders.csv")
    summary = pd.read_csv(d / "summary.csv")
    verdicts = pd.read_csv(d / "verdicts.csv")
    try:
        issues = pd.read_csv(d / "data_issues.csv")
    except pd.errors.EmptyDataError:
        issues = pd.DataFrame(columns=["case", "arm", "day", "reason", "kind", "blocked"])
    for col in ("case",):
        if col not in issues.columns:
            issues[col] = ""
    issues["case"] = issues["case"].fillna("").astype(str)
    trades["case"] = trades["case"].astype(str)
    ablation = trades["case"].str.contains("no1545")
    normal = trades[~ablation].copy()
    issue_cases = issues[issues["case"].str.len() > 0]
    blocked_mask = (normal.get("blocked", False).astype(bool)
                    | normal.get("data_incomplete", False).astype(bool))
    blocked = normal[blocked_mask]
    details["normal_trades"] = int(len(normal))
    details["blocked_trades"] = int(len(blocked))
    details["issue_rows"] = int(len(issue_cases))
    # (1) blocked trade without an issue
    for case, g in blocked.groupby("case"):
        if case not in set(issue_cases["case"]):
            errors.append(f"blocked trade(s) in {case} without a data_issues row")
    # (2) summary data_issues must equal the per-case issue count for base accounts
    if "data_issues" in summary.columns and "account" in summary.columns:
        for row in summary.itertuples():
            if row.account not in ("shared", "diag_leg"):
                continue
            case = f"{row.arm}_{'shared_base' if row.account == 'shared' else 'diag_leg_base'}"
            want = int((issue_cases["case"] == case).sum())
            if int(getattr(row, "data_issues", 0)) != want:
                errors.append(f"{case}: summary data_issues={getattr(row, 'data_issues', 0)} != {want}")
    # (3) verdict state conflicts
    if "exec_status" in verdicts.columns:
        for row in verdicts.itertuples():
            case = f"{row.arm}_shared_base"
            n = int((issue_cases["case"] == case).sum())
            blocked_status = set(getattr(row, "exec_status", "").split("|"))
            if n > 0 and not (blocked_status & {"DATA_BLOCKED", "RECON_FAILED", "ENGINE_BLOCKED"}):
                errors.append(f"{case}: {n} data issue(s) but exec_status={row.exec_status}")
            if "DATA_BLOCKED" in blocked_status and n == 0:
                errors.append(f"{case}: exec_status DATA_BLOCKED but no data issue")
    # (4) open new-leg positions need a terminal issue
    op = d / "open_positions.csv"
    if op.exists():
        opens = pd.read_csv(op)
        for row in opens.itertuples():
            if str(getattr(row, "kind", "")) != "LEG":
                continue
            case = str(getattr(row, "case", ""))
            if case in set(issue_cases["case"]) or "no1545" in case:
                continue
            errors.append(f"{case}: open new-leg position without a terminal data issue")
    else:
        errors.append("missing open_positions.csv")
    # (5) orders <-> trades reconciliation
    filled = orders[orders["status"] == "FILLED"].set_index("ref", drop=False)
    by_ref = {int(r.ref): r for r in filled.itertuples()}
    all_orders = {int(r.ref): r for r in orders.drop_duplicates("ref").itertuples()}
    for t in normal.itertuples():
        for ref_col in ("entry_ref", "exit_ref"):
            ref = getattr(t, ref_col, np.nan)
            if pd.isna(ref):
                errors.append(f"{t.case}: trade missing {ref_col}")
                continue
            if int(ref) not in by_ref:
                errors.append(f"{t.case}: {ref_col}={int(ref)} not a FILLED order")
        pref = getattr(t, "protect_ref", np.nan)
        if pd.isna(pref):
            errors.append(f"{t.case}: trade missing protect_ref")
        elif int(pref) not in all_orders:
            errors.append(f"{t.case}: protect_ref={int(pref)} not in orders")
        else:
            po = all_orders[int(pref)]
            if not pd.isna(getattr(po, "parent_ref", np.nan)) and int(po.parent_ref) != int(getattr(t, "entry_ref", -1)):
                errors.append(f"{t.case}: protect order parent_ref != entry_ref")
        if pd.isna(getattr(t, "entry_ref", np.nan)) or pd.isna(getattr(t, "exit_ref", np.nan)):
            continue
        e = by_ref.get(int(t.entry_ref)); x = by_ref.get(int(t.exit_ref))
        if e is None or x is None:
            continue
        try:
            if abs(float(e.fill_price) - float(t.entry)) > 1e-9:
                errors.append(f"{t.case}: entry order fill != trade entry")
            if abs(float(x.fill_price) - float(t.exit)) > 1e-9:
                errors.append(f"{t.case}: exit order fill != trade exit")
            if int(x.qty) != int(float(getattr(t, "exit_qty", x.qty))):
                errors.append(f"{t.case}: exit order qty != trade exit_qty")
            if int(e.qty) != int(float(getattr(t, "entry_qty", e.qty))):
                errors.append(f"{t.case}: entry order qty != trade entry_qty")
            if abs(float(e.commission) - float(t.entry_fee)) > 1e-9:
                errors.append(f"{t.case}: entry commission mismatch")
            if abs(float(x.commission) - float(t.exit_fee)) > 1e-9:
                errors.append(f"{t.case}: exit commission mismatch")
            pv = _POINT_VALUE.get(str(t.instrument), np.nan)
            if np.isfinite(pv):
                recalc = (float(t.exit) - float(t.entry)) * pv * int(float(t.size))                     - float(t.entry_fee) - float(t.exit_fee)
                if abs(recalc - float(t.net)) > 1e-6:
                    errors.append(f"{t.case}: trade net != order-based recomputation")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{t.case}: order reconciliation error {exc}")
    # (6) ex-ante planned risk must be zero over budget (base + stress tables)
    if "risk_planned_over_pct" in summary.columns:
        bad = summary[summary["risk_planned_over_pct"] > 0]
        if len(bad):
            errors.append(f"planned risk > 0.5% in {len(bad)} base account(s)")
    st = d / "stress.csv"
    if st.exists():
        stress = pd.read_csv(st)
        if "risk_planned_over_pct" in stress.columns:
            bad = stress[stress["risk_planned_over_pct"] > 0]
            if len(bad):
                errors.append(f"planned risk > 0.5% in {len(bad)} stress row(s)")
    ga = check_gap_alignment(normal, orders, adj_close=adj_close, raw_close=raw_close)
    errors.extend(ga["errors"])
    details["gap_alignment_errors"] = ga["errors"]
    details["errors"] = errors
    return {"ok": not errors, "errors": errors, "details": details}


def main(run_id: str) -> dict:
    d = CACHE_ROOT / run_id
    rep: dict = {"run_id": run_id, "checks": {}, "errors": []}

    def err(msg: str) -> None:
        rep["errors"].append(msg)

    try:
        common.verify_input_hashes(); rep["checks"]["input_hashes"] = "PASS"
    except Exception as exc:  # noqa: BLE001
        rep["checks"]["input_hashes"] = "FAIL"; err(str(exc))

    sums = {}
    for line in (d / "checksums.sha256").read_text().splitlines():
        h, name = line.split("  ", 1); sums[name] = h
    bad = [n for n, h in sums.items() if not (d / n).exists() or common.sha256_file(d / n) != h]
    rep["checks"]["checksums"] = "PASS" if not bad else f"FAIL {bad[:5]}"
    if bad:
        err(f"checksum mismatch {bad[:5]}")

    saved = ledger.all_case_hashes(d / "trades.csv")
    with tempfile.TemporaryDirectory() as tmp:
        t0 = time.time()
        p0 = repro.run(Path(tmp))
        rep["p0_ok"] = p0["ok"]; rep["p0_seconds"] = round(time.time() - t0, 1)
        if not p0["ok"]:
            err(f"P0 failed: {p0['errors']}")
        eng = pd.read_csv(Path(tmp) / "engine_b0_trades.csv"); eng["case"] = "C1_paired_b0"
        h = ledger.ledger_hash(eng, "C1_paired_b0")
    rep["checks"]["b0_full_ledger_hash"] = "PASS" if h == saved.get("C1_paired_b0") else "FAIL"
    if h != saved.get("C1_paired_b0"):
        err("B0 full ledger hash mismatch")

    verdicts = pd.read_csv(d / "verdicts.csv")
    # NEXT R1.1 asks to re-run A1, A4 and the A3 counterexample and compare hashes.
    arms = ["A1", "A4", "A3"]
    ctx = matrix.Ctx(Path(tempfile.mkdtemp()))
    t0 = time.time()
    replays = {}
    for arm in arms:
        res = matrix.execute(ctx, arm, "shared", tag=f"{arm}_shared_base")
        replays[arm] = res
        h_arm = ledger.ledger_hash(res["trades"], f"{arm}_shared_base")
        rep["checks"][f"{arm}_shared_ledger_hash"] = "PASS" if h_arm == saved.get(f"{arm}_shared_base") else "FAIL"
        if h_arm != saved.get(f"{arm}_shared_base"):
            err(f"{arm} ledger hash mismatch")
    rep["arm_replay_seconds"] = round(time.time() - t0, 1)
    rep["replayed_arms"] = arms
    # A3 counterexample: 2022-07-18 11 lots STOP on the 15:45 label, net -715
    a3 = replays["A3"]["trades"]
    row = a3[(a3["kind"] == "LEG")
             & (pd.to_datetime(a3["entry_dt"]).dt.strftime("%Y-%m-%d") == "2022-07-18")]
    a3_ok = (len(row) == 1 and row.iloc[0]["reason"] == "STOP"
             and row.iloc[0]["exit_label"] == "15:45"
             and abs(float(row.iloc[0]["net"]) + 715.0) < 0.01)
    rep["checks"]["A3_20220718_counterexample"] = "PASS" if a3_ok else "FAIL"
    if not a3_ok:
        err(f"A3 2022-07-18 counterexample mismatch: {row.to_dict('records')[:1]}")

    recon = json.loads((d / "reconciliation.json").read_text())
    bad_bridge = {a: r for a, r in recon.items()
                  if abs(r.get("residual", 1)) > 0.01 or abs(r.get("shared_recon_error", 1)) > 0.01
                  or abs(r.get("b0_recon_error", 1)) > 0.01}
    rep["checks"]["bridge_residuals"] = "PASS" if not bad_bridge else f"FAIL {list(bad_bridge)}"
    if bad_bridge:
        err(f"bridge residuals {list(bad_bridge)}")

    mount = pd.read_csv(d / "mount_control.csv")
    mount_ok = bool(mount["trades_match"].all() and (mount["daily_max_diff"] < 1e-7).all())
    rep["checks"]["mount_control"] = "PASS" if mount_ok else "FAIL"
    if not mount_ok:
        err("mount control != single stream B0")

    ctrl = pd.read_csv(d / "control_1545.csv")
    ctrl_ok = bool(ctrl["passed"].all())
    rep["checks"]["control_1545"] = "PASS" if ctrl_ok else "FAIL"
    if not ctrl_ok:
        err("15:45 single-item control daily diff >= 0.01")

    rm = json.loads((d / "report_metrics.json").read_text())
    over = {a: v.get("risk_planned_over_pct", 0) for a, v in rm["arms"].items()
            if v.get("risk_planned_over_pct", 0) > 0}
    rep["checks"]["planned_risk_budget"] = "PASS" if not over else f"FAIL {over}"
    if over:
        err(f"planned risk > 0.5%: {over}")

    blocked = {a: v.get("exec_status") for a, v in rm["arms"].items() if v.get("exec_status") == "DATA_BLOCKED"}
    rep["data_blocked_arms"] = blocked
    _tick = spec("MNQ")["tick"]
    _adj = ctx.mnq_full["close"] * _tick
    _raw = ctx.mnq_full["rawclose"]
    dc = check_data_consistency(d, require_risk_files=True, adj_close=_adj, raw_close=_raw)
    rep["checks"]["data_block_consistency"] = "PASS" if dc["ok"] else "FAIL"
    rep["data_consistency_details"] = dc["details"]
    if not dc["ok"]:
        err("data consistency: " + "; ".join(dc["errors"][:8]))

    rep["ok"] = not rep["errors"]
    (d / "verify.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False, default=str) + "\n")
    return rep


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "round1_r11"
    r = main(rid)
    print(json.dumps(r, indent=2, ensure_ascii=False, default=str))
    sys.exit(0 if r["ok"] else 1)
