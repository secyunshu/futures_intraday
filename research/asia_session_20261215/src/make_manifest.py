#!/usr/bin/env python3
"""Write the frozen manifest (plan/R8/data/source hashes + output list)."""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

def sha(p):
    h = hashlib.sha256(); h.update(Path(p).read_bytes()); return h.hexdigest()

def main():
    files = {
        'PLAN_FINAL.md': C.RESEARCH/'PLAN_FINAL.md',
        'R8_HALF_FAIL_trades.csv': C.R8/'HALF_FAIL_trades.csv',
        'R8_HALF_FAIL_daily.csv': C.R8/'HALF_FAIL_daily.csv',
        'feed_MNQ_MHI_CN_OSE_sources': C.PREP/'feed_MNQ.csv',
        'raw_OSE': C.RAW15['OSE'], 'raw_MHI': C.RAW15['MHI'], 'raw_CN': C.RAW15['CN'],
        'USDJPY_day': C.FX_DAY,
        'shock_schedule': C.CACHE/'data/shock_schedule.csv',
        'engine.py': C.RESEARCH/'src/engine.py',
        'shock_schedule.py': C.RESEARCH/'src/shock_schedule.py',
        'analyze.py': C.RESEARCH/'src/analyze.py',
        'diagnostics.py': C.RESEARCH/'src/diagnostics.py',
        'verify.py': C.RESEARCH/'src/verify.py',
        'a_baseline_audit': C.CACHE/'baseline/audit.json',
        'analysis.json': C.CACHE/'results/analysis.json',
        'diagnostics.json': C.CACHE/'results/diagnostics.json',
        'verification.json': C.CACHE/'results/verification.json',
    }
    man = {'plan_sha256': sha(C.RESEARCH/'PLAN_FINAL.md'), 'plan_expected': 'e982675cce0a5ae3b87c7da7cfb106ee761aa78f4140ead293914f6915c6ab73',
           'files': {k: {'path': str(v), 'sha256': sha(v) if v.exists() else None, 'bytes': v.stat().st_size if v.exists() else None} for k,v in files.items()},
           'outputs': sorted(str(p.relative_to(C.CACHE/'results')) for p in (C.CACHE/'results').glob('*') if p.is_file())}
    man['plan_ok'] = man['plan_sha256'] == man['plan_expected']
    (C.CACHE/'results').mkdir(parents=True, exist_ok=True)
    (C.CACHE/'results/manifest.json').write_text(json.dumps(man, indent=2)+'\n')
    (C.RESULTS/'manifest.json').write_bytes((C.CACHE/'results/manifest.json').read_bytes())
    print(json.dumps({'plan_ok': man['plan_ok'], 'files': len(man['files']), 'outputs': len(man['outputs'])}, indent=2))

if __name__ == '__main__':
    main()
