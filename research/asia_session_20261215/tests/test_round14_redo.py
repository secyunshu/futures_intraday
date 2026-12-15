"""Round-14 rework regression tests (written BEFORE the fixes).  Run from trades root."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd, pytest
ROOT = Path('/Users/yunshu/project/trades')
RES = ROOT / 'futures_intraday/research/asia_session_20261215'
CACHE = ROOT / '.research_cache/asia_session_20261215'
sys.path.insert(0, str(RES / 'src'))
import config as C

# ---- 1. cash holiday / halfday / q history / exit independence / zero volume
def test_cash_holidays_excluded_and_old_eligible_mismatch():
    import shock_schedule as S
    d = S.build_all()
    cases = [('OSE','2023-01-03'),('OSE','2026-02-23'),
             ('CN','2021-09-20'),('CN','2022-01-03'),('CN','2022-06-03'),('CN','2023-09-29'),
             ('CN','2024-10-02'),('CN','2024-10-03'),('CN','2024-10-04'),('CN','2025-06-02'),('CN','2025-10-02')]
    for m, ds in cases:
        r = d[(d.market==m) & (d.ldate==pd.Timestamp(ds))]
        assert len(r)==1, (m,ds,len(r))
        assert not bool(r.iloc[0].allowed), (m,ds,'cash holiday must be excluded')
        assert not bool(r.iloc[0].signal_ok), (m,ds,'cash holiday must not signal')
        assert not bool(r.iloc[0].trade_ok), (m,ds,'cash holiday must not trade')

def test_halfday_calendar_not_full_day_nrth():
    import shock_schedule as S, exchange_calendars as xc
    cal = xc.get_calendar('XHKG', start='2021-06-01', end='2026-12-10')
    early = [pd.Timestamp(x) for x in cal.early_closes]
    d = S.build_all(); mhi = d[d.market=='MHI'].set_index('ldate')
    for x in early:
        if x in mhi.index:
            assert not bool(mhi.loc[x,'allowed']), f'HK announced halfday {x} must be excluded'
    # no cash calendar date => excluded (cash holiday proxy)
    d2 = S.build_all()
    assert set(d2[(d2.market=='MHI') & d2.allowed].ldate) <= set(pd.Timestamp(x) for x in xc.get_calendar('XHKG', start='2021-06-01', end='2026-12-10').sessions)

def test_q_excludes_cash_holiday_and_truncation_causal():
    import shock_schedule as S
    bars = S._read_bars('CN')
    full = S.build_market('CN', bars=bars)
    # r of CN 2022-01-03 is huge? make sure it is excluded from q; q on next allowed day equals
    # q computed from allowed obs only (no holiday r)
    d0 = full[full.ldate == pd.Timestamp('2022-01-03')].iloc[0]
    d1 = full[(full.ldate > pd.Timestamp('2022-01-03')) & full.allowed & full.obs_ok].iloc[0]
    hist = full[(full.ldate < d1.ldate) & full.allowed & full.obs_ok].r.values
    assert len(hist) >= 60
    exp = float(np.sort(np.abs(hist[-60:]))[47])
    assert abs(float(d1.q)-exp) < 1e-15
    assert not bool(d0.allowed)
    # truncating all rows after a cutoff must not change any signal/r/q at/before cutoff
    cutoff = pd.Timestamp('2023-06-30')
    tr = bars[bars.ldate <= cutoff].copy()
    part = S.build_market('CN', bars=tr)
    cols = ['allowed','obs_ok','signal_ok','trade_ok','r','q','side']
    a = full[full.ldate <= cutoff][['ldate']+cols].reset_index(drop=True)
    b = part[part.ldate <= cutoff][['ldate']+cols].reset_index(drop=True)
    assert a.shape == b.shape
    for c in cols:
        if c in ('r','q','side'):
            assert np.allclose(a[c].astype(float), b[c].astype(float), equal_nan=True), c
        else:
            assert (a[c].astype(bool).values == b[c].astype(bool).values).all(), c

def test_removing_exit_bar_does_not_change_signal_or_entry():
    import shock_schedule as S
    bars = S._read_bars('MHI')
    sig = S.build_market('MHI', bars=bars)
    row = sig[(sig.signal_ok) & (sig.trade_ok) & (sig.exit_available)].iloc[0]
    w = S.C.WINDOWS['MHI']
    mask = ~((bars.ldate == row.ldate) & (bars.lhm == w['exit']))
    tr = bars[mask].copy()
    out = S.build_market('MHI', bars=tr)
    r = out[out.ldate == row.ldate].iloc[0]
    assert bool(r.signal_ok) == bool(row.signal_ok)
    assert bool(r.entry_available) == bool(row.entry_available)
    assert bool(r.trade_ok) == bool(row.trade_ok)
    assert bool(r.exit_available) is False
    assert float(r.entry_open) == float(row.entry_open)
    assert float(r.wait_close) == float(row.wait_close)
    # q on future rows must not change because exit bar existence is irrelevant to observation history
    fut = out[out.ldate > row.ldate]
    fut0 = sig[sig.ldate > row.ldate]
    assert np.allclose(fut.q.astype(float).values, fut0.q.astype(float).values, equal_nan=True)

def test_zero_volume_bars_are_not_valid_observations():
    import shock_schedule as S
    bars = S._read_bars('MHI')
    z = bars[(bars.ldate == pd.Timestamp('2023-10-09')) & (bars.lhm == '09:45')]
    assert len(z)==1 and float(z.iloc[0].volume)==0.0
    out = S.build_market('MHI', bars=bars)
    r = out[out.ldate == pd.Timestamp('2023-10-09')].iloc[0]
    assert bool(r.obs_ok) is False, 'zero-volume observation window must not be valid'
    # a zero-volume wait/entry/exit must not create a fill; exit is delayed (engine level tested below)
    # synthetic: zero all wait/entry bars on a signal date -> entry_available false, signal remains
    row = out[(out.signal_ok) & (out.entry_available)].iloc[0]
    w = S.C.WINDOWS['MHI']
    b2 = bars.copy()
    b2.loc[(b2.ldate==row.ldate) & (b2.lhm==w['entry']) & (row.market=='MHI'), 'volume'] = 0.0
    out2 = S.build_market('MHI', bars=b2)
    r2 = out2[out2.ldate == row.ldate].iloc[0]
    assert bool(r2.signal_ok) == bool(row.signal_ok)
    assert bool(r2.entry_available) is False

# ---- 2. centered bootstrap / Holm
def test_centered_bootstrap_pvalue_known_input():
    import analyze as A
    # constant positive difference: centered null has zero mass; observed mean 0.001 must give p ~ 1/(reps+1), not ~1
    d = pd.Series([0.001]*100, index=pd.date_range('2022-01-03', periods=100, freq='B'))
    p = A.centered_bootstrap_p(d, block=20, reps=10000, seed=20261215)
    assert p < 0.001, p
    # mean exactly zero -> p should be large (centered null; observed 0)
    d0 = pd.Series([0.001, -0.001]*50, index=pd.date_range('2022-01-03', periods=100, freq='B'))
    p0 = A.centered_bootstrap_p(d0, block=20, reps=10000, seed=20261215)
    assert p0 > 0.4

def test_holm_stepdown_known_inputs():
    import analyze as A
    # classic failure-then-later-p would be wrongly rejected by naive loop; must stop at first non-rejection
    assert A.holm_stepdown([0.02, 0.02, 0.02], alpha=0.05) == [False, False, False]
    assert A.holm_stepdown([0.04, 0.04, 0.04], alpha=0.05) == [False, False, False]
    assert A.holm_stepdown([0.01, 0.04, 0.04], alpha=0.05) == [True, False, False]
    assert A.holm_stepdown([0.01, 0.02, 0.03], alpha=0.05) == [True, True, True]
    assert A.holm_stepdown([0.001, 0.002, 0.03], alpha=0.05) == [True, True, True]

# ---- 3. plan-section-3 diagnostics
def test_diagnostics_known_and_funnel():
    import diagnostics as D
    # known 1-lot fixed long/short and wait/hold returns
    sched = pd.DataFrame([
        dict(market='MHI', ldate=pd.Timestamp('2022-01-05'), signal_close=100.0, wait_close=99.0,
             entry_open=98.0, exit_open=100.0, side=1, entry_end_et=pd.Timestamp('2022-01-04 22:00'), exit_end_et=pd.Timestamp('2022-01-04 22:45')),
        dict(market='MHI', ldate=pd.Timestamp('2022-01-06'), signal_close=100.0, wait_close=102.0,
             entry_open=103.0, exit_open=101.0, side=-1, entry_end_et=pd.Timestamp('2022-01-05 22:00'), exit_end_et=pd.Timestamp('2022-01-05 22:45')),
    ])
    x = D.per_trade_diagnostics(sched, point_values={'MHI': 10.0/C.HKD_USD})
    assert len(x)==2
    assert np.isclose(x.iloc[0].wait_ret, 98.0/100.0-1.0)
    assert np.isclose(x.iloc[0].hold_ret, 100.0/98.0-1.0)
    assert np.isclose(x.iloc[0].hold_ret_dir, 100.0/98.0-1.0)
    assert np.isclose(x.iloc[1].hold_ret_dir, -(101.0/103.0-1.0))
    assert np.isclose(x.iloc[1].fixed_long_1lot_usd, (101.0-103.0)*10.0/C.HKD_USD)
    assert np.isclose(x.iloc[1].fixed_short_1lot_usd, (103.0-101.0)*10.0/C.HKD_USD)

def test_funnel_totals_and_no_missing_signals():
    import diagnostics as D
    r = D.build_funnel()
    # every account-window valid signal must appear in exactly one ledger action (armed or skip)
    assert r['account_window_events'] == r['account_window_logged']
    assert r['signals_prestart'] + r['account_window_events'] == r['valid_signals']
    assert r['entries'] == r['armed']
    assert r['valid_signals'] >= r['entries'] > 0


# ---- 4. engine: missing/zero-volume exit must delay, never drop entry; open misalignment invalid
def test_open_misalignment_marks_entry_unavailable():
    import shock_schedule as S
    bars = S._read_bars('MHI')
    row = S.build_market('MHI', bars=bars)
    r = row[(row.signal_ok) & (row.entry_available)].iloc[0]
    w = S.C.WINDOWS['MHI']
    b2 = bars.copy()
    # move the entry bar's ET label by 5 minutes -> misaligned with target
    m = (b2.ldate == r.ldate) & (b2.lhm == w['entry'])
    b2.loc[m, 'dt_et'] = pd.to_datetime(b2.loc[m, 'dt_et']) + pd.Timedelta(minutes=5)
    out = S.build_market('MHI', bars=b2)
    r2 = out[out.ldate == r.ldate].iloc[0]
    assert bool(r2.signal_ok) == bool(r.signal_ok)
    assert bool(r2.entry_available) is False

def _run_mhi_with_exit_mod(mode):
    import engine as E
    fx = pd.read_csv(CACHE/'data/fx_usdjpy_pit.csv', parse_dates=['date'])
    fx_map = {pd.Timestamp(d).normalize(): float(v) for d, v in zip(fx.date, fx.usdjpy)}
    shock = pd.read_csv(CACHE/'data/shock_schedule.csv')
    base = pd.read_csv(CACHE/'runs/A_MHI/fills.csv', parse_dates=['dt'])
    ent = base[base.purpose=='SHOCK_ENTRY'].iloc[0]; tid = int(ent.trade_id)
    ex = base[(base.trade_id==tid) & (base.purpose=='SHOCK_EXIT')].iloc[0]
    target = pd.Timestamp(ex['dt'])
    feed = pd.read_pickle(CACHE/'data/feed_MHI.pkl').copy()
    if mode == 'remove':
        assert target in feed.index
        feed = feed.drop(index=target)
    elif mode == 'zero':
        assert target in feed.index
        feed.loc[target, 'volume'] = 0.0
    feeds = {m: pd.read_pickle(CACHE/'data'/f'feed_{m}.pkl') for m in ['MNQ','OSE','MHI','CN']}
    feeds['MHI'] = feed
    spec = E.ArmSpec('A_MHI_TEST', ['MHI'], shock_mode=True, shock_markets=['MHI'], requires_mnq_flat=False,
                     start_date='2022-01-03', end_date='2026-12-10')
    return E.run_arm(spec, feeds, shock_schedule=shock, fx_map=fx_map), ent, ex

@pytest.mark.parametrize('mode', ['remove','zero'])
def test_engine_missing_or_zero_exit_delays_but_keeps_entry(mode):
    res, ent, ex = _run_mhi_with_exit_mod(mode)
    f = res['fills'].copy(); f['dt'] = pd.to_datetime(f['dt'])
    e2 = f[(f.purpose=='SHOCK_ENTRY') & (f.market=='MHI')]
    # same first entry trade (same entry bar/time, same effective price/qty)
    assert len(e2) > 0
    e2 = e2.sort_values('dt').iloc[0]
    assert e2['dt'] == pd.Timestamp(ent['dt']) and abs(float(e2.price_points)-float(ent.price_points)) < 1e-9 and int(e2.qty) == int(ent.qty)
    # the target exit bar is not used; exit is delayed to a later bar
    x2 = f[(f.trade_id==e2.trade_id) & (f.purpose=='SHOCK_EXIT')]
    assert len(x2)==1
    assert pd.Timestamp(x2.iloc[0]['dt']) > pd.Timestamp(ex['dt'])
    notes = res['shock_notes']
    assert any(str(n).startswith('SHOCK_DELAYED_EXIT') or str(n).startswith('SHOCK_EXIT_ZERO_VOLUME_WAIT') for n in notes.get('note', []))
