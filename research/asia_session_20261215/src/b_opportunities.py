#!/usr/bin/env python3
"""B. Opportunity counts only; no P&L/account filter (round-14 rework).

valid_signal = cash calendar allowed + 4 positive-volume aligned obs + q>0 + |r|>q.
It does NOT depend on the exit bar.  entry_available = positive-volume aligned wait+entry;
exit_available = positive-volume aligned exit bar (missing exits are delayed by the engine,
never used to drop signals/orders).  Upper bound uses every valid signal date.
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import pandas as pd, numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

def main():
    (C.CACHE / 'results').mkdir(parents=True, exist_ok=True)
    d = pd.read_csv(C.CACHE / 'data/shock_schedule.csv', parse_dates=['ldate','signal_end_et','entry_end_et','exit_end_et'])
    d['year'] = d.ldate.dt.year
    # normalize booleans from CSV
    for c in ['allowed','cash_session','halfday','roll','obs_ok','signal_ok','entry_available','exit_available','trade_ok']:
        if c in d: d[c] = d[c].astype(bool)
    rows = []
    for m in ['OSE','MHI','CN']:
        x = d[d.market == m]
        for y in range(2021, 2027):
            yy = x[x.year == y]
            rows.append({'market': m, 'year': y,
                         'calendar_sessions': int(len(yy)),
                         'allowed_sessions': int(yy.allowed.sum()),
                         'cash_holidays': int((~yy.cash_session).sum()),
                         'announced_halfdays': int(yy.halfday.sum()),
                         'roll_excluded': int(yy.roll.sum()),
                         'obs_ok': int(yy.obs_ok.sum()),
                         'valid_signals': int(yy.signal_ok.sum()),
                         'entry_available_signals': int(yy.entry_available.sum()),
                         'exit_available_signals': int(yy.exit_available.sum()),
                         'blocked_not_allowed': int((~yy.allowed).sum())})
    bm = pd.DataFrame(rows)
    bm.to_csv(C.CACHE / 'results' / 'opportunities_by_market_year.csv', index=False)
    sig = d[d.signal_ok].copy()
    u = sig.groupby('bj_date').agg(markets=('market', lambda x: ','.join(sorted(set(x)))), n=('market','size')).reset_index()
    u['year'] = pd.to_datetime(u.bj_date).dt.year
    u.to_csv(C.CACHE / 'results' / 'opportunities_union_dates.csv', index=False)
    by_year = u.groupby('year').size().to_dict()
    mfile = C.CACHE / 'runs' / 'M' / 'fills.csv'
    m_entries = None; threshold = None
    if mfile.exists():
        mf = pd.read_csv(mfile, parse_dates=['dt'])
        m_entries = int((mf.purpose == 'ENTRY').sum())
        threshold = float(np.ceil(0.20 * m_entries))
    out = {'by_market_year': rows, 'union_valid_dates_full': int(len(u)),
           'union_valid_dates_by_year': {str(k): int(v) for k, v in by_year.items()},
           'm_entries': m_entries, 'min_asia_trades_20pct': threshold,
           'upper_bound_full': int(len(u)), 'upper_bound_review_2025_2026': int(u[u.year >= 2025].shape[0]),
           'upper_bound_2022_2026': int(u[u.year >= 2022].shape[0]),
           'valid_signals': int(d.signal_ok.sum()), 'entry_available_signals': int(d.entry_available.sum()),
           'exit_available_signals': int(d.exit_available.sum()),
           'note': 'upper bound = every valid shock signal date (cash calendar + 4 positive-volume aligned obs + q>0 + |r|>q), ignoring exit-bar existence, MNQ flat, cash, sizing, one-per-day conflicts and account constraints; no MNQ flat mask used'}
    (C.CACHE / 'results' / 'opportunities_summary.json').write_text(json.dumps(out, indent=2) + '\n')
    print(json.dumps(out, indent=2))
    print(bm.to_string(index=False))

if __name__ == '__main__':
    main()
