"""Round-15 statistical-report repair tests (written BEFORE the fixes)."""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path('/Users/yunshu/project/trades')
RES = ROOT / 'futures_intraday/research/asia_session_20261215'
CACHE = ROOT / '.research_cache/asia_session_20261215'
sys.path.insert(0, str(RES / 'src'))
import config as C

def test_sharpe_is_annualized_sqrt252():
    import analyze as A
    r = pd.Series([0.01, -0.005, 0.002, -0.003, 0.004] * 20)
    exp = r.mean() / r.std(ddof=1) * np.sqrt(252)
    assert np.isclose(A.annualized_sharpe(r), exp, rtol=1e-12, atol=1e-12)

def test_max_drawdown_includes_initial_one():
    import analyze as A
    # first-day loss -5% must show as -5%, not -3.0% (old cumprod without initial 1)
    assert np.isclose(A.max_drawdown(pd.Series([-0.05, 0.02])), -0.05, atol=1e-12)
    assert np.isclose(A.max_drawdown(pd.Series([0.02, -0.05])), -0.05, atol=1e-12)
    assert np.isclose(A.max_drawdown(pd.Series([0.0])), 0.0, atol=1e-12)

def test_cagr_uses_actual_span_not_mean_times_252():
    import analyze as A
    r = pd.Series([0.1, 0.1])
    # two 10% periods over exactly 2 years => 10% CAGR, not 21% arithmetic
    assert np.isclose(A.cagr_from_returns(r, span_days=730.5), 0.10, atol=1e-12)
    assert abs(A.cagr_from_returns(r, span_days=730.5) - (r.mean() * 252)) > 1e-6

def test_cbb_ci_has_correct_units_and_cagr_keys():
    import analyze as A
    idx = pd.date_range('2022-01-03', periods=300, freq='B')
    a = pd.Series(np.sin(np.arange(300) / 7.0) * 0.002 + 0.0004, index=idx)
    b = pd.Series(np.cos(np.arange(300) / 9.0) * 0.001 + 0.0001, index=idx)
    out = A.cbb_ci(a, b, 20, reps=200, seed=20261215, span_days=(idx[-1]-idx[0]).days)
    for k in ['mean_diff_lower5','mean_diff_upper95','annualized_arithmetic_lower5_pct','annualized_arithmetic_upper95_pct',
              'cagr_diff_lower5_pct','cagr_diff_upper95_pct','cagr_diff_mean_pct','sharpe_diff_lower5','sharpe_diff_upper95',
              'dd_diff_lower5_pct','dd_diff_upper95_pct','span_days','years']:
        assert k in out, k
    # Sharpe must be annualized (sqrt252), not daily; use main-sample Sharpe (not resampled) as scale check
    assert abs(out['sharpe_diff_mean']) > 0.05
    # CAGR mean should differ from arithmetic annualized mean (constant-ish returns: arithmetic ≈ mean*252)
    assert not np.isclose(out['cagr_diff_mean_pct'], out['annualized_arithmetic_mean_pct'], atol=1e-9)

def test_wait_hold_combined_gross_is_slightly_negative_not_positive():
    import diagnostics as D
    d = json.loads((CACHE/'results'/'diagnostics.json').read_text())
    wh = d['wait_hold']
    long = next(x for x in wh if x['group'] == "('long',)")
    short = next(x for x in wh if x['group'] == "('short',)")
    gross = float(long['gross_open_usd']) + float(short['gross_open_usd'])
    cost = float(long['cost_usd']) + float(short['cost_usd'])
    assert np.isclose(gross, -375.50, atol=0.01), gross
    assert np.isclose(cost, 12325.11, atol=0.01), cost
    comb = d.get('wait_hold_combined')
    assert comb is not None
    assert np.isclose(comb['gross_open_usd'], gross, atol=0.01)
    assert np.isclose(comb['cost_usd'], cost, atol=0.01)
    assert comb['zero_fee_rerun'] is False

def test_paths_and_verification_copy():
    assert (CACHE/'results'/'verification.json').exists()
    assert (RES/'results'/'verification.json').exists(), 'research copy of verification.json missing'
    assert (CACHE/'results'/'VERIFICATION.md').exists()
    assert (RES/'VERIFICATION.md').exists()
    v = (RES/'VERIFICATION.md').read_text()
    assert '.research_cache/asia_session_20261215/results/verification.json' in v
    # key evidence lives in cache; report must name the authoritative path
    r = (RES/'REPORT.md').read_text()
    assert '.research_cache/asia_session_20261215/results/verification.json' in r
    assert 'volume>0' in r and '不能证明开盘成交' in r
    assert '成本前也略亏' in r and '不等同' in r

def test_report_has_no_stale_round14_units_and_full_5_20_60():
    r = (RES/'REPORT.md').read_text()
    for old in ['−0.0240', '−0.0031', '−6.30pp', '1,342', '6 passed']:
        assert old not in r, f'stale: {old}'
    for k in ['5 日', '20 日', '60 日', '年化算术', '年化复合', 'CAGR', 'sqrt(252)', '初始净值 1']:
        assert k in r, f'missing: {k}'
    # corrected 20-day/dd/sharpe values must be present after recompute
    a = json.loads((CACHE/'results'/'analysis.json').read_text())
    u = a['gates']['uncertainty']['20']
    for k in ['cagr_diff_lower5_pct','cagr_diff_upper95_pct','sharpe_diff_lower5','dd_diff_lower5_pct','annualized_arithmetic_lower5_pct']:
        assert k in u
