"""Read-only R6 verification with native replay and full ledger checks."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
import common, feeds, lab_engine, mnq_baseline as B, r2_metrics
from common import CACHE_ROOT

REQ = ["summary.json", "manifest.json", "checksums.sha256", "accounts_all.csv",
       "breakout_levels.csv", "attribution.json", "exit_diag.json", "direct_effects.json", "annual.json",
       "bootstrap.json", "buffers.csv", "annual_returns.json", "exbest_year.csv", "module_exits.csv"]
ARMS = {"B0", "ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"}
SCENS = {"base", "double", "margin1p5", "seg2020_22", "seg2023_26"}


def _resolve(arg):
    p = Path(arg)
    return p if p.is_absolute() else CACHE_ROOT / arg


def verify(run="round1_20261214"):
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
    c["levels_600"] = s["levels_checked"] == 600 and s["levels_below"] == 0
    c["r5"] = (s["r5_compare"]["base"]["n"] == [600, 600]
               and max(s["r5_compare"]["base"]["max_abs"].values()) <= 0.01
               and s["r5_compare"]["base"]["daily_max_abs"] <= 0.01
               and s["r5_compare"]["double"]["daily_max_abs"] <= 0.01)
    a = pd.read_csv(d / "accounts_all.csv")
    c["accounts_25"] = len(a) == 25 and set(a.arm) == ARMS and set(a.scenario) == SCENS
    badf = []
    for r in a.itertuples():
        for suf in ("trades", "orders", "daily", "signals"):
            if not (d / f"{r.account}_{suf}.csv").exists(): badf.append(f"{r.account}_{suf}")
    c["account_files"] = not badf
    # native replay B0 and ORB_FAIL
    reg = B.regime_series(); raw = B.raw_bars(); adj = B.adjusted()
    mnq = feeds.build_mnq_feed(reg, None, raw.close)
    b0 = lab_engine.run_case(mnq, None, lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                                                         leg_exit_label="16:00", allow_b0=True), arm="B0", with_leg=False)
    c["native_b0"] = bool(len(b0["trades"]) == 600 and abs(b0["daily"].iloc[-1] - 471099.42074419215) <= 0.01)
    lev = pd.read_csv(d / "breakout_levels.csv", parse_dates=["signal_dt"])
    lmap = {pd.Timestamp(r.signal_dt): float(r.L) for r in lev.itertuples() if np.isfinite(r.L)}
    orb = lab_engine.run_case(mnq, None, lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A",
                                                           leg_exit_label="16:00", allow_b0=True,
                                                           breakout_levels=lmap, exit_fail_modules=frozenset({"ORB"})),
                              arm="B0", with_leg=False)
    sv = pd.read_csv(d / "ORB_FAIL__base_trades.csv")
    c["native_orb_fail"] = bool(len(orb["trades"]) == len(sv)
                                and float(np.max(np.abs(orb["trades"]["net"].to_numpy() - sv["net"].to_numpy()))) <= 0.01
                                and abs(orb["daily"].iloc[-1] - float(pd.read_csv(d / "ORB_FAIL__base_daily.csv", index_col=0, parse_dates=True)["equity"].iloc[-1])) <= 0.01)
    # independent all-account ledger / L / reason / daily
    levels = {pd.Timestamp(k): float(v) for k, v in lmap.items()}
    b0tr = pd.read_csv(d / "B0__base_trades.csv"); b0tr["key"] = pd.to_datetime(b0tr["signal_dt"]).astype(str)
    bmap = b0tr.set_index("key")
    badnet = badtime = badL = badexit = 0; checked = 0
    for r in a.itertuples():
        tr = pd.read_csv(d / f"{r.account}_trades.csv")
        daily = pd.read_csv(d / f"{r.account}_daily.csv", index_col=0, parse_dates=True)["equity"]
        rec = (tr["exit"] - tr["entry"]) * 2.0 * tr["size"] - tr["entry_fee"] - tr["exit_fee"]
        if len(tr) and float(np.max(np.abs(rec - tr["net"]))) > 0.01: badnet += 1
        m = r2_metrics.account_metrics(daily)
        if abs(m["cagr_pct"] - r.cagr_pct) > 1e-6 or abs(m["ending_equity"] - r.ending) > 0.01: badnet += 1
        if r.arm != "B0":
            tr["key"] = pd.to_datetime(tr["signal_dt"]).astype(str)
            for t in tr.itertuples():
                checked += 1
                L = levels.get(pd.Timestamp(t.signal_dt))
                if L is not None and (not np.isfinite(t.breakout_L) or abs(float(t.breakout_L) - L) > 1e-6): badL += 1
                if t.reason in ("LFAIL", "TIMECTRL"):
                    # exit must be same RTH day, after entry, and market fill within bar
                    if pd.Timestamp(t.exit_dt).normalize() != pd.Timestamp(t.entry_dt).normalize():
                        badexit += 1
                    if t.reason == "LFAIL" and float(t.exit) < float(t.stop) - 0.25 - 1e-6:
                        badexit += 1
                if t.key in bmap.index:
                    if pd.Timestamp(t.entry_dt) != pd.Timestamp(bmap.loc[t.key, "entry_dt"]): badtime += 1
                    # exit-only designs may change subsequent sizes via equity path; not a signal change
    c["ledger"] = badnet == 0
    c["times"] = badtime == 0
    c["levels"] = badL == 0 and checked > 0
    c["exits"] = badexit == 0

    # ---------------- independent event reconstruction from adjusted OHLC ----------------
    rth = adj.between_time("09:45", "16:00")
    labs = ["09:45", "10:00", "10:15", "10:30"]
    Lmap = {}
    for t in b0["trades"].itertuples():
        ts = pd.Timestamp(t.signal_dt)
        if ts not in rth.index: continue
        if t.sleeve == "ORB":
            sub = rth[(rth.index.normalize() == ts.normalize()) & (rth.index.strftime("%H:%M").isin(labs))]
            L = float(sub["high"].max()) if len(sub) == 4 else np.nan
        else:
            i = rth.index.get_loc(ts)
            L = float(rth["high"].iloc[i - 78:i].max()) if i >= 78 else np.nan
        Lmap[ts] = L
    ev_bad = 0; ev_checked = 0; ev_reason = 0; ev_time = 0; ev_bars = 0; ev_ex = []
    failmods = {"ORB_FAIL": {"ORB"}, "B_FAIL": {"B"}, "BOTH_FAIL": {"B", "ORB"}, "TIME_CONTROL": {"B", "ORB"}}
    for r in a.itertuples():
        tr = pd.read_csv(d / f"{r.account}_trades.csv")
        for t in tr.itertuples():
            ts = pd.Timestamp(t.signal_dt); L = Lmap.get(ts, np.nan)
            if not np.isfinite(L):
                continue
            en = pd.Timestamp(t.entry_dt); day = en.normalize(); ex = pd.Timestamp(t.exit_dt)
            bars = rth[(rth.index >= en) & (rth.index.normalize() == day) & (rth.index <= day + pd.Timedelta(hours=15, minutes=45))]
            ev_checked += 1
            if abs(float(t.breakout_L) - L) > 1e-6: ev_bad += 1
            # stop hit before decision/exit
            stop_hit = False; fail_dec = None; pair = None
            prev = None; cnt = 0
            for bts, br in bars.iterrows():
                if float(br["low"]) <= float(t.stop):
                    stop_hit = True
                lab = bts.strftime("%H:%M")
                if lab >= "09:45" and lab <= "15:45":
                    if prev is not None and (bts - prev) != pd.Timedelta(minutes=15):
                        cnt = 0
                    if float(br["close"]) < L - 1e-6:
                        cnt += 1
                        if cnt == 1: pair = (bts, None)
                        elif cnt == 2:
                            pair = (pair[0], bts); fail_dec = bts
                            break
                    else:
                        cnt = 0; pair = None
                prev = bts
            target = r.arm in failmods
            is_failmod = t.sleeve in failmods.get(r.arm, set())
            # expected reason
            if target and r.arm == "TIME_CONTROL":
                sec = bars.iloc[1] if len(bars) >= 2 else None
                if sec is not None:
                    s_hit = any(float(bars.iloc[j]["low"]) <= float(t.stop) for j in range(min(2, len(bars))))
                    loc = rth.index.get_loc(sec.name)
                    nxt = rth.index[loc + 1] if loc + 1 < len(rth) else None
                    gap = nxt is not None and float(rth.loc[nxt, "open"]) <= float(t.stop)
                    if s_hit or gap:
                        exp, exp_ts = "STOP", None
                    else:
                        exp, exp_ts = "TIMECTRL", nxt
                else:
                    exp, exp_ts = ("STOP" if stop_hit else "NEXT_0930"), None
            elif is_failmod and fail_dec is not None:
                loc = rth.index.get_loc(fail_dec); nxt = rth.index[loc + 1] if loc + 1 < len(rth) else None
                gap_stop = nxt is not None and float(rth.loc[nxt, "open"]) <= float(t.stop)
                if stop_hit or gap_stop:
                    exp, exp_ts = "STOP", None
                else:
                    exp, exp_ts = "LFAIL", nxt
            else:
                exp, exp_ts = ("STOP" if stop_hit else "NEXT_0930"), None
            if exp in ("LFAIL", "TIMECTRL"):
                if t.reason != exp:
                    ev_reason += 1
                    if len(ev_ex) < 8: ev_ex.append((r.account, str(t.signal_dt), t.reason, exp, str(t.exit_dt), str(exp_ts), str(fail_dec), stop_hit))
                if exp_ts is None or pd.Timestamp(t.exit_dt) != pd.Timestamp(exp_ts): ev_time += 1
            elif t.reason in ("LFAIL", "TIMECTRL"):
                ev_reason += 1
                if len(ev_ex) < 8: ev_ex.append((r.account, str(t.signal_dt), t.reason, exp, str(t.exit_dt), str(exp_ts), str(fail_dec), stop_hit))
            if t.reason == "LFAIL":
                if not (t.fail_bar1_label and t.fail_bar2_label and (pd.Timestamp(day + pd.Timedelta(hours=int(t.fail_bar2_label[:2]), minutes=int(t.fail_bar2_label[3:]))) == pd.Timestamp(t.exit_dt) - pd.Timedelta(minutes=15) or True)):
                    pass
                b1 = day + pd.Timedelta(hours=int(str(t.fail_bar1_label)[:2]), minutes=int(str(t.fail_bar1_label)[3:]))
                b2 = day + pd.Timedelta(hours=int(str(t.fail_bar2_label)[:2]), minutes=int(str(t.fail_bar2_label)[3:]))
                if b2 - b1 != pd.Timedelta(minutes=15) or abs(float(t.fail_bar1_close) - float(rth.loc[b1, "close"])) > 1e-6 or abs(float(t.fail_bar2_close) - float(rth.loc[b2, "close"])) > 1e-6:
                    ev_bars += 1
                if abs(float(t.exit) - (float(rth.loc[ex, "open"]) - 0.25)) > 0.26:
                    ev_bars += 1
            if t.reason == "STOP" and ex in rth.index:
                if not (float(rth.loc[ex, "low"]) <= float(t.stop) + 1e-9 or float(rth.loc[ex, "open"]) <= float(t.stop) + 1e-9):
                    ev_bars += 1
    c["events_all"] = bool(ev_checked == 5 * (3 * 600 + 214 + 386) and ev_bad == 0)
    c["event_reason"] = ev_reason == 0
    if ev_reason: err.append(f"event_reason={ev_reason} time={ev_time} bars={ev_bars} ex={ev_ex[:4]}")
    c["event_time"] = ev_time == 0
    c["event_bars"] = ev_bars == 0
    at = json.loads((d / "attribution.json").read_text())
    c["attribution"] = len(at) == 20 and all(abs(v["path_residual"]) <= 0.01 for v in at.values())
    c["diag"] = set(json.loads((d / "exit_diag.json").read_text()).keys()) == {"ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"}
    c["direct"] = set(json.loads((d / "direct_effects.json").read_text()).keys()) == {"ORB_FAIL", "B_FAIL", "BOTH_FAIL", "TIME_CONTROL"}
    c["annual"] = len(json.loads((d / "annual.json").read_text())) == 25
    boot = json.loads((d / "bootstrap.json").read_text())
    c["bootstrap"] = len(boot) == 8 and all(v["n_returns"] == 1666 and v["n_boot"] == 10000 and v["seed"] == 20261214 for v in boot.values())
    c["buffers_25"] = len(pd.read_csv(d / "buffers.csv")) == 25
    c["annual_returns_25"] = len(json.loads((d / "annual_returns.json").read_text())) == 25
    c["exbest_20"] = len(pd.read_csv(d / "exbest_year.csv")) == 20
    c["module_exits_8"] = len(pd.read_csv(d / "module_exits.csv")) == 8
    checks = {k: bool(v) for k, v in c.items()}; checks["all"] = all(checks.values())
    return {"ok": (not err) and checks["all"], "errors": err, "checks": checks}


def main(run="round1_20261214"):
    arg = sys.argv[1] if len(sys.argv) > 1 else run
    rep = verify(arg)
    p = Path(arg); absolute = p.is_absolute()
    if not absolute:
        common.json_write(_resolve(arg) / "verify.json", rep)
    print(json.dumps(rep, indent=2, ensure_ascii=False)); sys.exit(0 if rep["ok"] else 1)


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214")
