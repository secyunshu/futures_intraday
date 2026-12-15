#!/usr/bin/env python3
"""C/D analysis: native account metrics, tick/daily attribution, gates, stress, bootstrap."""
from __future__ import annotations
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

PV = {'MNQ': 2.0, 'MHI': 10.0 / C.HKD_USD, 'CN': 1.0, 'OSE': None}
TICK = {'MNQ': 0.25, 'MHI': 1.0, 'CN': 1.0, 'OSE': 5.0}

def load_run(name):
    d = C.CACHE / 'runs' / name
    out = {}
    for k in ['daily','fills','signals','shock_signals','shock_notes','marks']:
        p = d / f'{k}.csv'
        try:
            if k == 'daily':
                out[k] = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:,0] if p.exists() and p.stat().st_size else pd.DataFrame()
            else:
                out[k] = pd.read_csv(p) if p.exists() and p.stat().st_size else pd.DataFrame()
        except pd.errors.EmptyDataError:
            out[k] = pd.DataFrame()
    for k in ['fills']:
        if len(out[k]): out[k]['dt'] = pd.to_datetime(out[k]['dt'])
    for k in ['signals','shock_signals','shock_notes']:
        if len(out[k]) and 'when' in out[k]: out[k]['when'] = pd.to_datetime(out[k]['when'])
    if len(out['marks']): out['marks']['dt'] = pd.to_datetime(out['marks']['dt'])
    return out

def fx_at(fx_map, dates, dt):
    # last PIT date <= dt.normalize()
    d = pd.Timestamp(dt).normalize(); s = pd.Series([pd.Timestamp(x) for x in dates] + [d]); s = s.sort_values()
    prior = [x for x in dates if x <= d]
    if not prior: return 150.0
    return float(fx_map[max(prior)])

def load_fx():
    fx = pd.read_csv(C.CACHE / 'data/fx_usdjpy_pit.csv', parse_dates=['date'])
    m = {pd.Timestamp(d).normalize(): float(v) for d, v in zip(fx.date, fx.usdjpy)}
    return m, sorted(m.keys())

def signed_net(fills, fx_map, fx_dates):
    """Independent accounting from fills: gross USD + commissions + extra slip. Returns rows per trade."""
    rows = []
    for tid, g in fills.groupby('trade_id'):
        g = g.sort_values('dt')
        ent = g[g.purpose.isin(['ENTRY','SHOCK_ENTRY'])]
        ext = g[~g.purpose.isin(['ENTRY','SHOCK_ENTRY'])]
        if len(ent) == 0 or len(ext) == 0: continue
        e = ent.iloc[0]; mkt = str(e['market']); qty = float(e['qty'])
        sign = 1.0 if str(e['side']).upper() == 'BUY' else -1.0
        # if multiple entries in a trade, sum them
        e_all = ent
        wavg_entry = float((e_all['price_points'] * e_all['qty']).sum() / e_all['qty'].sum())
        qty = float(e_all['qty'].sum())
        gross = 0.0; comm = float(e_all['comm'].sum()) + float(ext['comm'].sum())
        for _, x in ext.iterrows():
            px = float(x['price_points']); q = float(x['qty'])
            if mkt == 'OSE':
                fxe = fx_at(fx_map, fx_dates, x['dt'])
                pv = 100.0 / fxe
            elif mkt == 'MHI':
                pv = 10.0 / C.HKD_USD
            elif mkt == 'CN':
                pv = 1.0
            else:
                pv = 2.0
            # exit side is opposite; P&L = sign * (px - entry) * q * pv
            gross += sign * (px - wavg_entry) * q * pv
        extra = float(g.get('extra_slip_usd', pd.Series([0.0])).fillna(0).sum())
        rows.append({'trade_id': int(tid), 'market': mkt, 'qty': qty, 'entry_dt': ent['dt'].min(), 'exit_dt': ext['dt'].max(),
                     'gross_usd': gross, 'comm': comm, 'extra_slip_usd': extra, 'net': gross - comm - extra,
                     'purpose': 'SHOCK' if str(e['purpose']).startswith('SHOCK') else ('MNQ' if mkt == 'MNQ' else 'ASIA')})
    return pd.DataFrame(rows)

def metrics(daily, marks=None):
    e = daily.dropna().astype(float)
    days = (e.index[-1] - e.index[0]).days
    cagr = ((e.iloc[-1] / C.CASH) ** (365.25 / days) - 1) * 100 if days > 0 else np.nan
    dd = float((e / e.cummax() - 1).min() * 100)
    ret = e.pct_change().dropna()
    sharpe = float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else np.nan
    out = {'days': int(len(e)), 'start': str(e.index[0].date()), 'end': str(e.index[-1].date()),
           'ending_equity': float(e.iloc[-1]), 'cagr_pct': float(cagr), 'max_dd_pct': dd, 'sharpe': float(sharpe)}
    if marks is not None and len(marks):
        mm = marks[(marks.dt >= e.index[0]) & (marks.dt <= pd.Timestamp(e.index[-1]) + pd.Timedelta(hours=23, minutes=59))]
        v = pd.concat([pd.Series([C.CASH]), mm.value.reset_index(drop=True)])
        out['max_dd_15m_pct'] = float((v / v.cummax() - 1).min() * 100)
    return out

def yearly(daily, marks=None):
    e = daily.dropna().astype(float); rows = []
    for y, g in e.groupby(e.index.year):
        prior = e[e.index < g.index[0]]
        anchor = float(prior.iloc[-1]) if len(prior) else C.CASH
        block = pd.concat([pd.Series([anchor]), g.reset_index(drop=True)])
        ret = block.pct_change().dropna()
        row = {'year': int(y), 'days': int(len(g)), 'return_pct': float((g.iloc[-1] / anchor - 1) * 100),
               'dd_pct': float((block / block.cummax() - 1).min() * 100),
               'sharpe': float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else np.nan,
               'ending_equity': float(g.iloc[-1])}
        if marks is not None and len(marks):
            mm = marks[(marks.dt >= pd.Timestamp(f'{y}-01-01')) & (marks.dt <= pd.Timestamp(f'{y}-12-31 23:59:59'))]
            if len(mm):
                v = pd.concat([pd.Series([anchor]), mm.value.reset_index(drop=True)])
                row['dd_15m_pct'] = float((v / v.cummax() - 1).min() * 100)
        rows.append(row)
    return pd.DataFrame(rows)

def annualized_sharpe(ret):
    """Annualized Sharpe (zero rf), sqrt(252) (project convention, main table)."""
    r = pd.Series(ret).dropna().astype(float)
    sd = r.std(ddof=1)
    return float(r.mean() / sd * np.sqrt(252)) if len(r) > 1 and sd > 0 else float('nan')

def max_drawdown(ret):
    """Max drawdown of a return path INCLUDING the initial equity 1.0 (first-day loss counted)."""
    r = np.asarray(pd.Series(ret).dropna(), dtype=float)
    if len(r) == 0:
        return 0.0
    wealth = np.concatenate([[1.0], np.cumprod(1.0 + r)])
    return float((wealth / np.maximum.accumulate(wealth) - 1.0).min())

def cagr_from_returns(ret, span_days):
    """Compound annual growth rate over the actual sample calendar span (not mean*252)."""
    r = np.asarray(pd.Series(ret).dropna(), dtype=float)
    years = float(span_days) / 365.25
    if len(r) == 0 or years <= 0:
        return float('nan')
    wealth = float(np.prod(1.0 + r))
    return float(wealth ** (1.0 / years) - 1.0)

def cbb_ci(a, b, block, reps=10000, seed=20261215, span_days=None):
    """Circular block bootstrap of paired daily returns.

    Outputs:
      * mean daily return difference (fraction) and arithmetic annualized mean diff
        = mean*252 (NOT CAGR);
      * per-resample CAGR difference using the actual sample-year span
        (compound annualization, not mean*252);
      * annualized Sharpe difference: each path Sharpe is annualized with sqrt(252)
        (consistent with the main table), then differenced;
      * drawdown difference: each path max drawdown includes initial equity 1.0,
        so a first-day loss is counted; difference in percentage points.
    """
    d = (a - b).dropna(); a = a.loc[d.index]; b = b.loc[d.index]; n = len(d)
    if span_days is None:
        try:
            span_days = (pd.Timestamp(a.index[-1]) - pd.Timestamp(a.index[0])).days
        except Exception:
            span_days = n / 252.0 * 365.25
    span_days = float(span_days); years = span_days / 365.25
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / block))
    means = []; arith = []; cagr = []; shp = []; dds = []
    for _ in range(reps):
        starts = rng.integers(0, n, nb)
        idx = np.concatenate([(np.arange(s, s + block) % n) for s in starts])[:n]
        dd = d.values[idx]; aa = a.values[idx]; bb = b.values[idx]
        means.append(float(dd.mean()))
        arith.append(float(dd.mean() * 252.0 * 100.0))
        cagr.append(float((cagr_from_returns(aa, span_days) - cagr_from_returns(bb, span_days)) * 100.0))
        shp.append(float(annualized_sharpe(aa) - annualized_sharpe(bb)))
        dds.append(float((max_drawdown(aa) - max_drawdown(bb)) * 100.0))
    means = np.array(means); arith = np.array(arith); cagr = np.array(cagr); shp = np.array(shp); dds = np.array(dds)
    return {'block': int(block), 'reps': int(reps), 'seed': int(seed), 'span_days': float(span_days), 'years': float(years),
            'mean_diff_lower5': float(np.percentile(means, 5)), 'mean_diff_upper95': float(np.percentile(means, 95)),
            'mean_diff_mean': float(means.mean()),
            'annualized_arithmetic_lower5_pct': float(np.percentile(arith, 5)),
            'annualized_arithmetic_upper95_pct': float(np.percentile(arith, 95)),
            'annualized_arithmetic_mean_pct': float(arith.mean()),
            'cagr_diff_lower5_pct': float(np.percentile(cagr, 5)),
            'cagr_diff_upper95_pct': float(np.percentile(cagr, 95)),
            'cagr_diff_mean_pct': float(cagr.mean()),
            'sharpe_diff_lower5': float(np.nanpercentile(shp, 5)),
            'sharpe_diff_upper95': float(np.nanpercentile(shp, 95)),
            'sharpe_diff_mean': float(np.nanmean(shp)),
            'dd_diff_lower5_pct': float(np.nanpercentile(dds, 5)),
            'dd_diff_upper95_pct': float(np.nanpercentile(dds, 95)),
            'dd_diff_mean_pct': float(np.nanmean(dds)),
            'note': 'mean_diff= daily fraction; arithmetic mean*252; CAGR uses actual sample span; Sharpe annualized sqrt(252); DD includes initial 1.0'}

def centered_bootstrap_p(d, block=20, reps=10000, seed=20261215):
    """One-sided p-value for mean(d)>0 under a CENTERED circular block bootstrap null.

    Resample (d - observed_mean), so the null distribution has mean zero; p is the
    fraction of resampled means >= observed mean (plus-one correction)."""
    d = pd.Series(d).dropna().astype(float)
    if len(d) == 0:
        return float('nan')
    obs = float(d.mean()); x = (d.values - obs); n = len(x); nb = int(np.ceil(n / block))
    rng = np.random.default_rng(seed); cnt = 0
    for _ in range(reps):
        st = rng.integers(0, n, nb)
        idx = np.concatenate([(np.arange(s, s + block) % n) for s in st])[:n]
        if x[idx].mean() >= obs:
            cnt += 1
    return float((cnt + 1) / (reps + 1))

def holm_stepdown(pvals, alpha=0.05):
    """Holm step-down: reject while p_(i) <= alpha/(m-i); STOP at first non-rejection."""
    pv = list(map(float, pvals)); m = len(pv); order = np.argsort(pv); out = [False] * m
    for rank, idx in enumerate(order):
        if pv[idx] <= alpha / (m - rank):
            out[idx] = True
        else:
            break
    return out

def main():
    fx_map, fx_dates = load_fx()
    runs = {n: load_run(n) for n in ['M','P','A_OSE','A_MHI','A_CN','P_OSE','P_MHI','P_CN','M_NOHALF','P_NOASIA','P_COST2','P_DELAY15','P_MARGIN15','P_NO_OSE','P_NO_MHI','P_NO_CN','P_JOINT']}
    met = {}; led = {}; yr = {}
    for n, r in runs.items():
        marks = r.get('marks')
        met[n] = metrics(r['daily'], marks)
        yr[n] = yearly(r['daily'], marks)
        if len(r['fills']):
            led[n] = signed_net(r['fills'], fx_map, fx_dates)
            led[n].to_csv(C.CACHE / 'results' / f'ledger_{n}.csv', index=False)
    # M/P core
    M, P = runs['M'], runs['P']; m, p = met['M'], met['P']
    lm, lp = led['M'], led['P']
    mnq_m = lm[lm.market == 'MNQ']; mnq_p = lp[lp.market == 'MNQ']; asia_p = lp[lp.purpose == 'SHOCK']
    asia_net = float(asia_p.net.sum()); mnq_p_net = float(mnq_p.net.sum()); mnq_m_net = float(mnq_m.net.sum())
    p_total = float(p['ending_equity'] - C.CASH); m_total = float(m['ending_equity'] - C.CASH)
    recon = {'M_ending_minus_cash': m_total, 'M_fills_net': mnq_m_net, 'M_recon_diff': m_total - mnq_m_net,
             'P_ending_minus_cash': p_total, 'P_fills_net': float(lp.net.sum()), 'P_recon_diff': p_total - float(lp.net.sum()),
             'Asia_net': asia_net, 'P_MNQ_net': mnq_p_net, 'M_MNQ_net': mnq_m_net,
             'P_minus_M_ending': float(p['ending_equity'] - m['ending_equity']),
             'attrib_Asia_plus_MNQ_delta': asia_net + (mnq_p_net - mnq_m_net),
             'attrib_diff': float(p['ending_equity'] - m['ending_equity']) - (asia_net + (mnq_p_net - mnq_m_net))}
    # segments
    def seg(d, a, b): return d[(d.index >= pd.Timestamp(a)) & (d.index <= pd.Timestamp(b))]
    segs = {'research': ('2022-01-03','2024-12-31'), 'review': ('2025-01-01','2026-12-10'), 'full': ('2022-01-03','2026-12-10')}
    seg_metrics = {}
    for k, (a,b) in segs.items():
        pm = seg(P['daily'], a, b); mm = seg(M['daily'], a, b)
        rp = float(pm.iloc[-1]/pm.iloc[0]-1)*100; rm = float(mm.iloc[-1]/mm.iloc[0]-1)*100
        al = asia_p[(asia_p.exit_dt >= pd.Timestamp(a)) & (asia_p.exit_dt <= pd.Timestamp(b) + pd.Timedelta(hours=23, minutes=59))]
        seg_metrics[k] = {'M_return_pct': rm, 'P_return_pct': rp, 'P_minus_M_return_pp': rp - rm,
                          'Asia_net': float(al.net.sum()), 'Asia_trades': int(len(al))}
    # expansion
    m_entries = int((M['fills'].purpose == 'ENTRY').sum())
    asia_entries = asia_p[asia_p.trade_id.notna()]
    # Asia bj_date = ET entry date + 1 day (all three sessions are ET prior evening); verify from entry hour
    asia_days = sorted(set((asia_p.entry_dt.dt.normalize() + pd.Timedelta(days=1)).dt.date.astype(str)))
    mnq_entry_dates = set(M['fills'][M['fills'].purpose == 'ENTRY'].dt.dt.normalize().dt.date.astype(str))
    no_mnq = [d for d in asia_days if d not in mnq_entry_dates]
    no_mnq_review = [d for d in no_mnq if d >= '2025-01-01']
    expansion = {'m_entries': m_entries, 'asia_trades': int(len(asia_p)), 'asia_pct_of_m': float(len(asia_p)/m_entries*100),
                 'threshold_trades': int(math.ceil(0.20*m_entries)), 'asia_days': len(asia_days),
                 'asia_days_no_mnq_new': len(no_mnq), 'asia_days_no_mnq_new_review': len(no_mnq_review),
                 'pass_20pct': bool(len(asia_p) >= math.ceil(0.20*m_entries)), 'pass_50': bool(len(no_mnq) >= 50), 'pass_review15': bool(len(no_mnq_review) >= 15)}
    expansion['pass'] = bool(expansion['pass_20pct'] and expansion['pass_50'] and expansion['pass_review15'])
    # protection
    ms = M['signals'][M['signals'].action == 'ARMED'].sort_values('when'); ps = P['signals'][P['signals'].action == 'ARMED'].sort_values('when')
    me = M['fills'][M['fills'].purpose == 'ENTRY'].sort_values('dt'); pe = P['fills'][P['fills'].purpose == 'ENTRY'].sort_values('dt')
    sig_same = bool(len(ms) == len(ps) and (ms.when.values == ps.when.values).all())
    entry_same = bool(len(me) == len(pe) and (me.dt.values == pe.dt.values).all())
    # overlap positions (entry fill to last exit fill per trade)
    def intervals(fills):
        out = []
        for tid, g in fills.groupby('trade_id'):
            ent = g[g.purpose.isin(['ENTRY','SHOCK_ENTRY'])]
            if not len(ent): continue
            t0 = ent.dt.min(); t1 = g.dt.max(); mkt = str(g.market.iloc[0])
            out.append((mkt, t0, t1))
        return out
    mnq_int = [x for x in intervals(P['fills']) if x[0]=='MNQ']; asia_int = [x for x in intervals(P['fills']) if x[0]!='MNQ']
    overlaps = 0
    for a in mnq_int:
        for b in asia_int:
            if max(a[1], b[1]) < min(a[2], b[2]): overlaps += 1
    cross_day = sum(1 for x in asia_int if x[1].date() != x[2].date())
    # holding/overlap minutes and monthly/gap activity
    def mins(x): return float(x.total_seconds() / 60.0)
    asia_hold = [(x[2] - x[1]).total_seconds() / 60.0 for x in asia_int]
    mnq_hold = [(x[2] - x[1]).total_seconds() / 60.0 for x in mnq_int]
    ov_min = 0.0
    for a in mnq_int:
        for b in asia_int:
            lo = max(a[1], b[1]); hi = min(a[2], b[2])
            if hi > lo: ov_min += (hi - lo).total_seconds() / 60.0
    asia_entry_dates = sorted(set(pd.to_datetime(asia_p['entry_dt']).dt.normalize().dt.date))
    gaps_days = [float((pd.Timestamp(b) - pd.Timestamp(a)).days) for a, b in zip(asia_entry_dates[:-1], asia_entry_dates[1:])]
    monthly = asia_p.assign(month=pd.to_datetime(asia_p['entry_dt']).dt.strftime('%Y-%m')).groupby('month').size().to_dict()
    activity = {'asia_entries': int(len(asia_int)), 'asia_independent_dates': len(asia_entry_dates),
                'asia_holding_minutes_total': float(sum(asia_hold)), 'asia_holding_minutes_median': float(np.median(asia_hold)) if asia_hold else 0.0,
                'mnq_holding_minutes_total': float(sum(mnq_hold)), 'mnq_holding_minutes_median': float(np.median(mnq_hold)) if mnq_hold else 0.0,
                'overlap_minutes': float(ov_min), 'asia_trades_by_month': {str(k): int(v) for k, v in monthly.items()},
                'median_gap_days': float(np.median(gaps_days)) if gaps_days else None, 'max_gap_days': float(max(gaps_days)) if gaps_days else None,
                'mnq_entries': int(len(me)), 'mnq_independent_dates': int(len(set(me.dt.dt.normalize().dt.date)))}
    protection = {'M_signals': int(len(ms)), 'P_MNQ_signals': int(len(ps)), 'signal_times_100pct': sig_same,
                  'M_entries': int(len(me)), 'P_MNQ_entries': int(len(pe)), 'entry_times_100pct': entry_same,
                  'mnq_asia_overlap_pairs': overlaps, 'asia_cross_day_residual': cross_day,
                  'squeezed_mnq_entries': int(len(me) - len(pe)),
                  'pass': bool(sig_same and entry_same and overlaps == 0 and cross_day == 0 and len(me)==len(pe))}
    # net contribution
    per_mkt = asia_p.groupby('market').net.sum().to_dict()
    by_year = asia_p.assign(year=asia_p.exit_dt.dt.year).groupby('year').net.sum().to_dict()
    best_trade = float(asia_p.net.max()) if len(asia_p) else 0.0
    best_year = max(by_year.items(), key=lambda kv: kv[1]) if by_year else ('',0.0)
    post22 = float(asia_p[asia_p.exit_dt.dt.year >= 2023].net.sum())
    net_gate = {'asia_net': asia_net, 'per_market': per_mkt, 'by_year': {str(k):float(v) for k,v in by_year.items()},
                'positive_markets': int(sum(1 for v in per_mkt.values() if v > 0)),
                'asia_net_ex_best_trade': asia_net - best_trade,
                'best_trade': best_trade, 'best_year': [int(best_year[0]), float(best_year[1])],
                'asia_net_ex_best_year': asia_net - best_year[1],
                'asia_net_after_2022': post22,
                'research_PminusM_pp': seg_metrics['research']['P_minus_M_return_pp'],
                'review_PminusM_pp': seg_metrics['review']['P_minus_M_return_pp'],
                'research_Asia_net': seg_metrics['research']['Asia_net'], 'review_Asia_net': seg_metrics['review']['Asia_net'],
                'pass': bool(asia_net > 0 and seg_metrics['research']['P_minus_M_return_pp'] > 0 and seg_metrics['review']['P_minus_M_return_pp'] > 0 and sum(1 for v in per_mkt.values() if v > 0) >= 2 and (asia_net - best_trade) > 0 and (asia_net - best_year[1]) > 0 and post22 > 0)}
    # risk/return
    rr = {'M': m, 'P': p, 'cagr_diff_pp': p['cagr_pct'] - m['cagr_pct'], 'sharpe_diff': p['sharpe'] - m['sharpe'],
          'dd_diff_pp': p['max_dd_pct'] - m['max_dd_pct'],
          'yearly': {str(int(r['year'])): {'M': float(r['return_pct']), 'P': float(pd.DataFrame(yr['P']).set_index('year').loc[r['year'],'return_pct'])} for _, r in pd.DataFrame(yr['M']).iterrows()}}
    beat = sum(1 for y in ['2022','2023','2024','2025'] if rr['yearly'].get(y,{}).get('P',-99) > rr['yearly'].get(y,{}).get('M',-99))
    rr['years_beat_2022_2025'] = beat
    rr['pass'] = bool(rr['cagr_diff_pp'] >= 1.0 and rr['sharpe_diff'] >= 0.05 and rr['dd_diff_pp'] <= 2.0 and beat >= 3)
    # stress
    stress = {}
    def _prot(n):
        r = runs[n]; rf = r['fills'].copy(); rf['dt'] = pd.to_datetime(rf['dt'])
        ms2 = r['signals'][r['signals'].action == 'ARMED'].sort_values('when') if len(r['signals']) else pd.DataFrame()
        me2 = rf[rf.purpose == 'ENTRY'].sort_values('dt') if len(rf) else pd.DataFrame()
        sig_ok = bool(len(ms2) == len(ms) and (ms2.when.values == ms.when.values).all())
        ent_ok = bool(len(me2) == len(me) and (me2.dt.values == me.dt.values).all())
        def iv(f):
            out = []
            for tid, g in f.groupby('trade_id'):
                ent = g[g.purpose.isin(['ENTRY','SHOCK_ENTRY'])]
                if len(ent): out.append((str(g.market.iloc[0]), ent.dt.min(), g.dt.max()))
            return out
        mi2 = [x for x in iv(rf) if x[0]=='MNQ']; ai2 = [x for x in iv(rf) if x[0]!='MNQ']
        ov = sum(1 for x in mi2 for y in ai2 if min(x[2], y[2]) > max(x[1], y[1]))
        cross = sum(1 for x in ai2 if x[1].date() != x[2].date())
        return {'signals_100pct': sig_ok, 'entries_100pct': ent_ok, 'mnq_asia_overlap_pairs': ov,
                'asia_cross_day_residual': cross, 'squeezed_mnq_entries': int(len(me) - len(me2)),
                'pass': bool(sig_ok and ent_ok and ov == 0 and cross == 0 and len(me2) == len(me))}
    for n in ['P', 'P_COST2','P_DELAY15','P_MARGIN15','P_NO_OSE','P_NO_MHI','P_NO_CN','P_JOINT','P_OSE','P_MHI','P_CN']:
        if n not in runs: continue
        r = runs[n]; l = led[n]; a = l[l.purpose == 'SHOCK']
        stress[n] = {'ending_equity': float(r['daily'].iloc[-1]), 'asia_net': float(a.net.sum()),
                     'P_minus_M_ending': float(r['daily'].iloc[-1] - M['daily'].iloc[-1]),
                     'asia_trades': int(len(a)), 'protection': _prot(n)}
    stress['pass'] = bool(all(v['asia_net'] > 0 and v['P_minus_M_ending'] > 0 and v['protection']['pass']
                              for k,v in stress.items() if k not in ('pass','P')))
    # bootstrap
    a = P['daily'].pct_change().dropna(); b = M['daily'].pct_change().dropna(); j = pd.concat([a,b],axis=1).dropna(); j.columns=['P','M']
    span_days_full = float((P['daily'].index[-1] - P['daily'].index[0]).days)
    boot = {f'{blk}': cbb_ci(j.P, j.M, blk, span_days=span_days_full) for blk in [5,20,60]}
    boot['pass_main'] = bool(boot['20']['mean_diff_lower5'] > 0)
    boot['pass'] = boot['pass_main']
    # single-market significance (3 arms, one-sided bootstrap p, Holm)
    single = {}
    for n in ['P_OSE','P_MHI','P_CN']:
        if n not in runs: continue
        aa = runs[n]['daily'].pct_change().dropna(); bb = M['daily'].pct_change().dropna(); jj = pd.concat([aa,bb],axis=1).dropna(); jj.columns=['P','M']
        bst = cbb_ci(jj.P, jj.M, 20, span_days=span_days_full)
        p_ = centered_bootstrap_p(jj.P - jj.M, block=20, reps=10000, seed=20261215)
        single[n] = {'mean_diff_lower5': bst['mean_diff_lower5'], 'mean_diff_upper95': bst['mean_diff_upper95'],
                     'p_one_sided_centered': p_, 'p_one_sided': p_, 'reps': 10000, 'block': 20,
                     'pass': bool(bst['mean_diff_lower5']>0)}
    names = list(single.keys()); pv = [single[k]['p_one_sided_centered'] for k in names]
    rej = holm_stepdown(pv, alpha=0.05)
    for k, rj in zip(names, rej): single[k]['holm_reject_0.05'] = bool(rj)
    single['method'] = {'test': 'centered circular block bootstrap, 10000 reps, block 20, seed 20261215; one-sided; Holm step-down alpha 0.05', 'reps': 10000, 'block': 20, 'seed': 20261215}
    # overall
    gates = {'expansion': expansion, 'protection': protection, 'net': net_gate, 'risk_return': rr,
             'stress': stress, 'uncertainty': boot, 'single_arms': single}
    allpass = all([expansion['pass_20pct'] and expansion['pass_50'] and expansion['pass_review15'], protection['pass'],
                   net_gate['pass'], rr['pass'], stress['pass'], boot['pass_main']])
    out = {'metrics': met, 'ledger': {n: float(v.net.sum()) if len(v) else 0.0 for n,v in led.items()},
           'activity': activity, 'recon': recon, 'segments': seg_metrics, 'gates': gates, 'all_pass': bool(allpass),
           'yearly': {n: yr[n].to_dict('records') for n in ['M','P']}}
    (C.CACHE / 'results' / 'analysis.json').write_text(json.dumps(out, indent=2, default=str) + '\n')
    print(json.dumps({'all_pass': out['all_pass'], 'recon': recon, 'segments': seg_metrics,
                      'gates': {k: (v.get('pass') if isinstance(v,dict) else None) for k,v in gates.items()},
                      'activity': activity, 'expansion': expansion, 'protection': protection, 'net': net_gate, 'rr': rr, 'stress': stress, 'boot': {k:v for k,v in boot.items() if k!='pass_main'}, 'single': single}, indent=2, default=str))

if __name__ == '__main__':
    main()
