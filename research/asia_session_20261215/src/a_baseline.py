#!/usr/bin/env python3
"""A. Native R8 HALF_FAIL baseline reproduction + trade/daily audit."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C, engine as E

def run():
    feeds = {m: pd.read_pickle(C.CACHE / 'data' / f'feed_{m}.pkl') for m in ['MNQ']}
    spec = E.ArmSpec('A_BASELINE_R8', ['MNQ'], start_date='2020-04-27', end_date='2026-12-10')
    res = E.run_arm(spec, feeds)
    out = C.CACHE / 'baseline'; out.mkdir(parents=True, exist_ok=True)
    res['daily'].to_csv(out / 'daily.csv')
    res['fills'].to_csv(out / 'fills.csv', index=False)
    res['signals'].to_csv(out / 'signals.csv', index=False)
    res['notes'].to_csv(out / 'notes.csv', index=False)
    return res

def audit(res):
    r8 = pd.read_csv(C.R8 / 'HALF_FAIL_trades.csv', parse_dates=['signal_dt','entry_dt','exit_dt'])
    rd = pd.read_csv(C.R8 / 'HALF_FAIL_daily.csv', parse_dates=['dt']).set_index('dt').iloc[:,0]
    f = res['fills'].copy(); f['dt'] = pd.to_datetime(f['dt']); sig = res['signals']
    daily = res['daily']
    new_daily = daily[daily.index >= pd.Timestamp('2020-04-24')]
    j = pd.concat([new_daily.rename('new'), rd.rename('r8')], axis=1).dropna()
    daily_max = float((j.new - j.r8).abs().max())
    armed = sig[sig.action == 'ARMED'].sort_values('when').reset_index(drop=True)
    r8s = r8.sort_values(['signal_dt','exit_dt']).drop_duplicates('signal_dt').sort_values('signal_dt').reset_index(drop=True)
    ent = f[f.purpose == 'ENTRY'].sort_values('trade_id').reset_index(drop=True)
    ent_qty_ok = bool((ent.qty.values == r8s.orig_qty.values).all())
    sig_ok = bool(len(armed) == 600 and (armed.when.values == r8s.signal_dt.values).all())
    entry_ok = bool((ent.dt.values == r8s.entry_dt.values).all() and np.abs(ent.price_points.values - r8s.entry.values).max() < 1e-9 and ent_qty_ok)
    # exits: map old trade ids 1..600 in ARMED order
    exit_rows = 0; exit_bad = 0; max_px = 0.0
    for i, sd in enumerate(r8s.signal_dt):
        tid = i + 1
        old = f[(f.trade_id == tid) & (f.purpose != 'ENTRY')].copy()
        new = r8[r8.signal_dt == sd].copy()
        exit_rows += len(old)
        if len(old) != len(new):
            exit_bad += 1; continue
        old = old.sort_values(['dt','price_points','qty']).reset_index(drop=True)
        new = new.sort_values(['exit_dt','exit','exit_qty']).reset_index(drop=True)
        for k in range(len(old)):
            if old.dt.iloc[k] != new.exit_dt.iloc[k] or old.qty.iloc[k] != new.exit_qty.iloc[k]:
                exit_bad += 1
            max_px = max(max_px, abs(float(old.price_points.iloc[k]) - float(new.exit.iloc[k])))
            if abs(float(old.price_points.iloc[k]) - float(new.exit.iloc[k])) > 1e-9:
                exit_bad += 1
    a = dict(entries=int(len(ent)), signals=int(len(armed)), exit_rows=int(exit_rows), r8_rows=int(len(r8)),
             ending_equity=float(daily.iloc[-1]), target_equity=466610.86,
             ending_diff_to_target=float(abs(daily.iloc[-1] - 466610.86)),
             daily_max_abs_diff=daily_max, daily_n=int(len(j)),
             signal_dt_exact=sig_ok, entry_dt_price_origqty_exact=entry_ok,
             exits_rows_match=bool(exit_rows == len(r8)), exits_bad=int(exit_bad), exit_max_px_diff=float(max_px))
    a['pass'] = bool(a['entries'] == 600 and a['exit_rows'] == 849 and a['r8_rows'] == 849
                     and abs(a['ending_equity'] - 466610.86) <= 0.01
                     and a['daily_max_abs_diff'] <= 0.01 and sig_ok and entry_ok
                     and a['exits_bad'] == 0 and a['exits_rows_match'])
    return a

if __name__ == '__main__':
    res = run(); a = audit(res)
    (C.CACHE / 'baseline' / 'audit.json').write_text(json.dumps(a, indent=2) + '\n')
    print(json.dumps(a, indent=2))
    if not a['pass']: raise SystemExit(1)
