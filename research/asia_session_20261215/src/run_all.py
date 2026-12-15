#!/usr/bin/env python3
"""Full reproducible rerun (A -> B -> C -> D -> E verify); run from project root.
Order: baseline A; opportunity counts B; native accounts C; D analysis; independent verify.
"""
from __future__ import annotations
import subprocess, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
PY = sys.executable
steps = [
    ('build_feeds', [PY, str(HERE/'build_feeds.py')]),
    ('shock_schedule', [PY, str(HERE/'shock_schedule.py')]),
    ('A_baseline', [PY, str(HERE/'a_baseline.py')]),
    ('B_opportunities_upper', [PY, str(HERE/'b_opportunities.py')]),
    ('C_native_accounts', [PY, str(HERE/'run_accounts.py')]),
    ('B_opportunities_counts_with_M', [PY, str(HERE/'b_opportunities.py')]),
    ('D_analysis', [PY, str(HERE/'analyze.py')]),
    ('D_diagnostics', [PY, str(HERE/'diagnostics.py')]),
    ('tables', [PY, str(HERE/'make_tables.py')]),
    ('E_independent_verify', [PY, str(HERE/'verify.py')]),
    ('manifest', [PY, str(HERE/'make_manifest.py')]),
]
for name, cmd in steps:
    print(f'=== {name} ===', flush=True)
    r = subprocess.run(cmd, cwd=str(HERE.parents[3]))
    if r.returncode != 0:
        print(f'FAILED: {name} rc={r.returncode}', flush=True); raise SystemExit(r.returncode)
print('ALL DONE', flush=True)
