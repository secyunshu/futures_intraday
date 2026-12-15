#!/usr/bin/env python3
"""Asia first-hour shock schedule (round-14 rework).

Design (pre-registered plan final, section 3/4):
  * local CASH exchange calendars (XTKS / XHKG / XSHG) define cash holidays and
    announced half-days (exchange_calendars early_closes).  The old futures
    ``n_rth`` full-day count is NOT used (it is a look-ahead proxy and misses
    cash holidays).
  * q = 48th ascending |r| of the prior 60 eligible allowed observation windows,
    excluding today; cash holidays, announced half-days, roll-proxy dates and
    zero-volume observation windows never enter q.
  * a valid signal is allowed if allowed & four complete positive-volume obs bars
    & q>0 & |r|>q.  It does NOT depend on the exit bar.
  * entry needs a positive-volume, correctly aligned wait + entry bar.  Exit may
    be missing/zero-volume; ``exit_available`` records that and the native engine
    delays the exit to the first tradable bar after target, never dropping the
    signal/entry because of the exit bar.
  * prices are main-continuous (conditional study; actual monthly contracts are
    not available for 2021-2025 — see DATA_AUDIT.md).
"""
from __future__ import annotations
import sys, time
from datetime import time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd
import exchange_calendars as xc
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

ET = ZoneInfo('America/New_York')
CASH_CAL = {'OSE': 'XTKS', 'MHI': 'XHKG', 'CN': 'XSHG'}
_CAL_CACHE = {}

def _cash_cal(m):
    if m not in _CAL_CACHE:
        c = xc.get_calendar(CASH_CAL[m], start='2018-12-01', end='2026-12-31')
        sess = set(pd.DatetimeIndex(c.sessions).normalize())
        early = set(pd.DatetimeIndex(c.early_closes).normalize()) if len(c.early_closes) else set()
        _CAL_CACHE[m] = (sess, early)
    return _CAL_CACHE[m]

def _et_target(ldate, label, tzname):
    h, mi = map(int, label.split(':'))
    local = pd.Timestamp.combine(pd.Timestamp(ldate).date(), dtime(h, mi)).tz_localize(ZoneInfo(tzname))
    return local.tz_convert(ET).tz_localize(None)

def _read_sessions(m):
    d = pd.read_csv(C.SESSIONS[m], parse_dates=['session'])
    d['session'] = d['session'].dt.normalize()
    d = d[(d.session >= pd.Timestamp(C.START_ALL)) & (d.session <= pd.Timestamp(C.END_ALL))]
    d = d.sort_values('session').set_index('session')
    d['roll'] = d['is_roll_excluded'].astype(bool)
    return d

def _read_bars(m):
    d = pd.read_csv(C.RAW15[m], parse_dates=['dt_local', 'dt_et'])
    d['ldate'] = d.dt_local.dt.normalize()
    d['lhm'] = d.dt_local.dt.strftime('%H:%M')
    d['volume'] = pd.to_numeric(d['volume'], errors='coerce')
    return d

def _bar(key, ldate, label, target_et):
    """Return (ok, row, reason).  Requires exist, positive volume, aligned ET end label."""
    try:
        x = key.loc[(ldate, label)]
    except KeyError:
        return False, None, 'missing'
    if x is None or len(x) == 0:
        return False, None, 'missing'
    x = x.iloc[0] if isinstance(x, pd.DataFrame) else x
    try:
        if not (np.isfinite(float(x.open)) and np.isfinite(float(x.close))):
            return False, x, 'nonfinite'
    except Exception:
        return False, x, 'nonfinite'
    if not (np.isfinite(float(x.volume)) and float(x.volume) > 0):
        return False, x, 'zero_volume'
    if pd.Timestamp(x.dt_et) != pd.Timestamp(target_et):
        return False, x, 'misaligned_open'
    return True, x, ''

def build_market(m, bars=None, sessions=None):
    sess = _read_sessions(m) if sessions is None else sessions
    bars = _read_bars(m) if bars is None else bars
    w = C.WINDOWS[m]; cash_sess, cash_early = _cash_cal(m)
    key = bars.set_index(['ldate', 'lhm'])
    rows = []; hist = []
    sig_et = _et_target  # local name alias
    for ldate in sess.index:
        ldate = pd.Timestamp(ldate).normalize()
        s = sess.loc[ldate]
        cash_session = ldate in cash_sess
        halfday = ldate in cash_early
        roll = bool(s['roll'])
        allowed = bool(cash_session and not halfday and not roll)
        sig_e = _et_target(ldate, w['signal'], w['local_tz'])
        wait_e = _et_target(ldate, w['wait'], w['local_tz'])
        entry_e = _et_target(ldate, w['entry'], w['local_tz'])
        exit_e = _et_target(ldate, w['exit'], w['local_tz'])
        rec = dict(market=m, ldate=ldate, cash_session=cash_session, halfday=halfday, roll=roll,
                   allowed=allowed, obs_ok=False, signal_ok=False, entry_available=False,
                   trade_ok=False, exit_available=False, r=np.nan, q=np.nan, side=np.nan,
                   signal_close=np.nan, wait_close=np.nan, entry_open=np.nan, exit_open=np.nan,
                   signal_end_et=pd.NaT, wait_end_et=pd.NaT, entry_end_et=pd.NaT, exit_end_et=pd.NaT,
                   bj_date=str(ldate.date()), reason='', entry_reason='', exit_reason='')
        # four observation bars (all need positive volume + aligned end labels)
        obs = []; obs_bad = []
        for lab in w['obs']:
            tgt = _et_target(ldate, lab, w['local_tz'])
            ok, x, why = _bar(key, ldate, lab, tgt)
            if ok: obs.append(x)
            else: obs_bad.append(f'{lab}:{why}')
        if obs_bad:
            rec['obs_ok'] = False
            rec['reason'] = 'obs_' + ','.join(obs_bad[:2])
            rows.append(rec); continue
        r = float(obs[3].close) / float(obs[0].open) - 1.0
        if not np.isfinite(r):
            rec['reason'] = 'bad_r'; rows.append(rec); continue
        q = float(np.sort(np.abs(np.array(hist[-60:], dtype=float)))[47]) if len(hist) >= 60 else np.nan
        rec.update(obs_ok=True, r=float(r), q=q, signal_close=float(obs[3].close), signal_end_et=sig_e)
        if allowed and np.isfinite(q) and q > 0 and abs(r) > q:
            rec['signal_ok'] = True
            rec['side'] = -1 if r > 0 else 1
            rec['absr_over_q'] = abs(r) / q
            # target entry/exit regardless of exit-bar existence
            rec['wait_end_et'] = wait_e; rec['entry_end_et'] = entry_e; rec['exit_end_et'] = exit_e
            wait_ok, wb, wr = _bar(key, ldate, w['wait'], wait_e)
            ent_ok, eb, er = _bar(key, ldate, w['entry'], entry_e)
            ex_ok, xb, xr = _bar(key, ldate, w['exit'], exit_e)
            rec['wait_close'] = float(wb.close) if wait_ok else np.nan
            rec['entry_open'] = float(eb.open) if ent_ok else np.nan
            rec['exit_open'] = float(xb.open) if ex_ok else np.nan
            rec['entry_available'] = bool(wait_ok and ent_ok)
            rec['trade_ok'] = bool(rec['entry_available'])
            rec['exit_available'] = bool(ex_ok)
            rec['entry_reason'] = '' if rec['entry_available'] else ('wait_' + wr if not wait_ok else 'entry_' + er)
            rec['exit_reason'] = '' if ex_ok else ('exit_' + xr)
            rec['reason'] = '' if rec['entry_available'] else 'no_entry_bar'
        else:
            if not allowed:
                rec['reason'] = 'not_allowed' if not cash_session else ('halfday' if halfday else ('roll' if roll else 'not_allowed'))
            elif not np.isfinite(q): rec['reason'] = 'no_q'
            elif q <= 0: rec['reason'] = 'q_le0'
            else: rec['reason'] = 'below_q'
        rows.append(rec)
        if allowed and rec['obs_ok']:
            hist.append(float(r))
    return pd.DataFrame(rows)

def build_all():
    out = []
    for m in ['OSE', 'MHI', 'CN']:
        out.append(build_market(m))
    df = pd.concat(out, ignore_index=True)
    df['bj_date'] = df['ldate'].dt.strftime('%Y-%m-%d')
    return df

if __name__ == '__main__':
    df = build_all()
    out = C.CACHE / 'data'; out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / 'shock_schedule.csv', index=False)
    print('rows', len(df))
    print(df.groupby(['market', 'allowed', 'signal_ok', 'trade_ok', 'exit_available']).size().to_string())
    for m in ['OSE', 'MHI', 'CN']:
        d = df[(df.market == m)]
        print(m, 'allowed', int(d.allowed.sum()), 'signal', int(d.signal_ok.sum()), 'entry_avail', int(d.entry_available.sum()),
              'exit_avail', int(d.exit_available.sum()), 'trade', int(d.trade_ok.sum()))
    u = df[df.signal_ok].groupby('bj_date').size()
    print('union signal_ok days', len(u), 'entry_available dates', len(df[df.entry_available].bj_date.unique()))
    print('years', u.groupby(u.index.str[:4]).size().to_dict())
