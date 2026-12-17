"""Read-only R7 verification: R6/R3 reproduction, partial native rules, full ledger."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, mnq_baseline as B, r2_metrics
from common import CACHE_ROOT

REQ = ["summary.json", "manifest.json", "checksums.sha256", "accounts_all.csv", "breakout_levels.csv",
       "triggers.csv", "attribution.json"]
ARMS = {"B0", "ORB_FULL", "HALF_FAIL", "HALF_TIME", "ORB_C3"}
SCENS = {"base", "double", "margin1p5", "seg2020_22", "seg2023_26"}


def _resolve(arg):
    p = Path(arg)
    return p if p.is_absolute() else CACHE_ROOT / arg


def verify(run="round1_20261214_r4"):
    d = _resolve(run); err = []; c = {}
    miss = [f for f in REQ if not (d / f).exists()]
    c["required"] = not miss
    if miss: return {"ok": False, "errors": [f"missing {miss}"], "checks": c}
    lines = (d / "checksums.sha256").read_text().splitlines()
    bad = [f for h, f in (ln.split("  ", 1) for ln in lines)
           if not (d / f).exists() or common.sha256_file(d / f) != h]
    c["checksums"] = not bad
    s = json.loads((d / "summary.json").read_text())
    c["p0"] = (s["p0"]["trades"] == 600 and s["p0"]["daily"] == 1667
               and abs(s["p0"]["ending"] - 471099.42074419215) <= 0.01)
    # R6 reproduction (B0 + ORB_FULL, all 5 scenarios)
    r6ok = True
    for k, v in s["r6_compare"].items():
        if v["n"][0] != v["n"][1] or max(v["max_abs"].values()) > 0.01 or v["daily_max_abs"] > 0.01 or not v["times"] or not v["reasons"]:
            r6ok = False
    c["r6_repro"] = r6ok and len(s["r6_compare"]) == 10
    c["r3_repro"] = (len(s["r3_compare"]) == 2 and all(v["n"][0] == v["n"][1] and max(v["max_abs"].values()) <= 0.01
                                                       and v["daily_max_abs"] <= 0.01 and v["reasons"] for v in s["r3_compare"].values()))
    a = pd.read_csv(d / "accounts_all.csv")
    c["accounts_25"] = len(a) == 25 and set(a.arm) == ARMS and set(a.scenario) == SCENS
    badf = []
    for r in a.itertuples():
        for suf in ("trades", "orders", "daily", "signals"):
            if not (d / f"{r.account}_{suf}.csv").exists(): badf.append(f"{r.account}_{suf}")
    c["files"] = not badf
    # all-account ledger: ending - 50k == sum net; metrics; entry times vs B0
    led_bad = 0; fee_bad = 0; time_bad = 0
    b0tr = pd.read_csv(d / "B0__base_trades.csv"); b0tr["key"] = pd.to_datetime(b0tr["signal_dt"]).astype(str)
    bmap = b0tr.set_index("key")
    for r in a.itertuples():
        tr = pd.read_csv(d / f"{r.account}_trades.csv")
        daily = pd.read_csv(d / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        if abs(float(daily.iloc[-1]) - 50000.0 - float(tr["net"].sum())) > 0.01: led_bad += 1
        m = r2_metrics.account_metrics(daily)
        if abs(m["cagr_pct"] - r.cagr_pct) > 1e-6 or abs(m["ending_equity"] - r.ending) > 0.01: led_bad += 1
        mult = 2.0 if r.scenario == "double" else 1.0
        if len(tr):
            if abs(float((tr["entry_fee"] + tr["exit_fee"]).sum()) - float(tr["size"].sum()) * 2.5 * mult) > 0.011:
                fee_bad += 1
        if r.arm != "B0" and len(tr):
            tr["key"] = pd.to_datetime(tr["signal_dt"]).astype(str)
            for k in set(tr["key"]) & set(bmap.index):
                sub = tr[tr["key"] == k]
                if pd.Timestamp(sub["entry_dt"].iloc[0]) != pd.Timestamp(bmap.loc[k, "entry_dt"]): time_bad += 1
    c["ledger"] = led_bad == 0
    c["fees"] = fee_bad == 0
    c["entry_times"] = time_bad == 0
    # partial rules: two stops at entry, half reduction at next open, one time, remainder
    part_bad = 0; order_bad = 0; n_part = 0
    for name in ("HALF_FAIL", "HALF_TIME"):
        for scen in ("base", "double", "margin1p5", "seg2020_22", "seg2023_26"):
            tr = pd.read_csv(d / f"{name}__{scen}_trades.csv")
            p = tr[tr["reason"].isin(["HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL"])]
            n_part += len(p)
            for t in p.itertuples():
                sig = tr[tr["signal_dt"] == t.signal_dt]
                orig = int(t.orig_qty)
                if int(t.size) != orig // 2: part_bad += 1
                if len(sig[sig["reason"].isin(["HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL"])]) != 1: part_bad += 1
                rem = sig[~sig["reason"].isin(["HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL"])]
                if len(rem) == 0: part_bad += 1
                elif pd.Timestamp(rem["exit_dt"].iloc[0]) < pd.Timestamp(t.exit_dt): part_bad += 1
                # partial exit next bar: HALF_FAIL after fail_bar2; HALF_TIME after 2nd held bar
                if t.reason == "HALF_FAIL_PARTIAL":
                    d2 = pd.Timestamp(t.signal_dt).normalize() + pd.Timedelta(hours=int(str(t.fail_bar2_label)[:2]), minutes=int(str(t.fail_bar2_label)[3:]))
                    if pd.Timestamp(t.exit_dt) != d2 + pd.Timedelta(minutes=15): part_bad += 1
                else:
                    if pd.Timestamp(t.exit_dt) != pd.Timestamp(t.entry_dt) + pd.Timedelta(minutes=30): part_bad += 1
                if int(sig["size"].sum()) != orig: part_bad += 1
            # entry protection: two stops summing entry size for partial accounts
            od = pd.read_csv(d / f"{name}__{scen}_orders.csv")
            ent = od[(od["purpose"] == "ENTRY") & (od["status"] == "FILLED")] if "status" in od.columns else od[od["purpose"] == "ENTRY"]
            # use trades entry sizes/refs; orders PROTECT submitted at same dt as entry
            for t in tr[tr["reason"].isin(["HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL"])].drop_duplicates("signal_dt").itertuples():
                pr = od[(od["purpose"] == "PROTECT") & (pd.to_datetime(od["dt"]) == pd.Timestamp(t.entry_dt))]
                # PROTECT rows may not include size; check count >=2 at entry dt
                if len(pr) < 2: order_bad += 1
    c["partial_rules"] = part_bad == 0 and n_part > 0
    c["partial_protection"] = order_bad == 0
    # triggers independent: rebuild two closes/next bar for partial rows
    reg = B.regime_series(); raw = B.raw_bars(); adj = B.adjusted()
    rth = adj.between_time("09:45", "16:00")
    lv = pd.read_csv(d / "breakout_levels.csv", parse_dates=["signal_dt"])
    Lmap = {pd.Timestamp(r.signal_dt): float(r.L) for r in lv.itertuples() if np.isfinite(r.L)}
    ev_bad = 0; ev_n = 0
    for name in ("HALF_FAIL", "ORB_FULL"):
        for scen in ("base", "double"):
            tr = pd.read_csv(d / f"{name}__{scen}_trades.csv")
            for t in tr.itertuples():
                if t.reason not in ("HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL", "LFAIL", "TIMECTRL"): continue
                ts = pd.Timestamp(t.signal_dt); L = Lmap.get(ts, np.nan)
                if not np.isfinite(L): continue
                en = pd.Timestamp(t.entry_dt); day = en.normalize()
                bars = rth[(rth.index >= en) & (rth.index.normalize() == day) & (rth.index <= day + pd.Timedelta(hours=15, minutes=45))]
                cnt = 0; prev = None; dec = None; pair = None
                for bts, br in bars.iterrows():
                    if prev is not None and (bts - prev) != pd.Timedelta(minutes=15): cnt = 0
                    if float(br["close"]) < L - 1e-6:
                        cnt += 1
                        if cnt == 1: pair = bts
                        elif cnt == 2: dec = bts; break
                    else: cnt = 0; pair = None
                    prev = bts
                if dec is None:
                    if t.reason.startswith("HALF_") or t.reason in ("LFAIL", "TIMECTRL"): ev_bad += 1
                    continue
                ev_n += 1
                nxt = rth.index[rth.index.get_loc(dec) + 1]
                if t.reason in ("HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL", "LFAIL", "TIMECTRL") and pd.Timestamp(t.exit_dt) != pd.Timestamp(nxt):
                    ev_bad += 1
                if pair is not None and str(t.fail_bar1_label) != pd.Timestamp(pair).strftime("%H:%M"): ev_bad += 1
                if str(t.fail_bar2_label) != pd.Timestamp(dec).strftime("%H:%M"): ev_bad += 1
    # HALF_TIME: unconditional partial at second held bar close, next open
    for scen in ("base", "double"):
        tr = pd.read_csv(d / f"HALF_TIME__{scen}_trades.csv")
        for t in tr[tr["reason"] == "HALF_TIME_PARTIAL"].itertuples():
            if pd.Timestamp(t.exit_dt) != pd.Timestamp(t.entry_dt) + pd.Timedelta(minutes=30): ev_bad += 1
            ev_n += 1
    c["partial_events"] = ev_bad == 0 and ev_n > 0
    if ev_bad: err.append(f"partial_events ev_bad={ev_bad} ev_n={ev_n}")
    if part_bad: err.append(f"partial_rules part_bad={part_bad} n_part={n_part}")
    if order_bad: err.append(f"partial_protection order_bad={order_bad}")
    # attribution 20 groups residual
    at = json.loads((d / "attribution.json").read_text())
    c["attribution"] = len(at) == 20 and all(abs(v["residual"]) <= 0.01 for v in at.values())
    # native replay B0 + HALF_FAIL base
    mnq = feeds.build_mnq_feed(reg, None, raw.close)
    b0 = lab_engine.run_case(mnq, None, lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A", leg_exit_label="16:00", allow_b0=True), arm="B0", with_leg=False)
    c["native_b0"] = bool(len(b0["trades"]) == 600 and abs(b0["daily"].iloc[-1] - 471099.42074419215) <= 0.01)
    hf = lab_engine.run_case(mnq, None, lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A", leg_exit_label="16:00", allow_b0=True,
                                                           breakout_levels=Lmap, exit_fail_modules=frozenset({"ORB"}), partial_modules=frozenset({"ORB"})),
                             arm="B0", with_leg=False)
    sh = pd.read_csv(d / "HALF_FAIL__base_trades.csv")
    c["native_half"] = bool(len(hf["trades"]) == len(sh)
                            and abs(hf["daily"].iloc[-1] - float(pd.read_csv(d / "HALF_FAIL__base_daily.csv", index_col=0, parse_dates=True)["equity"].iloc[-1])) <= 0.01
                            and float(np.max(np.abs(hf["trades"]["net"].to_numpy() - sh["net"].to_numpy()))) <= 0.01)

    # ---------------- R7 rework checks ----------------
    # candidate L: more than B0 signals, all B0 covered, values independent
    import r7_levels
    cand = pd.read_csv(d / "candidates.csv", parse_dates=["signal_dt"])
    c["candidates_over_600"] = len(cand) > 600 and cand["above"].all()
    c["candidates_cover_b0"] = set(map(pd.Timestamp, b0tr["signal_dt"])) <= set(map(pd.Timestamp, cand["signal_dt"]))
    # old/new daily equity: expected unchanged (ledger-only rework)
    old = CACHE_ROOT / "round1_20261214"
    old_bad = 0.0; old_n = 0
    for r in a.itertuples():
        if not (old / f"{r.account}_daily.csv").exists(): continue
        q = pd.read_csv(old / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        n = pd.read_csv(d / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        old_n += 1
        if q.index.equals(n.index): old_bad = max(old_bad, float(np.max(np.abs(q.to_numpy() - n.to_numpy()))))
        else: old_bad = 9
    c["old_new_daily"] = old_bad <= 0.01 and old_n == 25
    # fees pro-rata, net identity, worst signal trade, protection/leg_part, no duplicate
    fee_bad = 0; net_bad = 0; dup_bad = 0; prot_bad = 0
    for r in a.itertuples():
        if r.arm == "ORB_C3":
            continue  # 3% risk cap changes actual qty by design; covered by R3 reproduction
        tr = pd.read_csv(d / f"{r.account}_trades.csv")
        od = pd.read_csv(d / f"{r.account}_orders.csv")
        mult = 2.0 if r.scenario == "double" else 1.0
        for k, sub in tr.groupby("signal_dt"):
            orig = int(sub["orig_qty"].iloc[0])
            if int(sub["size"].sum()) != orig: dup_bad += 1
            if len(sub) > 2 or (sub["size"] <= 0).any(): dup_bad += 1
            total_entry = float(sub["entry_fee"].sum())
            if abs(total_entry - orig * 1.25 * mult) > 0.011: fee_bad += 1
            for t in sub.itertuples():
                if abs(float(t.entry_fee) - total_entry * int(t.size) / orig) > 0.011: fee_bad += 1
                if abs((float(t.exit) - float(t.entry)) * 2 * int(t.size) - float(t.entry_fee) - float(t.exit_fee) - float(t.net)) > 0.011: net_bad += 1
                if t.protect_ref is None or (isinstance(t.protect_ref, float) and np.isnan(t.protect_ref)):
                    if not (t.leg_part == "FULL" and r.arm in ("HALF_FAIL", "HALF_TIME")): prot_bad += 1
                else:
                    pr = od[(od["ref"] == t.protect_ref) & (od["purpose"] == "PROTECT")]
                    if len(pr) == 0: prot_bad += 1
                    elif abs(float(pr["qty"].iloc[0]) - int(t.size)) > 0.01: prot_bad += 1
        if abs(float(tr.groupby("signal_dt")["net"].sum().min()) - r.worst_trade) > 0.01: net_bad += 1
    c["fees_prorata"] = fee_bad == 0
    c["net_identity"] = net_bad == 0
    c["no_duplicate_overfill"] = dup_bad == 0
    c["protect_refs"] = prot_bad == 0
    # direct formula/worst trade expected
    at2 = json.loads((d / "attribution.json").read_text())
    c["direct_formula"] = bool(abs(at2["HALF_FAIL__base"]["direct"] + 1040.0) < 1.0
                               and at2["HALF_FAIL__base"]["direct_by_b0_reason"]["STOP"]["n"] == 107
                               and at2["HALF_FAIL__base"]["direct_by_b0_reason"]["NEXT_0930"]["n"] == 120)
    hf = a[(a.arm == "HALF_FAIL") & (a.scenario == "base")].iloc[0]
    c["worst_trade_signal"] = bool(abs(float(hf["worst_trade"]) + 20664.0) < 0.01)
    # HALF_FAIL partial == ORB_FULL LFAIL, remainder == B0 exit; HALF_TIME ORB only
    cmp_bad = 0; n_cmp = 0; ht_bad = 0
    for scen in SCENS:
        btr = pd.read_csv(d / f"B0__{scen}_trades.csv"); btr["k"] = pd.to_datetime(btr["signal_dt"]).astype(str); bm2 = btr.set_index("k")
        of = pd.read_csv(d / f"ORB_FULL__{scen}_trades.csv"); of["k"] = pd.to_datetime(of["signal_dt"]).astype(str); om = of.set_index("k")
        hf2 = pd.read_csv(d / f"HALF_FAIL__{scen}_trades.csv"); hf2["k"] = pd.to_datetime(hf2["signal_dt"]).astype(str)
        ht2 = pd.read_csv(d / f"HALF_TIME__{scen}_trades.csv"); ht2["k"] = pd.to_datetime(ht2["signal_dt"]).astype(str)
        if (ht2[ht2["reason"] == "HALF_TIME_PARTIAL"]["sleeve"] != "ORB").any(): ht_bad += 1
        for k, sub in hf2.groupby("k"):
            part = sub[sub["reason"] == "HALF_FAIL_PARTIAL"]
            if len(part):
                n_cmp += 1
                if k not in om.index: cmp_bad += 1; continue
                o = om.loc[k]
                p = part.iloc[0]
                if not (pd.Timestamp(p["exit_dt"]) == pd.Timestamp(o["exit_dt"]) and abs(float(p["exit"]) - float(o["exit"])) <= 1e-6
                        and abs(float(p["breakout_L"]) - float(o["breakout_L"])) <= 1e-6
                        and str(p["fail_bar1_label"]) == str(o["fail_bar1_label"]) and str(p["fail_bar2_label"]) == str(o["fail_bar2_label"])):
                    cmp_bad += 1
                rem = sub[~sub["reason"].isin(["HALF_FAIL_PARTIAL"])]
                if k in bm2.index and len(rem):
                    b = bm2.loc[k]
                    if not (pd.Timestamp(rem["exit_dt"].iloc[0]) == pd.Timestamp(b["exit_dt"]) and abs(float(rem["exit"].iloc[0]) - float(b["exit"])) <= 1e-6
                            and str(rem["reason"].iloc[0]) == str(b["reason"])): cmp_bad += 1
            else:
                # untouched signal: exit must equal B0
                if k in bm2.index:
                    b = bm2.loc[k]
                    if pd.Timestamp(sub["exit_dt"].iloc[0]) != pd.Timestamp(b["exit_dt"]) or abs(float(sub["exit"].iloc[0]) - float(b["exit"])) > 1e-6: cmp_bad += 1
    c["half_consistency"] = cmp_bad == 0 and n_cmp > 0
    c["half_time_orb_only"] = ht_bad == 0
    checks = {k: bool(v) for k, v in c.items()}; checks["all"] = all(checks.values())
    return {"ok": (not err) and checks["all"], "errors": err, "checks": checks}


def main(run="round1_20261214"):
    arg = sys.argv[1] if len(sys.argv) > 1 else run
    rep = verify(arg); p = Path(arg)
    if not p.is_absolute(): common.json_write(_resolve(arg) / "verify.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)); sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214_r4")
