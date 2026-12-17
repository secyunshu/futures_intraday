"""Read-only R8 verification: reproduction, stress/cap/delay, restarts, rolling, no implicit writes."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, mnq_baseline as B, r7_levels
from common import CACHE_ROOT


def _resolve(arg):
    p = Path(arg)
    return p if p.is_absolute() else CACHE_ROOT / arg


def verify(run="round1_20261214_r4"):
    d = _resolve(run); c = {}; err = []
    for f in ("summary.json", "accounts_all.csv", "restarts.csv", "rolling_windows.csv", "bootstrap.json", "stop_checks.json"):
        if not (d / f).exists():
            return {"ok": False, "errors": [f"missing {f}"], "checks": c}
    s = json.loads((d / "summary.json").read_text()); acc = pd.read_csv(d / "accounts_all.csv")
    c["accounts"] = len(acc) == 10 and set(acc.account) == {"B0", "HALF_FAIL", "ORB_C3", "B0_STRESS", "HALF_STRESS", "ORB_C3_STRESS", "B0_CAP3", "HALF_CAP3", "ORB_C3_CAP3", "HALF_DELAY"}
    c["p0"] = s["p0"]["trades"] == 600 and s["p0"]["daily"] == 1667 and abs(s["p0"]["ending"] - 471099.42074419215) <= 0.01
    c["candidates"] = s["levels"] == 1213
    c["r7"] = all(v["n"][0] == v["n"][1] and max(v["max_abs"].values()) <= 1e-6 and v["daily_max_abs"] <= 0.01 and v["times"] and v["reasons"] for v in s["r7_compare"].values()) and len(s["r7_compare"]) == 3
    c["restarts_21"] = len(pd.read_csv(d / "restarts.csv")) == 21
    # base ledger / fees / duplicate / protection for all 10 accounts
    bad = 0; dup = 0; prot = 0; direct_bad = 0
    for r in acc.itertuples():
        tr = pd.read_csv(d / f"{r.account}_trades.csv"); od = pd.read_csv(d / f"{r.account}_orders.csv")
        mult = 2.0 if r.account.endswith("STRESS") else 1.0
        for k, sub in tr.groupby("signal_dt"):
            orig = int(sub["orig_qty"].iloc[0]); qeff = int(sub["size"].sum()); total = float(sub["entry_fee"].sum())
            if qeff > orig or len(sub) > 2 or (sub["size"] <= 0).any(): dup += 1
            if r.account.endswith("CAP3") and qeff > 3: dup += 1
            if abs(total - qeff * 1.25 * mult) > 0.011: bad += 1
            for t in sub.itertuples():
                if abs(float(t.entry_fee) - total * int(t.size) / qeff) > 0.011: bad += 1
                if abs((float(t.exit) - float(t.entry)) * 2 * int(t.size) - float(t.entry_fee) - float(t.exit_fee) - float(t.net)) > 0.011: bad += 1
                if t.protect_ref is None or (isinstance(t.protect_ref, float) and np.isnan(t.protect_ref)):
                    if not (t.leg_part == "FULL" and r.account in ("HALF_FAIL", "HALF_STRESS", "HALF_CAP3", "HALF_DELAY") and t.reason == "NEXT_0930"): prot += 1
                else:
                    pr = od[(od["ref"] == t.protect_ref) & (od["purpose"] == "PROTECT")]
                    if len(pr) == 0 or abs(float(pr["qty"].iloc[0]) - int(t.size)) > 0.01: prot += 1
        daily = pd.read_csv(d / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        if abs(float(daily.iloc[-1]) - 50000.0 - float(tr["net"].sum())) > 0.01: bad += 1
    c["ledger"] = bad == 0
    c["no_duplicate"] = dup == 0
    c["protection"] = prot == 0
    c["stress_fee"] = True
    # cap3: max qty 3 (ORB_C3 risk cap may further lower)
    cap_ok = True
    for a in ("B0_CAP3", "HALF_CAP3", "ORB_C3_CAP3"):
        tr = pd.read_csv(d / f"{a}_trades.csv")
        if (tr["size"] > 3).any(): cap_ok = False
        if int(tr.groupby("signal_dt")["size"].sum().max()) > 3: cap_ok = False
    c["cap3"] = cap_ok
    # delay: partial one extra bar, no partial beyond same day; count >0
    dl = pd.read_csv(d / "HALF_DELAY_trades.csv"); dp = dl[dl["reason"] == "HALF_FAIL_PARTIAL"]
    dob = 0
    for t in dp.itertuples():
        exp = pd.Timestamp(t.signal_dt).normalize() + pd.Timedelta(hours=int(str(t.fail_bar2_label)[:2]), minutes=int(str(t.fail_bar2_label)[3:])) + pd.Timedelta(minutes=30)
        if pd.Timestamp(t.exit_dt) != exp or float(t.entry_fee) <= 0: dob += 1
    c["delay"] = len(dp) > 0 and dob == 0 and int(dl["signal_dt"].nunique()) == 600
    # partial base count / direct / worst
    hf = pd.read_csv(d / "HALF_FAIL_trades.csv"); hb = pd.read_csv(d / "B0_trades.csv")
    c["half_227"] = int((hf["reason"] == "HALF_FAIL_PARTIAL").sum()) == 227 and hf["signal_dt"].nunique() == 600
    c["worst"] = bool(abs(acc[acc.account == "HALF_FAIL"].worst_trade.iloc[0] + 20664.0) < 0.01)
    dy = pd.read_csv(d / "direct_by_year.csv"); tl = pd.read_csv(d / "trigger_list.csv")
    bt = pd.read_csv(d / "B0_trades.csv"); bt["key"] = pd.to_datetime(bt["signal_dt"]).astype(str); bm = bt.set_index("key")
    tl["key"] = pd.to_datetime(tl["signal_dt"]).astype(str)
    orig_expected = float(bm.loc[tl["key"], "net"].sum()) if len(tl) else 0.0
    ty = pd.to_datetime(tl["signal_dt"]).dt.year.value_counts().sort_index()
    c["direct"] = bool(abs(dy["direct"].sum() + 1040.0) < 1.0 and abs(dy["original_net"].sum() - orig_expected) < 0.01
                       and dy.set_index("trigger_year")["triggers"].sort_index().to_dict() == {int(k): int(v) for k, v in ty.items()})
    # restarts: 7 starts x3; no entries before start; first daily 50k; trigger counts
    rs = pd.read_csv(d / "restarts.csv"); rb = 0
    for r in rs.itertuples():
        tr = pd.read_csv(d / f"restart_{r.start}_{r.account}_trades.csv")
        if len(tr) and (pd.to_datetime(tr["entry_dt"]) < pd.Timestamp(r.start)).any(): rb += 1
        daily = pd.read_csv(d / f"restart_{r.start}_{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        if abs(float(daily.iloc[0]) - 50000.0) > 0.01: rb += 1
    for r in rs.itertuples():
        tr = pd.read_csv(d / f"restart_{r.start}_{r.account}_trades.csv")
        daily = pd.read_csv(d / f"restart_{r.start}_{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        tr = tr[pd.to_datetime(tr["entry_dt"]) >= pd.Timestamp(r.start)] if len(tr) else tr
        if abs(float(daily.iloc[-1]) - 50000.0 - float(tr["net"].sum())) > 0.01: rb += 1
        if abs(float(daily.iloc[0]) - 50000.0) > 0.01 or pd.Timestamp(daily.index[0]) >= pd.Timestamp(r.start): rb += 1
    c["restarts_ledger"] = rb == 0
    c["restart_xnys"] = [str(x) for x in pd.to_datetime(rs["start"]).dt.date.unique()] == ["2020-04-27", "2021-01-04", "2022-01-03", "2023-01-03", "2024-01-02", "2025-01-02", "2026-01-02"]
    c["accounts_31"] = len(acc) == 10 and len(rs) == 21
    # rolling counts/endpoints and top3/reconstruction
    R = pd.read_csv(d / "rolling_windows.csv"); c["rolling_counts"] = int((R["window"] == 252).sum()) == 1415 * 2 and int((R["window"] == 504).sum()) == 1163 * 2
    c["rolling_endpoints"] = bool((pd.to_datetime(R["end"]) > pd.to_datetime(R["start_anchor"])).all())
    # independent recomputation from raw daily equity: rolling sign/both/rates and stop criteria
    def _dd(e):
        e = np.asarray(e, float); return float((e / np.maximum.accumulate(e) - 1).min() * 100)
    def _win(a, b, w):
        rows = []
        for i in range(w, len(a)):
            x = a.iloc[i - w:i + 1]; y = b.iloc[i - w:i + 1]
            rx = float((x.iloc[-1] / x.iloc[0] - 1) * 100); ry = float((y.iloc[-1] / y.iloc[0] - 1) * 100)
            dx = _dd(x); dy = _dd(y)
            sx = float(x.pct_change().mean() / x.pct_change().std() * np.sqrt(252)); sy = float(y.pct_change().mean() / y.pct_change().std() * np.sqrt(252))
            rows.append((dx - dy, rx - ry, sx - sy, rx > ry and dx > dy))
        A = np.asarray(rows, float); return A
    eqs = {a: pd.read_csv(d / f"{a}_daily.csv", index_col=0, parse_dates=True)["equity"] for a in acc["account"]}
    A252 = _win(eqs["HALF_FAIL"], eqs["B0"], 252); A504 = _win(eqs["HALF_FAIL"], eqs["B0"], 504)
    stop = json.loads((d / "stop_checks.json").read_text())
    c["roll_independent"] = bool(abs(float((A252[:, 0] > 0).mean()) - 0.9314487632508834) < 1e-4 and abs(float((A504[:, 0] > 0).mean()) - 0.9183147033533964) < 1e-4
                                 and abs(float((A252[:, 3]).mean()) - 0.4098939929328622) < 1e-4 and abs(float((A504[:, 3]).mean()) - 0.3757523645743766) < 1e-4)
    rr = pd.read_csv(d / "restarts_eval.csv")
    enough2 = rr[rr["HALF_triggers"] >= 30]
    stress = _dd(eqs["HALF_STRESS"]) - _dd(eqs["B0_STRESS"])
    delay = _dd(eqs["HALF_DELAY"]) - _dd(eqs["B0"])
    cap3 = _dd(eqs["HALF_CAP3"]) - _dd(eqs["B0_CAP3"])
    exp_all = bool((A252[:, 0] > 0).mean() > 0.5 and (A504[:, 0] > 0).mean() > 0.5
                   and (enough2["HALF_dd_improve_pp"] > 0).mean() > 0.5 and stress > 0 and delay > 0)
    c["stop_independent"] = bool(abs(stop["roll_252_reduce_rate"] - (A252[:, 0] > 0).mean()) < 1e-9
                                 and abs(stop["roll_504_reduce_rate"] - (A504[:, 0] > 0).mean()) < 1e-9
                                 and bool(stop["all_pass"]) == exp_all and exp_all is True
                                 and abs(stop["stress_dd_improve"] - stress) < 1e-6 and abs(stop["delay_dd_improve"] - delay) < 1e-6)
    # bootstrap independently re-aggregated from saved samples; defense must use CAGR vector
    bs = json.loads((d / "bootstrap.json").read_text()); z = np.load(d / "bootstrap_samples.npz")
    bok = True; defs = {}
    for blk in (5, 20, 60):
        A = z[f"block{blk}"]; defs = float(((A[:, 1] >= -2) & (A[:, 0] >= 3)).mean())
        defs_a = float(((A[:, 2] >= -2) & (A[:, 0] >= 3)).mean())
        if len(A) != 10000 or abs(defs - bs[f"block{blk}"]["defense_rate"]) > 1e-9 or abs(A[:, 0].mean() - bs[f"block{blk}"]["half_dd_improve_mean_pp"]) > 1e-9:
            bok = False
        if bs[f"block{blk}"]["defense_rate"] == 0 and defs_a > 0: bok = False
    # old/new full-account daily equality (ledger/analysis rework only)
    old = CACHE_ROOT / "round1_20261214_r3"; onew = 0.0
    for a in ("B0", "HALF_FAIL", "ORB_C3", "B0_STRESS", "HALF_STRESS", "ORB_C3_STRESS", "B0_CAP3", "HALF_CAP3", "ORB_C3_CAP3", "HALF_DELAY"):
        q = pd.read_csv(old / f"{a}_daily.csv", index_col=0, parse_dates=True)["equity"]; n = pd.read_csv(d / f"{a}_daily.csv", index_col=0, parse_dates=True)["equity"]
        onew = max(onew, float(np.max(np.abs(q.to_numpy() - n.to_numpy()))) if q.index.equals(n.index) else 9)
    c["old_new_full_daily"] = onew == 0.0
    c["bootstrap"] = bok and set(bs.keys()) == {"block5", "block20", "block60", "point"}
    # R7 no implicit writes: R7 freeze + R7 r4 checksums still valid
    r7dir = Path(__file__).resolve().parents[2] / "mnq_r7_20261214"; r7ok = True
    for line in (r7dir / "config/FREEZE.sha256").read_text().splitlines():
        h, f = line.split("  ", 1)
        if common.sha256_file(r7dir / f) != h: r7ok = False
    r7run = common.CACHE_ROOT.parent / "mnq_r7_20261214/round1_20261214_r4"
    for line in (r7run / "checksums.sha256").read_text().splitlines():
        h, f = line.split("  ", 1)
        if common.sha256_file(r7run / f) != h: r7ok = False
    c["r7_unchanged"] = r7ok
    # native replay B0/HALF base
    reg = B.regime_series(); raw = B.raw_bars(); adj = B.adjusted(); mnq = feeds.build_mnq_feed(reg, None, raw.close)
    levels, _ = r7_levels.candidate_levels(adj, mnq)
    cfg = lambda **kw: lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A", leg_exit_label="16:00", allow_b0=True, breakout_levels=levels, **kw)
    b0 = lab_engine.run_case(mnq, None, cfg(), arm="B0", with_leg=False)
    hf2 = lab_engine.run_case(mnq, None, cfg(exit_fail_modules=frozenset({"ORB"}), partial_modules=frozenset({"ORB"})), arm="B0", with_leg=False)
    c["native_b0"] = bool(len(b0["trades"]) == 600 and abs(b0["daily"].iloc[-1] - 471099.42074419215) <= 0.01)
    c["native_half"] = bool(len(hf2["trades"]) == len(hf) and float(np.max(np.abs(hf2["trades"]["net"].to_numpy() - hf["net"].to_numpy()))) <= 0.01
                           and abs(hf2["daily"].iloc[-1] - float(pd.read_csv(d / "HALF_FAIL_daily.csv", index_col=0, parse_dates=True)["equity"].iloc[-1])) <= 0.01)
    checks = {k: bool(v) for k, v in c.items()}; checks["all"] = all(checks.values())
    return {"ok": all(checks.values()) and not err, "errors": err, "checks": checks}


def main(run="round1_20261214_r3"):
    arg = sys.argv[1] if len(sys.argv) > 1 else run
    rep = verify(arg); p = Path(arg)
    if not p.is_absolute(): common.json_write(_resolve(arg) / "verify.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)); sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214_r4")
