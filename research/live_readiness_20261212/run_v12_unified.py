#!/usr/bin/env python3
"""WP5: re-run v1.2 (d200 long/flat) with the corrected unified gate + stress matrix.

Frozen strategy/signals/sizing are unchanged. Only the daily gate series is
rebuilt with the WP2 canonical definition: full NYSE sessions only, real 16:00
close, roll adjustment when close_timestamp < 09:45 cutoff. Original reports and
caches are not overwritten.

Stress matrix (no parameter optimisation): baseline, doubled commission,
0.5/1.0 pt slippage, 1.5x/2x fixed margin, 3-lot cap, 5%/10% missed entry days
(seeds 1-3). Latency/tick-replay scenarios are NOT_RUN (no tick data).
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import backtrader as bt, numpy as np, pandas as pd

HERE = Path(__file__).resolve().parent; REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/live_readiness_20261212"
ORIG = REPO.parent / ".research_cache/mnq_trend_direction_20261211"
for p in (REPO/"research/v11_replay", REPO/"research/mirror_short_20261211", REPO/"research/trend_direction_20261211"):
    sys.path.insert(0, str(p))
from engine import CASH, COMMISSION, MULT, new_broker  # noqa
from study import K, load_bars, roll_adjust  # noqa
from run_direction import build_feed, DirFeed, Dual, daily_equity  # noqa
import prepare_trend_data as ptd  # noqa

WINDOW = ("2020-04-27", "2026-12-10 16:00:00")
MARGIN = 5540.0

def canonical_daily() -> pd.Series:
    """Raw spliced daily closes (no adjustment); the gate oracle applies gaps.

    F01: the old code pre-adjusted this series with the 17-row table and then the
    oracle adjusted again, double-adjusting early bars. Now the splice stays raw
    and `gate_oracle` is the single place that applies the canonical 21-row gaps.
    """
    def one(path):
        raw = ptd.load_15m(path)
        raw = raw[raw.volume > 0]
        return ptd.rth_daily(raw)
    nq = one(REPO/"data/nq_15m_2019_2020.csv")
    mnq = one(REPO.parent/".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv")
    nq = nq[nq.index < mnq.index[0]]
    daily = pd.concat([nq, mnq]).sort_index()
    return daily[~daily.index.duplicated(keep="last")]


def d200_regime(daily: pd.Series) -> pd.Series:
    """F01: strict canonical gate via the independent Python oracle."""
    import gate_oracle as oracle
    cal, gaps = oracle.load_calendar(), oracle.load_gaps()
    out = {}
    for d in daily.index:
        if d not in cal:
            continue
        r = oracle.state_for(daily, cal, gaps, d)
        out[d] = 1.0 if r["state"] == oracle.UP else (-1.0 if r["state"] == oracle.DOWN else 0.0)
    return pd.Series(out).sort_index()

def run_one(df, raw_close, regime, name, *, margin=MARGIN, commission=COMMISSION, slip=0.25, cap=None, drop=None, seed=0):
    data = df.copy()
    if drop:
        days = pd.DatetimeIndex(sorted(set(data.index.normalize()[data.lsig.to_numpy() > 0])))
        if len(days):
            rng = np.random.RandomState(seed)
            hit = set(rng.choice(days, size=max(1, int(len(days)*drop)), replace=False))
            lsig = data.lsig.to_numpy().copy()
            mask = data.index.normalize().isin(hit)
            lsig[mask] = 0.0
            data["lsig"] = lsig
    data["regime"] = regime.reindex(data.index.normalize()).fillna(0.0).to_numpy()
    core = new_broker(); core.adddata(DirFeed(dataname=data))
    core.addstrategy(Dual, raw_close=raw_close.reindex(data.index), cap=cap, margin=margin, mode="long_flat")
    core.broker.setcash(CASH)
    core.broker.setcommission(commission=commission, mult=MULT, margin=margin, commtype=bt.CommInfoBase.COMM_FIXED)
    core.broker.set_slippage_fixed(slip)
    s = core.run()[0]
    marks = pd.DataFrame(s.equity, columns=["dt","value","pos"]).set_index("dt")
    t = pd.DataFrame(s.trades, columns=["signal_dt","entry_dt","exit_dt","side","sleeve","size","entry","exit","stop","reason","net"])
    d = daily_equity(marks); r = d.pct_change().dropna(); days_n = (d.index[-1]-d.index[0]).days
    row = dict(case=name, entries=len(t), ret_pct=float(100*(d.iloc[-1]/CASH-1)),
               cagr=float(100*((d.iloc[-1]/CASH)**(365.25/days_n)-1)),
               max_dd=float(100*(d/d.cummax()-1).min()),
               sharpe=float(r.mean()/r.std()*np.sqrt(252)),
               net_sum=float(t.net.sum()) if len(t) else 0.0,
               fees=float(2*commission*t["size"].sum()) if len(t) else 0.0,
               gross=float((t.net + 2*commission*t["size"]).sum()) if len(t) else 0.0)
    return row, t, d

def main():
    out = CACHE/"results"; out.mkdir(parents=True, exist_ok=True)
    raw = load_bars(REPO.parent/".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv")
    adj = roll_adjust(raw)
    df = build_feed(adj)
    daily = canonical_daily()
    reg = d200_regime(daily)
    # gate-state diff vs original d200 series
    old = pd.read_csv(ORIG/"inputs/regimes.csv", parse_dates=["session"]).set_index("session")["d200"]
    common = reg.index.intersection(old.index)
    diff_days = [d.strftime("%Y-%m-%d") for d in common if reg[d] != old[d]]
    print(f"gate state diff vs original: {len(diff_days)} / {len(common)} days")
    if diff_days: print("  first diffs:", diff_days[:10])

    scenarios = [
        ("baseline", {}), ("commission_2x", dict(commission=2*COMMISSION)),
        ("slip_0.5", dict(slip=0.5)), ("slip_1.0", dict(slip=1.0)),
        ("margin_1.5x", dict(margin=1.5*MARGIN)), ("margin_2x", dict(margin=2*MARGIN)),
        ("cap_3", dict(cap=3)),
        ("missed_5_s1", dict(drop=0.05, seed=1)), ("missed_5_s2", dict(drop=0.05, seed=2)),
        ("missed_5_s3", dict(drop=0.05, seed=3)),
        ("missed_10_s1", dict(drop=0.10, seed=1)), ("missed_10_s2", dict(drop=0.10, seed=2)),
        ("missed_10_s3", dict(drop=0.10, seed=3)),
    ]
    rows = []
    for name, kw in scenarios:
        row, trades, d = run_one(df, raw.close, reg, name, **kw)
        rows.append(row)
        for c in (trades, d.rename("equity")):
            c.to_csv(out/f"{name}_{'trades' if c is trades else 'daily'}.csv")
        print(f"{name:16s} entries {row['entries']:4d} ret {row['ret_pct']:+9.1f}%  dd {row['max_dd']:7.1f}%  "
              f"sharpe {row['sharpe']:.2f}  fees {row['fees']:,.0f}  net {row['net_sum']:,.0f}")
    summary = pd.DataFrame(rows)
    summary.to_csv(out/"summary.csv", index=False)
    summary.to_csv(HERE/"summary.csv", index=False)
    base = summary[summary.case == "baseline"].iloc[0]
    diff = pd.DataFrame([dict(
        metric="gate_state_days_differing", value=len(diff_days),
        note="corrected canonical daily (16:00 only, close_timestamp roll) vs original d200",
    ), dict(metric="baseline_entries", value=int(base.entries), note=f"original cached: {len(pd.read_csv(ORIG/'results/d200_long_flat_trades.csv'))}"),
       dict(metric="baseline_ret_pct", value=round(float(base.ret_pct),2), note="original report +948.48% (2020-04-27..2026-12-10)"),
       dict(metric="baseline_max_dd", value=round(float(base.max_dd),2), note="original report -17.29%"),
       dict(metric="baseline_sharpe", value=round(float(base.sharpe),2), note="original report 1.84")])
    diff.to_csv(HERE/"diff_vs_original.csv", index=False)
    (HERE/"gate_diff_dates.json").write_text(json.dumps(diff_days, indent=0))
    manifest = dict(
        head=__import__("subprocess").check_output(["git","-C",str(REPO),"rev-parse","HEAD"], text=True).strip(),
        data={"roll_gaps_sha256": __import__("hashlib").sha256((REPO/"mnq-v11/roll_gaps.csv").read_bytes()).hexdigest(),
              "roll_schedule_sha256": __import__("hashlib").sha256((REPO/"mnq-v11/roll_schedule.csv").read_bytes()).hexdigest(),
              "nq_2019_sha256": __import__("hashlib").sha256((REPO/"data/nq_15m_2019_2020.csv").read_bytes()).hexdigest(),
              "mnq_ext_sha256": __import__("hashlib").sha256((REPO.parent/".research_cache/mnq_mirror_short_20261211/inputs/mnq_ext.csv").read_bytes()).hexdigest(),
              "canonical_sessions_sha256": __import__("hashlib").sha256((REPO/"mnq-v11/sessions_full.csv").read_bytes()).hexdigest(),
              "roll_dates_rth_sha256": __import__("hashlib").sha256((REPO/"research/trend_lab/results/audit/out/roll_dates_rth.csv").read_bytes()).hexdigest()},
        window=WINDOW, cash=CASH, commission=COMMISSION, mult=MULT, base_margin=MARGIN, slippage=0.25,
        frozen="v1.1 long rules + d200 long/flat; no parameter changes",
        not_run=["latency/intraday tick replay (no tick data)", "real broker fees/margin history"],
    )
    (HERE/"manifest.json").write_text(json.dumps(manifest, indent=2))
    # copy baseline trade/daily deliverables
    for f in ("baseline_trades.csv", "baseline_daily.csv"):
        (HERE/f).write_text((out/f).read_text())
    print(f"\ngate diff dates -> {HERE/'gate_diff_dates.json'}")
    print(f"summary -> {HERE/'summary.csv'}")

if __name__ == "__main__":
    main()
