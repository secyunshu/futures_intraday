#!/usr/bin/env python3
"""Recover daily equity series from saved 15m marks for existing runs (16:00 ET close + 50k anchor)."""
from __future__ import annotations
import json, sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C
for d in sorted((C.CACHE / 'runs').iterdir()):
    if not d.is_dir(): continue
    p = d / 'marks.csv'
    if not p.exists(): continue
    m = pd.read_csv(p, parse_dates=['dt'])
    close = m[m.dt.dt.strftime('%H:%M') == '16:00'].copy()
    close = close[(close.dt >= '2022-01-03') & (close.dt <= '2026-12-10')]
    s = pd.Series(close.value.values, index=pd.DatetimeIndex(close.dt.dt.normalize()))
    s = pd.concat([pd.Series([C.CASH], index=[pd.Timestamp('2021-12-31')]), s])
    s.name = 'equity'
    s.to_csv(d / 'daily.csv')
    summ = json.loads((d / 'summary.json').read_text())
    print(d.name, 'recovered', len(s), 'end', float(s.iloc[-1]), 'summary', summ['ending_equity'], 'diff', float(s.iloc[-1])-summ['ending_equity'])
