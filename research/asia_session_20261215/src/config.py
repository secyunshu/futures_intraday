"""Frozen constants for asia_session_20261215 (new study; old files read-only)."""
from pathlib import Path
TRADES = Path('/Users/yunshu/project/trades')
RESEARCH = TRADES / 'futures_intraday/research/asia_session_20261215'
CACHE = TRADES / '.research_cache/asia_session_20261215'
OLD = TRADES / '.research_cache/crossmarket_20261215'
NK = TRADES / '.research_cache/nikkei_20261215'
OLD_SRC = TRADES / 'futures_intraday/research/crossmarket_20261215/src'
R8 = TRADES / '.research_cache/mnq_r8_20261214/round1_20261214_r4'
PREP = OLD / 'prepared'
RESULTS = RESEARCH / 'results'
HKD_USD = 7.80
CASH = 50000.0
LEVERAGE = 3.5
MARGIN_BUDGET = 0.50
SLIP_TICKS = 1.0
START_ET = '2020-04-27 00:00:00'
END_ET = '2026-12-10 16:00:00'
ANCHOR_DATE = '2020-04-24'
ASIA_PRIORITY = ['OSE', 'MHI', 'CN']
ASIA_MARKETS = ['OSE', 'MHI', 'CN']
MARKETS = {
    'MNQ': dict(symbol='US.MNQmain', tick=0.25, point_value=2.0, margin=5540.0,
                commission=1.25, currency='USD', label='Micro E-mini Nasdaq-100'),
    'OSE': dict(symbol='JP.NK225Mmain', tick=5.0, point_value=100.0 / 150.0,
                margin=330000.0 / 150.0, commission=3.0, currency='JPY',
                label='OSE mini Nikkei 225'),
    'MHI': dict(symbol='HK.MHImain', tick=1.0, point_value=10.0 / HKD_USD,
                margin=23820.0 / HKD_USD, commission=3.0, currency='HKD',
                label='Mini Hang Seng futures'),
    'CN': dict(symbol='SG.CNmain', tick=1.0, point_value=1.0, margin=1000.0,
               commission=3.0, currency='USD', label='SGX FTSE China A50 futures'),
}
# Shock windows in local exchange time (end labels) -- audit mirrors PLAN section 3.
WINDOWS = {
    'OSE': dict(obs=['09:15','09:30','09:45','10:00'], wait='10:15', entry='10:30', exit='11:15',
                signal='10:00', local_tz='Asia/Tokyo'),
    'MHI': dict(obs=['09:45','10:00','10:15','10:30'], wait='10:45', entry='11:00', exit='11:45',
                signal='10:30', local_tz='Asia/Hong_Kong'),
    'CN':  dict(obs=['09:45','10:00','10:15','10:30'], wait='10:45', entry='11:00', exit='11:45',
                signal='10:30', local_tz='Asia/Singapore'),
}
SESSIONS = {
    'OSE': NK / 'prepared/OSE_sessions.csv',
    'MHI': OLD / 'prepared/MHI_sessions.csv',
    'CN': OLD / 'prepared/CN_sessions.csv',
}
RAW15 = {
    'OSE': NK / 'normalized/JP_NK225Mmain_15m.csv',
    'MHI': OLD / 'normalized/HK_MHImain_15m.csv',
    'CN': OLD / 'normalized/SG_CNmain_15m.csv',
}
EXPECTED_RTH = {'OSE': 26, 'MHI': 25, 'CN': 30}
FX_DAY = OLD / 'data/yahoo/USDJPY_day.csv'

START_ALL = '2021-06-01'
END_ALL = '2026-12-10'
TRADE_START = '2022-01-03'
REVIEW_START = '2025-01-01'
