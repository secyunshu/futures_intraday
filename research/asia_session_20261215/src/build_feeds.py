#!/usr/bin/env python3
"""Build the new study's feeds from old read-only caches; OSE feed from Futu 15m."""
from __future__ import annotations
import sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C

FEED_COLUMNS = ["open", "high", "low", "close", "volume", "lsig", "lstop", "regime", "bn",
                "brkL", "rawclose", "next_rth_ts", "exit_ts", "intraday_exit_ts", "sess_ts",
                "night_ts", "last_bn", "sess"]

def load_old_feed(m):
    d = pd.read_csv(C.PREP / f'feed_{m}.csv', parse_dates=['dt']).set_index('dt')
    for c in ['lsig','regime','bn','sess','last_bn']: d[c] = d[c].astype(int)
    for c in ['next_rth_ts','exit_ts','intraday_exit_ts','sess_ts','night_ts']: d[c] = d[c].astype('int64')
    return d

def build_ose_feed():
    d = pd.read_csv(C.RAW15['OSE'], parse_dates=['dt_et','dt_local'])
    d = d.sort_values('dt_et').drop_duplicates('dt_et').reset_index(drop=True)
    out = pd.DataFrame({'dt': d.dt_et})
    # old FEED_COLUMNS: prices are TICKS; OSE tick=5
    out['open'] = d.open / 5.0; out['high'] = d.high / 5.0; out['low'] = d.low / 5.0; out['close'] = d.close / 5.0
    out['volume'] = d.volume
    out['lsig'] = 0; out['lstop'] = 0.0; out['regime'] = 1; out['bn'] = -1; out['brkL'] = 0.0
    out['rawclose'] = d.close; out['next_rth_ts'] = 0; out['exit_ts'] = 0; out['intraday_exit_ts'] = 0
    out['sess_ts'] = 0; out['night_ts'] = 0; out['last_bn'] = -1; out['sess'] = 0
    return out.set_index('dt')[FEED_COLUMNS]

def build():
    feeds = {'MNQ': load_old_feed('MNQ'), 'MHI': load_old_feed('MHI'), 'CN': load_old_feed('CN')}
    feeds['OSE'] = build_ose_feed()
    # PIT FX map: date -> last USDJPY close with date <= that ET date
    fx = pd.read_csv(C.FX_DAY, parse_dates=['dt_local']).sort_values('dt_local')
    out = C.CACHE / 'data'; out.mkdir(parents=True, exist_ok=True)
    fx_map = {pd.Timestamp(d).normalize(): float(c) for d, c in zip(fx.dt_local, fx.close)}
    pd.Series(fx_map).sort_index().to_csv(out / 'fx_usdjpy_pit.csv', header=['usdjpy'])
    # save per-market pickles/CSV small? use pickle for speed
    for m, d in feeds.items():
        d.to_pickle(out / f'feed_{m}.pkl')
    pd.DataFrame(fx_map.items(), columns=['date','usdjpy']).to_csv(out / 'fx_usdjpy_pit.csv', index=False)
    print({m: (len(d), str(d.index.min()), str(d.index.max())) for m,d in feeds.items()})
    return feeds

if __name__ == '__main__':
    build()
