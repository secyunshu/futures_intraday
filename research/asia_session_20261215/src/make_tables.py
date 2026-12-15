#!/usr/bin/env python3
"""Small repo-facing summary tables (full runs remain in cache/runs)."""
from __future__ import annotations
import json, sys
from pathlib import Path
import pandas as pd, numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

def main():
    out = C.RESULTS; out.mkdir(parents=True, exist_ok=True)
    a = json.loads((C.CACHE/'results/analysis.json').read_text())
    rows = []
    for n in ['M','P','A_OSE','A_MHI','A_CN','P_OSE','P_MHI','P_CN','M_NOHALF','P_NOASIA','P_COST2','P_DELAY15','P_MARGIN15','P_NO_OSE','P_NO_MHI','P_NO_CN','P_JOINT']:
        sp = C.CACHE/'runs'/n/'summary.json'
        if not sp.exists(): continue
        s = json.loads(sp.read_text()); m = a['metrics'].get(n, {})
        rows.append({'arm': n, 'ending_equity': s['ending_equity'], 'total_return_pct': (s['ending_equity']/C.CASH-1)*100,
                     'fills': s['fills'], 'trades': s['trades'], 'shock_entries': s['shock_signals'].get('SHOCK_ARMED',0),
                     'ledger_net': a['ledger'].get(n, np.nan)})
    pd.DataFrame(rows).to_csv(out/'summary.csv', index=False)
    # M/P yearly
    yr = []
    for n in ['M','P']:
        for r in a['yearly'][n]:
            r = dict(r); r['arm'] = n; yr.append(r)
    pd.DataFrame(yr).to_csv(out/'yearly.csv', index=False)
    # gates flat table
    g = a['gates']; gs = []
    for k in ['expansion','protection','net','risk_return','stress','uncertainty']:
        v = g[k]; gs.append({'gate': k, 'pass': bool(v.get('pass')), 'detail': json.dumps({kk:vv for kk,vv in v.items() if kk not in ('pass','yearly')}, default=str)})
    pd.DataFrame(gs).to_csv(out/'gates.csv', index=False)
    # stress table
    st = []
    for k,v in g['stress'].items():
        if k == 'pass': continue
        st.append({'arm': k, **v})
    pd.DataFrame(st).to_csv(out/'stress.csv', index=False)
    # copy opportunity tables small
    for f in ['opportunities_by_market_year.csv','opportunities_union_dates.csv','opportunities_summary.json','ledger_M.csv','ledger_P.csv']:
        p = C.CACHE/'results'/f
        if p.exists(): (out/f).write_bytes(p.read_bytes())
    print('wrote', out)

if __name__ == '__main__':
    main()
