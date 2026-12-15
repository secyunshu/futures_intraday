#!/usr/bin/env python3
"""Plan section-3 diagnostics (non-final): wait/hold, direction, long/short, costs,
breakeven, occupied signals, fixed long/short 1-lot, monthly, exposure drift, funnel.
Writes small tables to cache/results and results/; never feeds the D gate."""
from __future__ import annotations
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

START = pd.Timestamp('2022-01-03 00:00:00')

def _fx_map():
    fx = pd.read_csv(C.CACHE / 'data/fx_usdjpy_pit.csv', parse_dates=['date'])
    return {pd.Timestamp(d).normalize(): float(v) for d, v in zip(fx.date, fx.usdjpy)}, sorted({pd.Timestamp(d).normalize() for d in fx.date})

def _pv(market, entry_dt, fx_map, fx_dates):
    if market == 'OSE':
        d = pd.Timestamp(entry_dt).normalize(); prior = [z for z in fx_dates if z <= d]
        fx = float(fx_map[max(prior)]) if prior else 150.0
        return 100.0 / fx, fx
    if market == 'MHI': return 10.0 / C.HKD_USD, C.HKD_USD
    if market == 'CN': return 1.0, 1.0
    return 2.0, 1.0

def per_trade_diagnostics(sched, point_values, fills=None, fx_map=None, fx_dates=None):
    """Known-input friendly: open-to-open wait/hold, fixed long/short 1 lot.

    point_values: dict market -> USD per point (for OSE caller supplies entry-date pv or a callable via fills).
    If fills is None, uses sched entry_open/exit_open only (test path).
    """
    rows = []
    s = sched.copy().sort_values(['entry_end_et', 'market']).reset_index(drop=True)
    for _, r in s.iterrows():
        mkt = str(r['market']); side = int(r['side'])
        pv = float(point_values[mkt]) if not callable(point_values.get(mkt)) else float(point_values[mkt](r))
        so = float(r['signal_close']); wc = float(r['wait_close']); eo = float(r['entry_open']); xo = float(r['exit_open'])
        wait_ret = eo / so - 1.0 if so != 0 else np.nan
        hold_ret = xo / eo - 1.0 if eo != 0 else np.nan
        rows.append({
            'trade_id': int(r['trade_id']) if 'trade_id' in r and pd.notna(r['trade_id']) else -1,
            'market': mkt, 'ldate': pd.Timestamp(r['ldate']), 'side': side,
            'direction': 'long' if side > 0 else 'short',
            'entry_end_et': pd.Timestamp(r['entry_end_et']), 'exit_end_et': pd.Timestamp(r['exit_end_et']),
            'signal_close': so, 'wait_close': wc, 'entry_open': eo, 'exit_open': xo,
            'wait_ret': wait_ret, 'hold_ret': hold_ret,
            'wait_ret_dir': side * wait_ret, 'hold_ret_dir': side * hold_ret,
            'fixed_long_1lot_usd': (xo - eo) * pv,
            'fixed_short_1lot_usd': (eo - xo) * pv,
            'fixed_long_1lot_net_usd': (xo - eo) * pv - 2 * 3.0 - 2 * pv * 1.0,  # $3/side + 1 tick/side (diagnostic)
            'fixed_short_1lot_net_usd': (eo - xo) * pv - 2 * 3.0 - 2 * pv * 1.0,
        })
    out = pd.DataFrame(rows)
    if fills is not None:
        f = fills.copy(); f['dt'] = pd.to_datetime(f['dt'])
        ent = f[f.purpose == 'SHOCK_ENTRY'].set_index('trade_id')
        ext = f[f.purpose == 'SHOCK_EXIT'].set_index('trade_id')
        extra = []
        for _, r in out.iterrows():
            # match by market + entry target bar end (fills dt is the bar end label)
            cand = ent[(ent.market == r['market']) & (ent.dt == r['entry_end_et'])]
            if len(cand) == 0:
                extra.append({}); continue
            tid = cand.index[0]; e = ent.loc[tid]; x = ext.loc[tid] if tid in ext.index else None
            if x is None: extra.append({}); continue
            pv = float(point_values[r['market']](r)) if callable(point_values.get(r['market'])) else float(point_values[r['market']])
            qty = int(e.qty); side = int(r['side'])
            ep = float(e.price_points); xp = float(x.price_points)
            comm = float(e.comm) + float(x.comm)
            exslip = float(e.get('extra_slip_usd', 0.0) or 0.0) + float(x.get('extra_slip_usd', 0.0) or 0.0)
            gross_open = side * (float(r['exit_open']) - float(r['entry_open'])) * pv * qty
            gross_eff = side * (xp - ep) * pv * qty
            slip = gross_open - gross_eff
            net = gross_eff - comm - exslip
            extra.append({'qty': qty, 'entry_fill': ep, 'exit_fill': xp, 'entry_dt': e['dt'], 'exit_dt': x['dt'],
                          'comm_usd': comm, 'extra_slip_usd': exslip, 'slip_usd': slip,
                          'gross_open_usd': gross_open, 'gross_eff_usd': gross_eff,
                          'net_usd': net, 'total_cost_usd': comm + exslip + slip,
                          'breakeven_side_usd': (gross_open / (2 * qty)) if qty > 0 else np.nan,
                          'fee_ratio': (comm + exslip + slip) / gross_open if gross_open > 0 else np.nan,
                          'entry_equity': float(e.get('entry_equity', np.nan)),
                          'entry_notional_pct': float(e.get('entry_notional_pct', np.nan)),
                          'entry_margin_pct': float(e.get('entry_margin_pct', np.nan)),
                          'entry_notional_dev_pp': float(e.get('entry_notional_dev_pp', np.nan)),
                          'entry_margin_dev_pp': float(e.get('entry_margin_dev_pp', np.nan)),
                          'entry_planned_price': float(e.get('entry_planned_price', np.nan))})
        ex = pd.DataFrame(extra)
        out = pd.concat([out.reset_index(drop=True), ex.reset_index(drop=True)], axis=1)
    return out

def _read_run(n):
    d = C.CACHE / 'runs' / n
    out = {}
    for k in ['fills', 'signals', 'shock_signals', 'shock_notes']:
        p = d / f'{k}.csv'
        if p.exists() and p.stat().st_size:
            try: out[k] = pd.read_csv(p)
            except pd.errors.EmptyDataError: out[k] = pd.DataFrame()
        else: out[k] = pd.DataFrame()
    for k in ['fills']:
        if len(out[k]): out[k]['dt'] = pd.to_datetime(out[k]['dt'])
    for k in ['signals', 'shock_signals', 'shock_notes']:
        if len(out[k]) and 'when' in out[k]: out[k]['when'] = pd.to_datetime(out[k]['when'])
    return out

def build_funnel():
    sched = pd.read_csv(C.CACHE / 'data/shock_schedule.csv', parse_dates=['ldate', 'signal_end_et'])
    for c in ['signal_ok', 'entry_available', 'exit_available', 'trade_ok']:
        if c in sched: sched[c] = sched[c].astype(bool)
    p = _read_run('P'); logs = p['shock_signals'].copy()
    if len(logs): logs['when'] = pd.to_datetime(logs['when'])
    sig = sched[sched.signal_ok].copy()
    pre = sig[sig.signal_end_et < START]
    acct = sig[sig.signal_end_et >= START]
    logged = logs[logs.when >= START] if len(logs) else logs
    entries = int((p['fills'].purpose == 'SHOCK_ENTRY').sum()) if len(p['fills']) else 0
    by_m = []
    for m in ['OSE', 'MHI', 'CN']:
        sm = sig[sig.market == m]; prem = sm[sm.signal_end_et < START]; am = sm[sm.signal_end_et >= START]
        lm = logged[logged.market == m] if len(logged) else logged
        by_m.append({'market': m, 'valid_signals': int(len(sm)), 'prestart': int(len(prem)),
                     'account_window_events': int(len(am)), 'account_window_logged': int(len(lm)),
                     'armed': int((lm.action == 'SHOCK_ARMED').sum()) if len(lm) else 0,
                     'entries': int((entries if m == 'ALL' else 0)),
                     'skip_busy': int((lm.action == 'SHOCK_SKIP_POSITION_BUSY').sum()) if len(lm) else 0,
                     'skip_simultaneous': int((lm.action == 'SHOCK_SKIP_SIMULTANEOUS').sum()) if len(lm) else 0,
                     'skip_date_used': int((lm.action == 'SHOCK_SKIP_DATE_USED').sum()) if len(lm) else 0,
                     'skip_no_entry': int((lm.action == 'SHOCK_SKIP_NO_ENTRY_BAR').sum()) if len(lm) else 0,
                     'skip_zero_vol_entry': int((lm.action == 'SHOCK_SKIP_ZERO_VOLUME_ENTRY').sum()) if len(lm) else 0})
    # per-market entries
    for x in by_m:
        x['entries'] = int((p['fills'].purpose == 'SHOCK_ENTRY').sum() and ((p['fills'].purpose == 'SHOCK_ENTRY') & (p['fills'].market == x['market'])).sum())
    out = {'valid_signals': int(len(sig)), 'signals_prestart': int(len(pre)), 'account_window_events': int(len(acct)),
           'account_window_logged': int(len(logged)), 'armed': int((logged.action == 'SHOCK_ARMED').sum()) if len(logged) else 0,
           'entries': entries,
           'skip_busy': int((logged.action == 'SHOCK_SKIP_POSITION_BUSY').sum()) if len(logged) else 0,
           'skip_simultaneous': int((logged.action == 'SHOCK_SKIP_SIMULTANEOUS').sum()) if len(logged) else 0,
           'skip_date_used': int((logged.action == 'SHOCK_SKIP_DATE_USED').sum()) if len(logged) else 0,
           'skip_no_entry': int((logged.action == 'SHOCK_SKIP_NO_ENTRY_BAR').sum()) if len(logged) else 0,
           'skip_zero_vol_entry': int((logged.action == 'SHOCK_SKIP_ZERO_VOLUME_ENTRY').sum()) if len(logged) else 0,
           'by_market': by_m}
    return out

def build_all():
    (C.CACHE / 'results').mkdir(parents=True, exist_ok=True)
    fx_map, fx_dates = _fx_map()
    sched = pd.read_csv(C.CACHE / 'data/shock_schedule.csv', parse_dates=['ldate','signal_end_et','entry_end_et','exit_end_et'])
    for c in ['signal_ok','entry_available','exit_available','trade_ok']:
        if c in sched: sched[c] = sched[c].astype(bool)
    p = _read_run('P'); m = _read_run('M'); fills = p['fills']
    # P trades matched to schedule (entry target == fill dt)
    used = set()
    trades = []
    if len(fills):
        ent = fills[fills.purpose == 'SHOCK_ENTRY'].sort_values('dt')
        ext = fills[fills.purpose == 'SHOCK_EXIT'].sort_values('dt')
        for tid, e in ent.set_index('trade_id').iterrows():
            x = ext[ext.trade_id == tid]
            if not len(x): continue
            x = x.iloc[0]
            rec = sched[(sched.market == e['market']) & (sched.entry_end_et == e['dt'])]
            if not len(rec): continue
            r = rec.iloc[0].copy(); r['side'] = int(r['side']); r['trade_id'] = int(tid)
            used.add(int(tid)); trades.append(r)
    tr = pd.DataFrame(trades)
    # point value callable per trade/date (OSE PIT fx)
    def pv_call(r):
        pv, _ = _pv(str(r['market']), r['entry_end_et'], fx_map, fx_dates); return pv
    pt = per_trade_diagnostics(tr, {mm: (lambda r, mm=mm: _pv(mm, r['entry_end_et'], fx_map, fx_dates)[0]) for mm in ['OSE','MHI','CN']},
                               fills=fills, fx_map=fx_map, fx_dates=fx_dates)
    pt.to_csv(C.CACHE / 'results' / 'diagnostics_trades.csv', index=False)
    # wait/hold by direction / market
    agg = []
    for keys, g in pt.groupby(['direction']):
        row = {'group': str(keys), 'n': int(len(g)),
               'wait_ret_mean': float(g.wait_ret.mean()), 'wait_ret_dir_mean': float(g.wait_ret_dir.mean()),
               'hold_ret_mean': float(g.hold_ret.mean()), 'hold_ret_dir_mean': float(g.hold_ret_dir.mean()),
               'gross_open_usd': float(g.gross_open_usd.sum()), 'gross_eff_usd': float(g.gross_eff_usd.sum()),
               'net_usd': float(g.net_usd.sum()), 'cost_usd': float(g.total_cost_usd.sum()),
               'breakeven_side_mean': float(g.breakeven_side_usd.mean()),
               'fee_ratio_mean': float(g.fee_ratio.mean()) if g.fee_ratio.notna().any() else np.nan,
               'win_rate': float((g.net_usd > 0).mean())}
        agg.append(row)
    for keys, g in pt.groupby(['market', 'direction']):
        row = {'group': '/'.join(keys), 'n': int(len(g)),
               'wait_ret_mean': float(g.wait_ret.mean()), 'wait_ret_dir_mean': float(g.wait_ret_dir.mean()),
               'hold_ret_mean': float(g.hold_ret.mean()), 'hold_ret_dir_mean': float(g.hold_ret_dir.mean()),
               'gross_open_usd': float(g.gross_open_usd.sum()), 'gross_eff_usd': float(g.gross_eff_usd.sum()),
               'net_usd': float(g.net_usd.sum()), 'cost_usd': float(g.total_cost_usd.sum()),
               'breakeven_side_mean': float(g.breakeven_side_usd.mean()),
               'fee_ratio_mean': float(g.fee_ratio.mean()) if g.fee_ratio.notna().any() else np.nan,
               'win_rate': float((g.net_usd > 0).mean())}
        agg.append(row)
    pd.DataFrame(agg).to_csv(C.CACHE / 'results' / 'diagnostics_wait_hold.csv', index=False)
    # combined long+short (P trades): gross before cost is slightly negative, NOT positive-gross-eaten
    combined = {'n': int(len(pt)),
                'gross_open_usd': float(pt.gross_open_usd.sum()),
                'gross_eff_usd': float(pt.gross_eff_usd.sum()),
                'net_usd': float(pt.net_usd.sum()),
                'cost_usd': float(pt.total_cost_usd.sum()),
                'wait_ret_mean': float(pt.wait_ret.mean()), 'wait_ret_dir_mean': float(pt.wait_ret_dir.mean()),
                'hold_ret_mean': float(pt.hold_ret.mean()), 'hold_ret_dir_mean': float(pt.hold_ret_dir.mean()),
                'breakeven_side_mean': float(pt.breakeven_side_usd.mean()),
                'fee_ratio_mean': float(pt.fee_ratio.mean()) if pt.fee_ratio.notna().any() else np.nan,
                'zero_fee_rerun': False,
                'note': 'fixed fills/lots; gross_open is slightly negative before all costs; not a zero-fee rerun; do not describe as positive gross eaten by costs'}
    # fixed long/short 1-lot for all entry-available events and for P trades
    ev = sched[sched.entry_available & sched.exit_available & sched.allowed].copy()
    ev = ev[ev.entry_end_et >= START]
    pt_all = per_trade_diagnostics(ev, {mm: (lambda r, mm=mm: _pv(mm, r['entry_end_et'], fx_map, fx_dates)[0]) for mm in ['OSE','MHI','CN']})
    pt_all.to_csv(C.CACHE / 'results' / 'diagnostics_all_events.csv', index=False)
    fs = []
    for label, g in [('all_entry_available', pt_all), ('P_trades', pt)]:
        for mkt, gg in g.groupby('market'):
            fs.append({'sample': label, 'market': mkt, 'n': int(len(gg)),
                       'fixed_long_1lot_gross': float(gg.fixed_long_1lot_usd.sum()),
                       'fixed_short_1lot_gross': float(gg.fixed_short_1lot_usd.sum()),
                       'fixed_long_1lot_net': float(gg.fixed_long_1lot_net_usd.sum()),
                       'fixed_short_1lot_net': float(gg.fixed_short_1lot_net_usd.sum()),
                       'actual_net': float(gg.net_usd.sum()) if 'net_usd' in gg else np.nan})
    pd.DataFrame(fs).to_csv(C.CACHE / 'results' / 'diagnostics_fixed_side.csv', index=False)
    # occupancy / skipped by MNQ-busy
    logs = p['shock_signals'].copy()
    occ = []
    if len(logs):
        logs['when'] = pd.to_datetime(logs['when'])
        x = logs[(logs.action == 'SHOCK_SKIP_POSITION_BUSY') & (logs.when >= START)].copy()
        x['year'] = x.when.dt.strftime('%Y-%m'); x['side'] = np.where(x.r > 0, -1, 1)
        x['direction'] = np.where(x.side > 0, 'long', 'short')
        for keys, g in x.groupby(['market', 'direction']):
            occ.append({'market': keys[0], 'direction': keys[1], 'n': int(len(g)), 'year_month': 'ALL'})
        for keys, g in x.groupby(['market', 'direction', 'year']):
            occ.append({'market': keys[0], 'direction': keys[1], 'n': int(len(g)), 'year_month': keys[2]})
    pd.DataFrame(occ).to_csv(C.CACHE / 'results' / 'diagnostics_occupancy.csv', index=False)
    # monthly counts by market
    mon = []
    if len(fills):
        e = fills[fills.purpose == 'SHOCK_ENTRY'].copy(); e['month'] = e.dt.dt.strftime('%Y-%m')
        for keys, g in e.groupby(['month', 'market']):
            mon.append({'month': keys[0], 'market': keys[1], 'n': int(len(g))})
    pd.DataFrame(mon).to_csv(C.CACHE / 'results' / 'diagnostics_monthly.csv', index=False)
    # exposure
    exp = pt[['trade_id','market','direction','entry_equity','entry_notional_pct','entry_margin_pct',
              'entry_notional_dev_pp','entry_margin_dev_pp','entry_planned_price','entry_fill']].copy() if len(pt) else pd.DataFrame()
    exp.to_csv(C.CACHE / 'results' / 'diagnostics_exposure.csv', index=False)
    exposure = {}
    if len(pt):
        exposure = {'n': int(len(pt)), 'equity_min': float(pt.entry_equity.min()), 'equity_max': float(pt.entry_equity.max()),
                    'notional_pct_mean': float(pt.entry_notional_pct.mean()), 'notional_pct_min': float(pt.entry_notional_pct.min()),
                    'notional_pct_max': float(pt.entry_notional_pct.max()),
                    'margin_pct_mean': float(pt.entry_margin_pct.mean()), 'margin_pct_min': float(pt.entry_margin_pct.min()),
                    'margin_pct_max': float(pt.entry_margin_pct.max()),
                    'notional_dev_pp_mean': float(pt.entry_notional_dev_pp.mean()),
                    'notional_dev_pp_min': float(pt.entry_notional_dev_pp.min()),
                    'margin_dev_pp_mean': float(pt.entry_margin_dev_pp.mean()),
                    'margin_dev_pp_min': float(pt.entry_margin_dev_pp.min()),
                    'entry_price_diff_mean': float((pt.entry_fill - pt.entry_planned_price).mean())}
    funnel = build_funnel()
    out = {'wait_hold': agg, 'wait_hold_combined': combined, 'fixed_side': fs, 'occupancy': occ, 'monthly': mon, 'funnel': funnel, 'exposure': exposure,
           'note': 'diagnostic only; not used in D gate; fixed long/short uses same entry/exit times, 1 lot, open-to-open, $3/side + 1 tick/side'}
    (C.CACHE / 'results' / 'diagnostics.json').write_text(json.dumps(out, indent=2, default=str) + '\n')
    for k in ['diagnostics_trades.csv','diagnostics_wait_hold.csv','diagnostics_fixed_side.csv','diagnostics_funnel.csv','diagnostics_occupancy.csv','diagnostics_monthly.csv','diagnostics_exposure.csv']:
        pth = C.CACHE / 'results' / k
        if pth.exists(): (C.RESULTS / k).write_bytes(pth.read_bytes())
    pd.DataFrame([funnel] + [{'market': x['market'], **{k:v for k,v in x.items() if k != 'market'}} for x in funnel['by_market']]).to_csv(C.CACHE / 'results' / 'diagnostics_funnel.csv', index=False)
    (C.RESULTS / 'diagnostics_funnel.csv').write_bytes((C.CACHE / 'results' / 'diagnostics_funnel.csv').read_bytes())
    print(json.dumps(out, indent=2, default=str))
    return out

if __name__ == '__main__':
    build_all()
