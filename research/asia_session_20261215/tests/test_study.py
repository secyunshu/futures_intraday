"""Regression tests for asia_session_20261215.  Run from trades root:
    /Users/yunshu/project/venv/bin/python -m pytest futures_intraday/research/asia_session_20261215/tests -q
"""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path
import numpy as np, pandas as pd, pytest
ROOT = Path('/Users/yunshu/project/trades')
RES = ROOT / 'futures_intraday/research/asia_session_20261215'
CACHE = ROOT / '.research_cache/asia_session_20261215'
sys.path.insert(0, str(RES / 'src'))
import config as C, verify as V

def test_plan_fingerprint():
    assert V.sha(C.RESEARCH / 'PLAN_FINAL.md') == 'e982675cce0a5ae3b87c7da7cfb106ee761aa78f4140ead293914f6915c6ab73'

def test_A_baseline_native_600_849_equity():
    a = json.loads((CACHE / 'baseline' / 'audit.json').read_text())
    assert a['pass'] is True
    assert a['entries'] == 600 and a['signals'] == 600 and a['exit_rows'] == 849 and a['r8_rows'] == 849
    assert abs(a['ending_equity'] - 466610.86) <= 0.01
    assert a['daily_max_abs_diff'] <= 0.01
    assert a['signal_dt_exact'] and a['entry_dt_price_origqty_exact'] and a['exits_bad'] == 0

def test_schedule_clock_and_no_lookahead():
    ref = pd.read_csv(CACHE / 'data/shock_schedule.csv', parse_dates=['ldate','signal_end_et','wait_end_et','entry_end_et','exit_end_et'])
    # independent raw recompute; checks r/q/signal/trade/entry/exit ET timestamps
    ok, ref2 = V.verify_schedule()
    assert ok
    # MHI winter entry end 11:00 HKT = 22:00 ET previous day; summer = 23:00 ET previous day
    m = ref[ref.market == 'MHI']
    w = m[(m.ldate == '2022-01-05')].iloc[0]
    assert pd.Timestamp(w.entry_end_et) == pd.Timestamp('2022-01-04 22:00:00')
    s = m[(m.ldate >= '2022-07-01') & m.trade_ok].iloc[0]
    assert pd.Timestamp(s.entry_end_et).hour == 23
    # OSE winter 10:30 JST = 20:30 ET prev; entry is 10:15 JST, wait 10:00-10:15
    o = ref[(ref.market == 'OSE') & (ref.ldate == '2022-01-14')].iloc[0]
    assert bool(o.trade_ok) and pd.Timestamp(o.entry_end_et) == pd.Timestamp('2022-01-13 20:30:00')
    # q must be from prior windows: verify strict signal rows p and q>0; and first 60 have no signal
    assert (ref[ref.signal_ok].q > 0).all()
    assert (ref[ref.signal_ok].r.abs() > ref[ref.signal_ok].q - 1e-15).all()
    # no-lookahead spot check: recompute q for one row from prior 60 allowed obs only
    raw = pd.read_csv(C.RAW15['MHI'], parse_dates=['dt_local']); raw['ldate']=raw.dt_local.dt.normalize(); raw['lhm']=raw.dt_local.dt.strftime('%H:%M')
    key = raw.set_index(['ldate','lhm'])
    hist=[]; target=None
    for ldate, g in m.groupby('ldate'):
        if ldate == w.ldate: target=(hist.copy(), w); break
        if bool(g.iloc[0].allowed) and bool(g.iloc[0].obs_ok): hist.append(float(g.iloc[0].r))
    assert target is not None
    hist, row = target
    assert int(row.signal_ok) == int(abs(row.r) > np.sort(np.abs(hist[-60:]))[47])
    assert int(row.signal_ok) == 0 or len(hist) >= 60

def test_native_pnl_reconciliation_and_protection():
    fx = pd.read_csv(CACHE/'data/fx_usdjpy_pit.csv', parse_dates=['date'])
    fx_map = {pd.Timestamp(d).normalize(): float(v) for d,v in zip(fx.date,fx.usdjpy)}; fx_dates=sorted(fx_map)
    for n in ['M','P','A_OSE','A_MHI','A_CN','P_OSE','P_MHI','P_CN']:
        d = pd.read_csv(CACHE/'runs'/n/'daily.csv', index_col=0, parse_dates=True).iloc[:,0]
        f = pd.read_csv(CACHE/'runs'/n/'fills.csv', parse_dates=['dt'])
        l = V.fills_net(f, fx_map, fx_dates)
        assert abs((float(d.iloc[-1]) - C.CASH) - float(l.net.sum())) <= 0.01, n
    m = pd.read_csv(CACHE/'runs/M/daily.csv', index_col=0, parse_dates=True).iloc[:,0]
    p = pd.read_csv(CACHE/'runs/P/daily.csv', index_col=0, parse_dates=True).iloc[:,0]
    pn = pd.read_csv(CACHE/'runs/P_NOASIA/daily.csv', index_col=0, parse_dates=True).iloc[:,0]
    assert abs(float(pn.iloc[-1]) - float(m.iloc[-1])) < 1e-9
    a = json.loads((CACHE/'results/analysis.json').read_text())
    assert a['gates']['protection']['signal_times_100pct'] and a['gates']['protection']['entry_times_100pct']
    assert a['gates']['protection']['mnq_asia_overlap_pairs'] == 0
    assert a['gates']['protection']['asia_cross_day_residual'] == 0
    assert a['gates']['protection']['squeezed_mnq_entries'] == 0

def test_B_upper_bound_and_decision_no_promotion():
    b = json.loads((CACHE/'results/opportunities_summary.json').read_text())
    assert b['upper_bound_full'] == 583 and b['upper_bound_2022_2026'] == 555 and b['upper_bound_review_2025_2026'] == 216
    a = json.loads((CACHE/'results/analysis.json').read_text())
    assert a['all_pass'] is False
    # economic failure must be explicit; no promotion is encoded by all_pass false and conditional study
    assert a['gates']['expansion']['pass_20pct'] and a['gates']['expansion']['pass_50'] and a['gates']['expansion']['pass_review15']
    assert a['gates']['protection']['pass'] is True

def test_independent_verify_command_passes():
    r = subprocess.run([sys.executable, str(RES / 'src' / 'verify.py')], capture_output=True, text=True, cwd=str(ROOT))
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    v = json.loads((CACHE/'results/verification.json').read_text())
    assert v['ok'] is True and v['n_fail'] == 0
