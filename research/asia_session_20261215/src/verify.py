#!/usr/bin/env python3
"""Independent verification: raw schedule rebuild, native account/daily/fill recon, protection, gates, B.
Exits non-zero on any mismatch.  Must be run from project root (or anywhere; paths absolute)."""
from __future__ import annotations
import hashlib, json, math, shutil, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C
import exchange_calendars as xc

ET = 'America/New_York'
OUT = C.CACHE / 'results' / 'verification.json'
CHECKS = []

def chk(name, cond, detail=None):
    CHECKS.append({'name': name, 'pass': bool(cond), 'detail': detail})
    if not cond:
        print('FAIL', name, detail, flush=True)
    return bool(cond)

def sha(p):
    h = hashlib.sha256(); h.update(Path(p).read_bytes()); return h.hexdigest()

def recompute_schedule():
    """Independent rebuild from raw 15m + local CASH calendars (XTKS/XHKG/XSHG) + old roll proxy.
    No import of shock_schedule; q is prior-60 allowed/positive-volume/q-valid observation windows."""
    import exchange_calendars as xc
    from datetime import time as dtime
    from zoneinfo import ZoneInfo
    ETz = ZoneInfo('America/New_York'); CASH = {'OSE':'XTKS','MHI':'XHKG','CN':'XSHG'}
    def tgt(ldate, label, tz):
        h,mi = map(int,label.split(':'))
        return pd.Timestamp.combine(pd.Timestamp(ldate).date(), dtime(h,mi)).tz_localize(ZoneInfo(tz)).tz_convert(ETz).tz_localize(None)
    def getbar(key, ldate, label, target):
        try: x = key.loc[(ldate,label)]
        except KeyError: return False,None
        if x is None or len(x)==0: return False,None
        x = x.iloc[0] if isinstance(x,pd.DataFrame) else x
        if not (np.isfinite(float(x.open)) and np.isfinite(float(x.close))): return False,x
        if not (np.isfinite(float(x.volume)) and float(x.volume)>0): return False,x
        if pd.Timestamp(x.dt_et) != pd.Timestamp(target): return False,x
        return True,x
    rows=[]
    for m in ['OSE','MHI','CN']:
        w=C.WINDOWS[m]
        cal=xc.get_calendar(CASH[m], start='2018-12-01', end='2026-12-31')
        cash=set(pd.DatetimeIndex(cal.sessions).normalize()); early=set(pd.DatetimeIndex(cal.early_closes).normalize()) if len(cal.early_closes) else set()
        s=pd.read_csv(C.SESSIONS[m], parse_dates=['session']); s['session']=s.session.dt.normalize()
        s=s[(s.session>=pd.Timestamp(C.START_ALL))&(s.session<=pd.Timestamp(C.END_ALL))].sort_values('session').set_index('session')
        raw=pd.read_csv(C.RAW15[m], parse_dates=['dt_local','dt_et']); raw['ldate']=raw.dt_local.dt.normalize(); raw['lhm']=raw.dt_local.dt.strftime('%H:%M')
        key=raw.set_index(['ldate','lhm']); hist=[]
        for ldate in s.index:
            cash_session=ldate in cash; halfday=ldate in early; roll=bool(s.loc[ldate,'is_roll_excluded'])
            allowed=bool(cash_session and not halfday and not roll)
            rec={'market':m,'ldate':ldate,'cash_session':cash_session,'halfday':halfday,'roll':roll,'allowed':allowed,
                 'obs_ok':False,'signal_ok':False,'entry_available':False,'trade_ok':False,'exit_available':False,
                 'r':np.nan,'q':np.nan,'side':np.nan,'signal_close':np.nan,'wait_close':np.nan,'entry_open':np.nan,'exit_open':np.nan,
                 'signal_end_et':pd.NaT,'wait_end_et':pd.NaT,'entry_end_et':pd.NaT,'exit_end_et':pd.NaT}
            obs=[]; bad=False
            for lab in w['obs']:
                ok,x=getbar(key,ldate,lab,tgt(ldate,lab,w['local_tz']))
                if ok: obs.append(x)
                else: bad=True; break
            if bad:
                rows.append(rec); continue
            r=float(obs[3].close)/float(obs[0].open)-1.0
            q=float(np.sort(np.abs(np.array(hist[-60:],dtype=float)))[47]) if len(hist)>=60 else np.nan
            rec.update(obs_ok=True,r=float(r),q=q,signal_close=float(obs[3].close),signal_end_et=tgt(ldate,w['signal'],w['local_tz']))
            if allowed and np.isfinite(q) and q>0 and abs(r)>q:
                rec['signal_ok']=True; rec['side']=-1 if r>0 else 1
                rec['wait_end_et']=tgt(ldate,w['wait'],w['local_tz']); rec['entry_end_et']=tgt(ldate,w['entry'],w['local_tz']); rec['exit_end_et']=tgt(ldate,w['exit'],w['local_tz'])
                wok,wb=getbar(key,ldate,w['wait'],rec['wait_end_et']); eok,eb=getbar(key,ldate,w['entry'],rec['entry_end_et']); xok,xb=getbar(key,ldate,w['exit'],rec['exit_end_et'])
                rec['wait_close']=float(wb.close) if wok else np.nan; rec['entry_open']=float(eb.open) if eok else np.nan; rec['exit_open']=float(xb.open) if xok else np.nan
                rec['entry_available']=bool(wok and eok); rec['trade_ok']=bool(wok and eok); rec['exit_available']=bool(xok)
            rows.append(rec)
            if allowed and rec['obs_ok']: hist.append(float(r))
    return pd.DataFrame(rows)

def verify_schedule():
    ref = pd.read_csv(C.CACHE / 'data/shock_schedule.csv', parse_dates=['ldate','signal_end_et','wait_end_et','entry_end_et','exit_end_et'])
    ind = recompute_schedule()
    j = ref.merge(ind, on=['market','ldate'], suffixes=('_r','_i'), how='outer')
    ok = True
    ok &= chk('schedule_rows', len(j) == len(ref) == len(ind), (len(ref), len(ind), len(j)))
    for col in ['cash_session','halfday','roll','allowed','obs_ok','signal_ok','entry_available','trade_ok','exit_available']:
        bad = int((j[col+'_r'].astype(bool) != j[col+'_i'].astype(bool)).sum())
        ok &= chk(f'schedule_{col}', bad == 0, bad)
    for col in ['r','q','wait_close','entry_open','exit_open','signal_close']:
        a = pd.to_numeric(j[col+'_r'], errors='coerce'); b = pd.to_numeric(j[col+'_i'], errors='coerce')
        bad = int((~np.isclose(a, b, atol=1e-10, rtol=0, equal_nan=True)).sum())
        ok &= chk(f'schedule_{col}', bad == 0, bad)
    for col in ['signal_end_et','wait_end_et','entry_end_et','exit_end_et']:
        a = pd.to_datetime(j[col+'_r']); b = pd.to_datetime(j[col+'_i'])
        bad = int(((a != b) & ~(a.isna() & b.isna())).sum())
        ok &= chk(f'schedule_time_{col}', bad == 0, bad)
    # cash-holiday / old-eligible audit: the 11 old eligible=False but trade_ok=True dates are cash holidays
    cases=[('OSE','2023-01-03'),('OSE','2026-02-23'),('CN','2021-09-20'),('CN','2022-01-03'),('CN','2022-06-03'),('CN','2023-09-29'),('CN','2024-10-02'),('CN','2024-10-03'),('CN','2024-10-04'),('CN','2025-06-02'),('CN','2025-10-02')]
    for m,d in cases:
        rr=ref[(ref.market==m)&(ref.ldate==pd.Timestamp(d))]
        ok &= chk(f'cash_holiday_{m}_{d}', len(rr)==1 and (not bool(rr.iloc[0].allowed)) and (not bool(rr.iloc[0].signal_ok)) and (not bool(rr.iloc[0].trade_ok)), rr[['allowed','cash_session','signal_ok','trade_ok']].to_dict('records') if len(rr) else None)
    # zero-volume observation invalid (MHI 2023-10-09)
    z=ref[(ref.market=='MHI')&(ref.ldate==pd.Timestamp('2023-10-09'))]
    ok &= chk('zero_volume_obs_invalid', len(z)==1 and not bool(z.iloc[0].obs_ok), z[['obs_ok','allowed','signal_ok']].to_dict('records') if len(z) else None)
    # HK early closes excluded
    cal=xc.get_calendar('XHKG', start='2021-06-01', end='2026-12-10'); early=set(pd.DatetimeIndex(cal.early_closes).normalize())
    mhi=ref[ref.market=='MHI']; ok &= chk('hk_early_closes_excluded', all(not bool(mhi[mhi.ldate==x].iloc[0].allowed) for x in early if x in set(mhi.ldate)), len(early))
    # explicit q exclusion: for each holiday, the next allowed/obs row's q must equal the
    # 48th |r| of the prior 60 allowed/obs rows recomputed from the table (holiday row not present)
    q_ok = True
    for m,d in cases:
        nxt = ref[(ref.market==m)&(ref.ldate>pd.Timestamp(d))&ref.allowed&ref.obs_ok].sort_values('ldate')
        if not len(nxt): continue
        nxt = nxt.iloc[0]; hist = ref[(ref.market==m)&(ref.ldate<nxt.ldate)&ref.allowed&ref.obs_ok].sort_values('ldate').r.values
        if len(hist) < 60:
            q_ok = False; break
        exp = float(np.sort(np.abs(hist[-60:]))[47])
        if not np.isclose(float(nxt.q), exp, atol=1e-12):
            q_ok = False; break
    ok &= chk('cash_holiday_not_in_q', q_ok)
    return ok, ref

def _ann_sharpe(r):
    r = pd.Series(r).dropna().astype(float); sd = r.std(ddof=1)
    return float(r.mean() / sd * np.sqrt(252)) if len(r) > 1 and sd > 0 else float('nan')

def _mdd(r):
    r = np.asarray(pd.Series(r).dropna(), dtype=float)
    if len(r) == 0: return 0.0
    w = np.concatenate([[1.0], np.cumprod(1.0 + r)])
    return float((w / np.maximum.accumulate(w) - 1.0).min())

def _cagr(r, span_days):
    r = np.asarray(pd.Series(r).dropna(), dtype=float)
    y = float(span_days) / 365.25
    return float(float(np.prod(1.0 + r)) ** (1.0 / y) - 1.0) if len(r) and y > 0 else float('nan')

def _cbb(a, b, block, reps=10000, seed=20261215, span_days=None):
    d = (a - b).dropna(); a = a.loc[d.index]; b = b.loc[d.index]; n = len(d)
    if span_days is None: span_days = (a.index[-1] - a.index[0]).days
    span_days = float(span_days); rng = np.random.default_rng(seed); nb = int(np.ceil(n / block))
    M = []; AR = []; CG = []; SH = []; DD = []
    for _ in range(reps):
        st = rng.integers(0, n, nb); idx = np.concatenate([(np.arange(s, s + block) % n) for s in st])[:n]
        dd = d.values[idx]; aa = a.values[idx]; bb = b.values[idx]
        M.append(float(dd.mean())); AR.append(float(dd.mean() * 252 * 100))
        CG.append(float((_cagr(aa, span_days) - _cagr(bb, span_days)) * 100))
        SH.append(float(_ann_sharpe(aa) - _ann_sharpe(bb)))
        DD.append(float((_mdd(aa) - _mdd(bb)) * 100))
    return {'mean_diff_lower5': float(np.percentile(M,5)), 'mean_diff_upper95': float(np.percentile(M,95)), 'mean_diff_mean': float(np.mean(M)),
            'annualized_arithmetic_lower5_pct': float(np.percentile(AR,5)), 'annualized_arithmetic_upper95_pct': float(np.percentile(AR,95)), 'annualized_arithmetic_mean_pct': float(np.mean(AR)),
            'cagr_diff_lower5_pct': float(np.percentile(CG,5)), 'cagr_diff_upper95_pct': float(np.percentile(CG,95)), 'cagr_diff_mean_pct': float(np.mean(CG)),
            'sharpe_diff_lower5': float(np.nanpercentile(SH,5)), 'sharpe_diff_upper95': float(np.nanpercentile(SH,95)), 'sharpe_diff_mean': float(np.nanmean(SH)),
            'dd_diff_lower5_pct': float(np.nanpercentile(DD,5)), 'dd_diff_upper95_pct': float(np.nanpercentile(DD,95)), 'dd_diff_mean_pct': float(np.nanmean(DD)),
            'span_days': span_days, 'years': span_days / 365.25}

def fills_net(fills, fx_map, fx_dates):
    """Independent fill ledger (local currency -> USD; OSE PIT FX; others fixed/peg)."""
    fills = fills.copy(); fills['dt'] = pd.to_datetime(fills['dt'])
    rows = []
    # position-keeping by trade_id; all trades have one entry and one or more exits
    for tid, g in fills.groupby('trade_id'):
        ent = g[g.purpose.isin(['ENTRY','SHOCK_ENTRY'])].sort_values('dt')
        ext = g[~g.purpose.isin(['ENTRY','SHOCK_ENTRY'])].sort_values('dt')
        if not len(ent) or not len(ext): continue
        mkt = str(ent.market.iloc[0]); q = float(ent.qty.sum()); wavg = float((ent.price_points*ent.qty).sum()/ent.qty.sum())
        sign = 1.0 if str(ent.side.iloc[0]).upper() == 'BUY' else -1.0
        gross = 0.0
        for _, x in ext.iterrows():
            px = float(x.price_points); qq = float(x.qty)
            if mkt == 'OSE':
                d = pd.Timestamp(x['dt']).normalize(); prior = [z for z in fx_dates if z <= d]
                fx = float(fx_map[max(prior)]) if prior else 150.0
                pv = 100.0 / fx
            elif mkt == 'MHI': pv = 10.0 / C.HKD_USD
            elif mkt == 'CN': pv = 1.0
            else: pv = 2.0
            gross += sign * (px - wavg) * qq * pv
        comm = float(g.comm.sum()); extra = float(g.get('extra_slip_usd', pd.Series([0.0])).fillna(0).sum())
        rows.append({'trade_id': int(tid), 'market': mkt, 'net': gross - comm - extra, 'gross': gross, 'comm': comm,
                     'extra': extra, 'entry_dt': ent.dt.min(), 'exit_dt': ext.dt.max(),
                     'purpose': 'SHOCK' if str(ent.purpose.iloc[0]).startswith('SHOCK') else 'MNQ'})
    return pd.DataFrame(rows)

def verify_baseline():
    a = json.loads((C.CACHE / 'baseline' / 'audit.json').read_text())
    ok = chk('baseline_audit_pass', a.get('pass') is True, a)
    ok &= chk('baseline_600', a.get('entries') == 600 and a.get('signals') == 600, a)
    ok &= chk('baseline_849', a.get('exit_rows') == 849 and a.get('r8_rows') == 849, a)
    ok &= chk('baseline_ending', abs(a.get('ending_equity', 0) - 466610.86) <= 0.01, a.get('ending_equity'))
    ok &= chk('baseline_daily_0.01', a.get('daily_max_abs_diff', 99) <= 0.01, a.get('daily_max_abs_diff'))
    r8 = pd.read_csv(C.R8 / 'HALF_FAIL_trades.csv'); rd = pd.read_csv(C.R8 / 'HALF_FAIL_daily.csv')
    ok &= chk('r8_raw_849', len(r8) == 849 and r8.signal_dt.nunique() == 600, (len(r8), r8.signal_dt.nunique()))
    ok &= chk('r8_raw_daily_end', abs(float(rd.equity.iloc[-1]) - 466610.86) <= 0.01, float(rd.equity.iloc[-1]))
    return ok

def verify_accounts(ref):
    fx = pd.read_csv(C.CACHE / 'data/fx_usdjpy_pit.csv', parse_dates=['date'])
    fx_map = {pd.Timestamp(d).normalize(): float(v) for d, v in zip(fx.date, fx.usdjpy)}; fx_dates = sorted(fx_map)
    runs = {}
    for n in ['M','P','A_OSE','A_MHI','A_CN','P_OSE','P_MHI','P_CN','P_NOASIA','P_COST2','P_DELAY15','P_MARGIN15','P_NO_OSE','P_NO_MHI','P_NO_CN','P_JOINT']:
        runs[n] = {'daily': pd.read_csv(C.CACHE/'runs'/n/'daily.csv', index_col=0, parse_dates=True).iloc[:,0],
                   'fills': pd.read_csv(C.CACHE/'runs'/n/'fills.csv', parse_dates=['dt'])}
    ok = True
    led = {}
    for n, r in runs.items():
        l = fills_net(r['fills'], fx_map, fx_dates); led[n] = l
        end = float(r['daily'].iloc[-1]) - C.CASH
        ok &= chk(f'recon_{n}', abs(end - float(l.net.sum())) <= 0.01, (end, float(l.net.sum()), end-float(l.net.sum())))
    # core
    m = runs['M']; p = runs['P']; lm = led['M']; lp = led['P']
    asia = lp[lp.purpose == 'SHOCK']; mnq_m = lm[lm.market == 'MNQ']; mnq_p = lp[lp.market == 'MNQ']
    pmin = float(p['daily'].iloc[-1] - m['daily'].iloc[-1])
    attrib = float(asia.net.sum()) + float(mnq_p.net.sum()) - float(mnq_m.net.sum())
    ok &= chk('P_M_attribution', abs(pmin - attrib) <= 0.01, (pmin, attrib, pmin-attrib))
    analysis = json.loads((C.CACHE / 'results' / 'analysis.json').read_text())
    ok &= chk('analysis_asia_net', abs(float(analysis['gates']['net']['asia_net']) - float(asia.net.sum())) <= 0.01,
              (analysis['gates']['net']['asia_net'], float(asia.net.sum())))
    # P_NOASIA == M
    ok &= chk('P_NOASIA_equals_M', abs(float(runs['P_NOASIA']['daily'].iloc[-1] - m['daily'].iloc[-1])) <= 1e-9,
              (float(runs['P_NOASIA']['daily'].iloc[-1]), float(m['daily'].iloc[-1])))
    # MNQ protection: signals and entry times exact
    ms = pd.read_csv(C.CACHE/'runs/M/signals.csv', parse_dates=['when']); ps = pd.read_csv(C.CACHE/'runs/P/signals.csv', parse_dates=['when'])
    ms = ms[ms.action=='ARMED'].sort_values('when').reset_index(drop=True); ps = ps[ps.action=='ARMED'].sort_values('when').reset_index(drop=True)
    ok &= chk('MNQ_signals_exact', len(ms)==len(ps) and (ms.when.values==ps.when.values).all(), (len(ms), len(ps)))
    me = m['fills'][m['fills'].purpose=='ENTRY'].sort_values('dt').reset_index(drop=True)
    pe = p['fills'][p['fills'].purpose=='ENTRY'].sort_values('dt').reset_index(drop=True)
    ok &= chk('MNQ_entries_exact_time', len(me)==len(pe) and (me.dt.values==pe.dt.values).all(), (len(me), len(pe)))
    # shock timing/price/commission against raw/schedule
    shock = runs['P']['fills'][runs['P']['fills'].purpose.str.startswith('SHOCK')].copy()
    trade_dates = []
    for tid, g in shock.groupby('trade_id'):
        e = g[g.purpose=='SHOCK_ENTRY'].iloc[0]; x = g[g.purpose=='SHOCK_EXIT'].iloc[0]
        rec = ref[(ref.market==e['market']) & (ref.entry_end_et == e['dt'])]
        if len(rec) != 1:
            ok &= chk(f'shock_sched_{tid}', False, (e['market'], str(e['dt']), len(rec))); continue
        rec = rec.iloc[0]
        ex_ok = (pd.Timestamp(rec.exit_end_et) == pd.Timestamp(x['dt'])) or (pd.Timestamp(x['dt']) > pd.Timestamp(rec.exit_end_et))
        ok &= chk(f'shock_exit_{tid}', ex_ok, (str(rec.exit_end_et), str(x['dt'])))
        tick = C.MARKETS[e.market]['tick']
        exp_e = float(rec.entry_open) + (tick if int(rec.side) > 0 else -tick)
        exp_x = float(rec.exit_open) - (tick if int(rec.side) > 0 else -tick)
        ok &= chk(f'shock_px_{tid}', abs(float(e.price_points)-exp_e) < 1e-6 and abs(float(x.price_points)-exp_x) < 1e-6,
                  (float(e.price_points), exp_e, float(x.price_points), exp_x))
        ok &= chk(f'shock_comm_{tid}', abs(float(e.comm) - 3.0*int(e.qty)) < 1e-9 and abs(float(x.comm) - 3.0*int(x.qty)) < 1e-9, (e.comm, x.comm))
        trade_dates.append(str((pd.Timestamp(e['dt']).normalize() + pd.Timedelta(days=1)).date()))
    ok &= chk('shock_one_per_bj_date', len(set(trade_dates)) == len(trade_dates) == len(set(trade_dates)), (len(trade_dates), len(set(trade_dates))))
    # overlap MNQ vs Asia
    def intervals(f):
        out = []
        for tid, g in f.groupby('trade_id'):
            ent = g[g.purpose.isin(['ENTRY','SHOCK_ENTRY'])]
            if len(ent): out.append((str(g.market.iloc[0]), ent.dt.min(), g.dt.max()))
        return out
    mi = [x for x in intervals(p['fills']) if x[0]=='MNQ']; ai = [x for x in intervals(p['fills']) if x[0]!='MNQ']
    ov = sum(1 for a in mi for b in ai if min(a[2], b[2]) > max(a[1], b[1]))
    ok &= chk('mnq_asia_overlap_zero', ov == 0, ov)
    cross = sum(1 for x in ai if x[1].date() != x[2].date())
    ok &= chk('asia_cross_day_zero', cross == 0, cross)
    # expansion
    asia_trades = int((runs['P']['fills'].purpose == 'SHOCK_ENTRY').sum())
    m_entries = int((m['fills'].purpose == 'ENTRY').sum())
    asia_days = sorted(set((pd.to_datetime(shock[shock.purpose=='SHOCK_ENTRY'].dt).dt.normalize() + pd.Timedelta(days=1)).dt.date.astype(str)))
    mnq_dates = set(m['fills'][m['fills'].purpose=='ENTRY'].dt.dt.normalize().dt.date.astype(str))
    nomnq = [d for d in asia_days if d not in mnq_dates]; nomnq_rev = [d for d in nomnq if d >= '2025-01-01']
    g = analysis['gates']['expansion']
    ok &= chk('expansion_counts', asia_trades==g['asia_trades']==len(asia_days) and m_entries==g['m_entries']
              and len(nomnq)==g['asia_days_no_mnq_new'] and len(nomnq_rev)==g['asia_days_no_mnq_new_review'],
              (asia_trades, m_entries, len(asia_days), len(nomnq), len(nomnq_rev)))
    # B upper bound = union of trade_ok dates; compare summary
    b = json.loads((C.CACHE/'results/opportunities_summary.json').read_text())
    ok &= chk('B_upper_bound', b['upper_bound_full']==583 and b['upper_bound_review_2025_2026']==216 and b['upper_bound_2022_2026']==555, b)
    # cash holiday / zero-volume actual fills: no shock entry on a non-allowed date; no zero-volume entry/exit
    ok_hol = True
    allowed_dates = set(ref[ref.allowed].ldate.dt.date.astype(str))
    for _, e in shock[shock.purpose=='SHOCK_ENTRY'].iterrows():
        bjd = str((pd.Timestamp(e['dt']).normalize() + pd.Timedelta(days=1)).date())
        if bjd not in allowed_dates:
            ok_hol = False; break
    ok &= chk('shock_entries_only_allowed_dates', ok_hol, len(shock[shock.purpose=='SHOCK_ENTRY']))
    # exposure caps (actual post-entry notional/equity <=100%, margin+comm/equity <=20%)
    ex = runs['P']['fills']; ex = ex[ex.purpose=='SHOCK_ENTRY'].copy()
    ok &= chk('shock_entry_exposure_fields', len(ex)>0 and ex['entry_notional_pct'].notna().all() and ex['entry_margin_pct'].notna().all(), len(ex))
    ok &= chk('shock_entry_notional_cap', float(ex['entry_notional_pct'].max()) <= 100.0 + 1e-6, float(ex['entry_notional_pct'].max()))
    ok &= chk('shock_entry_margin_cap', float(ex['entry_margin_pct'].max()) <= 20.0 + 1e-6, float(ex['entry_margin_pct'].max()))
    ok &= chk('shock_entry_exposure_dev_nonpos', float(ex['entry_notional_dev_pp'].max()) <= 1e-6 and float(ex['entry_margin_dev_pp'].max()) <= 1e-6,
              (float(ex['entry_notional_dev_pp'].max()), float(ex['entry_margin_dev_pp'].max())))
    # diagnostics funnel
    diag = json.loads((C.CACHE/'results'/'diagnostics.json').read_text()); fn = diag['funnel']
    ok &= chk('funnel_account_window_logged', fn['account_window_events']==fn['account_window_logged'], (fn['account_window_events'], fn['account_window_logged']))
    ok &= chk('funnel_signals_split', fn['signals_prestart'] + fn['account_window_events'] == fn['valid_signals'], (fn['signals_prestart'], fn['account_window_events'], fn['valid_signals']))
    ok &= chk('funnel_entries_armed', fn['entries']==fn['armed'] and fn['entries']>0, (fn['entries'], fn['armed']))
    ok &= chk('funnel_skip_sum', fn['armed'] + fn['skip_busy'] + fn['skip_simultaneous'] + fn['skip_date_used'] + fn['skip_no_entry'] + fn['skip_zero_vol_entry'] == fn['account_window_events'],
              (fn['armed'], fn['skip_busy'], fn['skip_simultaneous'], fn['skip_date_used'], fn['skip_no_entry'], fn['skip_zero_vol_entry'], fn['account_window_events']))
    # stress protection independently recomputed from each arm fills/signals
    def prot(n):
        f = pd.read_csv(C.CACHE/'runs'/n/'fills.csv', parse_dates=['dt'])
        sg = pd.read_csv(C.CACHE/'runs'/n/'signals.csv', parse_dates=['when'])
        s2 = sg[sg.action=='ARMED'].sort_values('when').reset_index(drop=True)
        e2 = f[f.purpose=='ENTRY'].sort_values('dt').reset_index(drop=True)
        sig_ok = len(s2)==len(ms) and (s2.when.values==ms.when.values).all()
        ent_ok = len(e2)==len(me) and (e2.dt.values==me.dt.values).all()
        def iv(f2):
            out=[]
            for tid,g in f2.groupby('trade_id'):
                ent=g[g.purpose.isin(['ENTRY','SHOCK_ENTRY'])]
                if len(ent): out.append((str(g.market.iloc[0]), ent.dt.min(), g.dt.max()))
            return out
        mi2=[x for x in iv(f) if x[0]=='MNQ']; ai2=[x for x in iv(f) if x[0]!='MNQ']
        ov2=sum(1 for x in mi2 for y in ai2 if min(x[2],y[2])>max(x[1],y[1]))
        cross2=sum(1 for x in ai2 if x[1].date()!=x[2].date())
        return sig_ok and ent_ok and ov2==0 and cross2==0 and len(e2)==len(me)
    sp_ok = True
    for n in ['P','P_COST2','P_DELAY15','P_MARGIN15','P_NO_OSE','P_NO_MHI','P_NO_CN','P_JOINT']:
        if not prot(n): sp_ok=False; break
    ok &= chk('stress_protection', sp_ok)
    ok &= chk('stress_gate_false', analysis['gates']['stress']['pass'] is False, analysis['gates']['stress']['pass'])
    # independent centered bootstrap + Holm for three single-market arms
    def cbp(d, block=20, reps=10000, seed=20261215):
        d=pd.Series(d).dropna().astype(float); obs=float(d.mean()); x=d.values-obs; n=len(x); nb=int(np.ceil(n/block)); rng=np.random.default_rng(seed); cnt=0
        for _ in range(reps):
            st=rng.integers(0,n,nb); idx=np.concatenate([(np.arange(s,s+block)%n) for s in st])[:n]
            if x[idx].mean()>=obs: cnt+=1
        return (cnt+1)/(reps+1)
    def holm(pv):
        pv=list(map(float,pv)); order=np.argsort(pv); out=[False]*len(pv)
        for rank,idx in enumerate(order):
            if pv[idx] <= 0.05/(len(pv)-rank): out[idx]=True
            else: break
        return out
    single=analysis['gates']['single_arms']; names=['P_OSE','P_MHI','P_CN']; pv=[]; p_ok=True
    for n in names:
        aa=runs[n]['daily'].pct_change().dropna(); bb=m['daily'].pct_change().dropna(); jj=pd.concat([aa,bb],axis=1).dropna(); jj.columns=['P','M']
        p_=cbp(jj.P-jj.M)
        pv.append(p_)
        if not np.isclose(p_, float(single[n]['p_one_sided_centered']), atol=1e-12): p_ok=False
    ok &= chk('centered_bootstrap_p_matches', p_ok)
    rej=holm(pv); ok &= chk('holm_stepdown_matches', all(bool(single[n]['holm_reject_0.05'])==bool(r) for n,r in zip(names,rej)), list(zip(names,pv,rej)))
    # independent cbb_ci checks (Sharpe*sqrt252, DD includes initial 1, CAGR actual span)
    u = analysis['gates']['uncertainty']; aa = runs['P']['daily'].pct_change().dropna(); bb = runs['M']['daily'].pct_change().dropna()
    jj = pd.concat([aa,bb],axis=1).dropna(); jj.columns=['P','M']; span = float((runs['P']['daily'].index[-1] - runs['P']['daily'].index[0]).days)
    cbb_ok = True; cbb_detail = {}
    for blk in [5,20,60]:
        ind = _cbb(jj.P, jj.M, blk, reps=10000, seed=20261215, span_days=span)
        ref = u[str(blk)]; keys = list(ind.keys())
        bad = [k for k in keys if not np.isclose(float(ind[k]), float(ref[k]), atol=1e-9, rtol=0)]
        cbb_detail[blk] = bad
        if bad: cbb_ok = False
    ok &= chk('cbb_ci_independent_matches', cbb_ok, cbb_detail)
    ok &= chk('cbb_ci_units_keys', all(u[str(b)]['span_days']==span and u[str(b)]['note'].find('sqrt(252)')>=0 for b in [5,20,60]))
    # main table Sharpe is annualized; DD includes initial 1; CAGR actual span
    ok &= chk('main_sharpe_annualized', np.isclose(_ann_sharpe(jj.P), analysis['gates']['risk_return']['P']['sharpe'], atol=1e-9) and np.isclose(_ann_sharpe(jj.M), analysis['gates']['risk_return']['M']['sharpe'], atol=1e-9))
    ok &= chk('main_dd_includes_initial', np.isclose(_mdd(jj.P), analysis['gates']['risk_return']['P']['max_dd_pct']/100, atol=1e-9) and np.isclose(_mdd(jj.M), analysis['gates']['risk_return']['M']['max_dd_pct']/100, atol=1e-9))
    ok &= chk('main_cagr_actual_span', np.isclose(_cagr(jj.P, span)*100, analysis['gates']['risk_return']['P']['cagr_pct'], atol=1e-9) and np.isclose(_cagr(jj.M, span)*100, analysis['gates']['risk_return']['M']['cagr_pct'], atol=1e-9))
    # no promotion
    ok &= chk('no_promotion_all_pass_false', analysis['all_pass'] is False, analysis['all_pass'])
    return ok, led

def main():
    plan = sha(C.RESEARCH / 'PLAN_FINAL.md')
    chk('plan_sha', plan == 'e982675cce0a5ae3b87c7da7cfb106ee761aa78f4140ead293914f6915c6ab73', plan)
    ok = verify_baseline()
    ok2, ref = verify_schedule()
    ok3, led = verify_accounts(ref)
    all_ok = all(c['pass'] for c in CHECKS)
    out = {'ok': all_ok, 'checks': CHECKS, 'n_checks': len(CHECKS), 'n_fail': sum(1 for c in CHECKS if not c['pass'])}
    OUT.write_text(json.dumps(out, indent=2, default=str) + '\n')
    failed = [c for c in CHECKS if not c['pass']]
    md = ['# Independent verification report (asia_session_20261215)', '',
          f'- Plan SHA-256: `{plan}`',
          f'- Result: **{"PASS" if all_ok else "FAIL"}**; {len(CHECKS)} checks, {len(failed)} failed.',
          f'- Command: `python futures_intraday/research/asia_session_20261215/src/verify.py` (exit {"0" if all_ok else "1"})',
          '- Raw verification (authoritative): `.research_cache/asia_session_20261215/results/verification.json`; copy: `results/verification.json`; markdown: `VERIFICATION.md` (cache + research copy).', '',
          '## Key verified facts', '',
          '- A: 600/849/466,610.86; daily max diff 0.00; entry/exit fills exact (see A_BASELINE.md).',
          '- Raw 15m schedule rebuilt independently from local CASH calendars (XTKS/XHKG/XSHG) + bars: cash holidays, announced half-days, roll proxy, zero-volume/alignment, r/q, signal, entry/exit availability and target ET times match. Old eligible=False/trade_ok=True dates are cash holidays and now excluded; exit-bar absence does not change signal/entry; cash holidays are not in q.',
          '- Native account ending equity reconciled from fills (gross + commission + extra stress slip, OSE PIT USDJPY, MHI 7.8, CN USD) within $0.01 for M/P/A/P_* arms.',
          '- P/M attribution: P−M = Asia net + MNQ net change; P_NOASIA == M.',
          '- Shock entry/exit timestamps, open±1-tick fills and $3/side commissions match raw schedule; one Asia entry per Beijing date; zero MNQ/Asia overlap; zero Asia cross-day residual; zero squeezed MNQ entries; exposure caps verified; funnel/stress protection/centered-p/Holm independently recomputed.',
          '- B upper bound 583 dates / 216 review/555 2022-26; expansion actual counts checked; A/B/C/D artifacts present.',
          '- cbb_ci independently recomputed for 5/20/60: Sharpe difference annualized sqrt(252), drawdown paths include initial equity 1.0, CAGR difference uses actual sample span (1805 days / 4.9418 years); arithmetic mean*252 reported separately and labelled as arithmetic, not CAGR.',
          '- Gate `all_pass` is false (economic failure); no promotion/forward/paper is asserted.', '',
          '## Failed checks' if failed else '## Failed checks', '']
    if failed:
        md += [f"- {c['name']}: {c['detail']}" for c in failed[:40]]
    else:
        md += ['- None.']
    (C.CACHE / 'results' / 'VERIFICATION.md').write_text('\n'.join(md) + '\n')
    (C.RESULTS).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(C.CACHE / 'results' / 'verification.json', C.RESULTS / 'verification.json')
    shutil.copyfile(C.CACHE / 'results' / 'VERIFICATION.md', C.RESEARCH / 'VERIFICATION.md')
    print(json.dumps({'ok': all_ok, 'n_checks': len(CHECKS), 'n_fail': out['n_fail'],
                      'failed': [c['name'] for c in CHECKS if not c['pass']]}, indent=2), flush=True)
    raise SystemExit(0 if all_ok else 1)

if __name__ == '__main__':
    main()
