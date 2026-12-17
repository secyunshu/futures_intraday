"""Read-only R5 rework verification: native replay + independent ledger/state checks."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, mnq_baseline as B, r2_metrics, r5_states
from common import CACHE_ROOT

REQ = ["summary.json", "manifest.json", "checksums.sha256", "accounts_all.csv",
       "attribution.json", "state_stats.json", "control_stats.json", "bootstrap.json",
       "states.csv", "annual_returns.csv", "drawdowns.csv", "risk_records.csv",
       "module_stats.csv", "selected_diagnostic.csv", "analysis_extra.json"]
STRATS = {"B0", "ORB_C3", "V", "D", "VD", "I", "VD_ORB", "VD_B"}
SCENS = {"base", "double", "margin1p5", "seg2020_22", "seg2023_26"}


def _resolve(arg):
    p = Path(arg)
    return p if p.is_absolute() else CACHE_ROOT / arg


def verify(run="round1_20261214_r2"):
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
    a = pd.read_csv(d / "accounts_all.csv")
    c["accounts_40"] = len(a) == 40 and set(a.strategy) == STRATS and set(a.scenario) == SCENS
    c["r3"] = (s["r3_compare"]["base"]["n"] == [600, 600]
               and max(s["r3_compare"]["base"]["max_abs"].values()) <= 0.01
               and s["r3_compare"]["base"]["daily_max_abs"] <= 0.01
               and s["r3_compare"]["double"]["n"] == [600, 600]
               and max(s["r3_compare"]["double"]["max_abs"].values()) <= 0.01)
    # native replay B0 and VD
    reg = B.regime_series(); raw = B.raw_bars(); mnq = feeds.build_mnq_feed(reg, None, raw.close)
    sessions = pd.DatetimeIndex(common.xnys().sessions_in_range("2020-04-27", "2026-12-10")).normalize()
    st = r5_states.daily_states(raw, sessions)
    b0 = lab_engine.run_case(mnq, None, lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                                                         leg_exit_label="16:00", allow_b0=True), arm="B0", with_leg=False)
    saved = pd.read_csv(d / "B0__base_trades.csv")
    c["native_b0"] = bool(len(b0["trades"]) == 600 and abs(b0["daily"].iloc[-1] - 471099.42074419215) <= 0.01
                          and abs(float(b0["daily"].iloc[-1]) - float(pd.read_csv(d / "B0__base_daily.csv", index_col=0, parse_dates=True)["equity"].iloc[-1])) <= 0.01)
    vd_days = set(st.index[st["VD"]].date)
    vd = lab_engine.run_case(mnq, None, lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                                                          leg_exit_label="16:00", allow_b0=True, halve_days=frozenset(vd_days)),
                             arm="B0", with_leg=False)
    sv = pd.read_csv(d / "VD__base_trades.csv")
    c["native_vd"] = bool(len(vd["trades"]) == len(sv) and len(vd["daily"]) == 1667
                          and float(np.max(np.abs(vd["trades"]["net"].to_numpy() - sv["net"].to_numpy()))) <= 0.01
                          and abs(vd["daily"].iloc[-1] - float(pd.read_csv(d / "VD__base_daily.csv", index_col=0, parse_dates=True)["equity"].iloc[-1])) <= 0.01)
    # independent per-account ledger/state checks
    states = pd.read_csv(d / "states.csv", parse_dates=["day"]).set_index("day")
    b0tr = pd.read_csv(d / "B0__base_trades.csv"); b0tr["key"] = pd.to_datetime(b0tr["signal_dt"]).astype(str)
    bmap = b0tr.set_index("key")
    badnet = badtime = badstate = 0; checked = 0
    for r in a.itertuples():
        tr = pd.read_csv(d / f"{r.account}_trades.csv")
        daily = pd.read_csv(d / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        if tr["net"].isna().any() or not np.isfinite(tr["net"]).all(): badnet += 1
        rec = (tr["exit"] - tr["entry"]) * 2.0 * tr["size"] - tr["entry_fee"] - tr["exit_fee"]
        if len(tr) and float(np.max(np.abs(rec - tr["net"]))) > 0.01: badnet += 1
        if r.strategy not in ("B0", "ORB_C3") and len(tr):
            tr["key"] = pd.to_datetime(tr["signal_dt"]).astype(str)
            common_keys = set(tr["key"]) & set(bmap.index)
            if any(pd.Timestamp(tr.set_index("key").loc[k, "entry_dt"]) != pd.Timestamp(bmap.loc[k, "entry_dt"]) for k in list(common_keys)[:20]): badtime += 1
            for t in tr.itertuples():
                if r.strategy in ("V", "D", "VD", "VD_ORB", "VD_B"):
                    on = bool(states.loc[pd.Timestamp(t.signal_dt).normalize(), "VD" if r.strategy.startswith("VD") else r.strategy])
                    mods = ("ORB",) if r.strategy == "VD_ORB" else ("B",) if r.strategy == "VD_B" else ("B", "ORB")
                    on = on and t.sleeve in mods
                elif r.strategy == "I":
                    e = r5_states.path_efficiency(raw, pd.Timestamp(t.signal_dt))
                    on = bool(e is not None and e <= 1/3)
                else:
                    on = False
                exp = int(t.orig_qty // 2) if on else int(t.orig_qty)
                if int(t.size) != exp or bool(t.state_halved) != on: badstate += 1
                checked += 1
        m = r2_metrics.account_metrics(daily)
        if abs(float(m["cagr_pct"]) - float(r.cagr_pct)) > 1e-6 or abs(float(m["ending_equity"]) - float(r.ending)) > 0.01: badnet += 1
    c["ledger_net"] = badnet == 0
    c["times"] = badtime == 0
    c["state_trigger"] = badstate == 0 and checked > 0
    # attribution / analysis rows
    at = json.loads((d / "attribution.json").read_text())
    c["attribution"] = len(at) == 30 and all(abs(v["residual"]) <= 0.01 for v in at.values())
    ann = pd.read_csv(d / "annual_returns.csv"); dd = pd.read_csv(d / "drawdowns.csv")
    risk = pd.read_csv(d / "risk_records.csv"); mod = pd.read_csv(d / "module_stats.csv")
    sel = pd.read_csv(d / "selected_diagnostic.csv")
    c["analysis_rows"] = (len(ann) == 40 and len(dd) == 40 and len(risk) == 40 and len(mod) == 80 and len(sel) == 20)
    ae = json.loads((d / "analysis_extra.json").read_text())
    c["unaffected_time_fee"] = len(ae.get("unaffected_time_fee", [])) == 0
    c["control_not_halved"] = ("compressed" in json.loads((d / "control_stats.json").read_text())["ORB_C3"])
    boot = json.loads((d / "bootstrap.json").read_text())
    c["bootstrap"] = len(boot) == 24 and all(v["n_returns"] == 1666 and v["n_boot"] == 10000 and v["seed"] == 20261214 for v in boot.values())
    checks = {k: bool(v) for k, v in c.items()}; checks["all"] = all(checks.values())
    return {"ok": (not err) and checks["all"], "errors": err, "checks": checks}


def main(run="round1_20261214_r2"):
    d = _resolve(run); rep = verify(run); common.json_write(d / "verify.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)); sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214_r2")
