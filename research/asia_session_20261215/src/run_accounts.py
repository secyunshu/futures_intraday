#!/usr/bin/env python3
"""C/D native accounts and stress arms; saves small outputs under cache/runs/<name>."""
from __future__ import annotations
import json, sys, time
from pathlib import Path
import pandas as pd, numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C, engine as E

def load():
    feeds = {m: pd.read_pickle(C.CACHE / 'data' / f'feed_{m}.pkl') for m in ['MNQ','MHI','CN','OSE']}
    shock = pd.read_csv(C.CACHE / 'data/shock_schedule.csv')
    fx = pd.read_csv(C.CACHE / 'data/fx_usdjpy_pit.csv', parse_dates=['date'])
    fx_map = {pd.Timestamp(d).normalize(): float(v) for d, v in zip(fx.date, fx.usdjpy)}
    return feeds, shock, fx_map

def specs():
    base = dict(start_date='2022-01-03', end_date='2026-12-10')
    out = []
    out.append(E.ArmSpec('M', ['MNQ'], **base))
    out.append(E.ArmSpec('P', ['MNQ','OSE','MHI','CN'], shock_mode=True, shock_markets=['OSE','MHI','CN'],
                         requires_mnq_flat=True, **base))
    for m in ['OSE','MHI','CN']:
        out.append(E.ArmSpec(f'A_{m}', [m], shock_mode=True, shock_markets=[m], requires_mnq_flat=False, **base))
    for m in ['OSE','MHI','CN']:
        out.append(E.ArmSpec(f'P_{m}', ['MNQ',m], shock_mode=True, shock_markets=[m], requires_mnq_flat=True, **base))
    out.append(E.ArmSpec('M_NOHALF', ['MNQ'], half_fail=False, **base))
    out.append(E.ArmSpec('P_NOASIA', ['MNQ','OSE','MHI','CN'], shock_mode=True, shock_markets=[],
                         requires_mnq_flat=True, **base))
    # stress arms: Asia-only costs, delay, margin, removals, joint
    out.append(E.ArmSpec('P_COST2', ['MNQ','OSE','MHI','CN'], shock_mode=True,
                         shock_markets=['OSE','MHI','CN'], requires_mnq_flat=True,
                         asia_commission_mult=2.0, asia_extra_slip_ticks=1.0, **base))
    out.append(E.ArmSpec('P_DELAY15', ['MNQ','OSE','MHI','CN'], shock_mode=True,
                         shock_markets=['OSE','MHI','CN'], requires_mnq_flat=True,
                         asia_entry_delay_min=15, **base))
    out.append(E.ArmSpec('P_MARGIN15', ['MNQ','OSE','MHI','CN'], shock_mode=True,
                         shock_markets=['OSE','MHI','CN'], requires_mnq_flat=True,
                         asia_margin_mult=1.5, **base))
    for m in ['OSE','MHI','CN']:
        out.append(E.ArmSpec(f'P_NO_{m}', ['MNQ'] + [x for x in ['OSE','MHI','CN'] if x != m],
                             shock_mode=True, shock_markets=[x for x in ['OSE','MHI','CN'] if x != m],
                             requires_mnq_flat=True, **base))
    out.append(E.ArmSpec('P_JOINT', ['MNQ','OSE','MHI','CN'], shock_mode=True,
                         shock_markets=['OSE','MHI','CN'], requires_mnq_flat=True,
                         asia_commission_mult=2.0, asia_extra_slip_ticks=1.0,
                         asia_entry_delay_min=15, asia_margin_mult=1.5, **base))
    return out

def save(name, res):
    out = C.CACHE / 'runs' / name; out.mkdir(parents=True, exist_ok=True)
    for k in ['daily','fills','signals','shock_signals','shock_notes','marks']:
        v = res.get(k)
        if isinstance(v, pd.DataFrame):
            v.to_csv(out / f'{k}.csv', index=False)
        elif isinstance(v, pd.Series):
            v.to_csv(out / f'{k}.csv')
    (out / 'missing_daily.json').write_text(json.dumps(res.get('missing_daily', [])))
    summ = {'name': name, 'ending_equity': float(res['daily'].iloc[-1]), 'days': int(len(res['daily'])),
            'fills': int(len(res['fills'])), 'trades': int(len(res['trade_meta'])),
            'shock_signals': res['shock_signals'].action.value_counts().to_dict() if len(res['shock_signals']) else {},
            'shock_notes': res['shock_notes'].note.value_counts().to_dict() if len(res['shock_notes']) else {},
            'signal_actions': res['signals'].action.value_counts().to_dict() if len(res['signals']) else {}}
    (out / 'summary.json').write_text(json.dumps(summ, indent=2) + '\n')
    return summ

if __name__ == '__main__':
    feeds, shock, fx_map = load()
    only = sys.argv[1:] if len(sys.argv) > 1 else None
    for spec in specs():
        if only and spec.name not in only: continue
        t = time.time()
        res = E.run_arm(spec, feeds, shock_schedule=shock, fx_map=fx_map)
        summ = save(spec.name, res)
        print(f"[{spec.name}] end={summ['ending_equity']:.2f} trades={summ['trades']} fills={summ['fills']} "
              f"shock={summ['shock_signals'].get('SHOCK_ARMED',0)} {time.time()-t:.1f}s", flush=True)
