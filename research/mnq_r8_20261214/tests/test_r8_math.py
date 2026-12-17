from __future__ import annotations
import numpy as np, pandas as pd, pytest
import r8_analysis as A


def test_dd_improvement_sign_known_answers():
    assert A.dd_improve_pp(-16.0, -22.0) == pytest.approx(6.0)   # -22 -> -16 is +6 improvement
    assert A.dd_improve_pp(-25.0, -22.0) == pytest.approx(-3.0)  # worse
    assert A.dd_improve_pp(-22.0, -22.0) == 0.0


def test_both_improve_needs_return_up_and_dd_smaller():
    idx = pd.date_range("2021-01-01", periods=10, freq="B")
    base = pd.Series(np.linspace(100, 110, 10), index=idx)
    better = pd.Series(np.linspace(100, 120, 10), index=idx)
    # HALF drops then recovers; B0 drops more: DD smaller and return higher
    half = pd.Series([100, 105, 95, 100, 104, 108, 112, 116, 120, 130.0], index=idx)
    b0 = pd.Series([100, 104, 90, 96, 100, 104, 108, 112, 116, 125.0], index=idx)
    r = A.rolling_stats(half, 5, b0)
    assert r["dd_improve"].iloc[0] > 0 and r["ret_diff"].iloc[0] > 0 and r["both_improve"].iloc[0]
    # higher return but worse DD is not both-improve
    bad = pd.Series([100, 90, 95, 100, 105, 110, 115, 120, 125, 135.0], index=idx)
    r2 = A.rolling_stats(bad, 5, base)
    assert r2["both_improve"].sum() == 0


def test_defense_uses_cagr_not_arithmetic():
    assert A.defense_ok(-1.5, 3.5) is True
    assert A.defense_ok(-3.0, 5.0, arith_diff_pp=5.0) is False
    assert A.defense_ok(-1.0, 2.9, arith_diff_pp=9.0) is False
    assert A.defense_ok(-2.0, 3.0) is True


def test_restart_starts_are_real_xnys_sessions():
    starts, cal = A.restart_starts()
    assert str(starts[0].date()) == "2020-04-27"
    assert [str(x.date()) for x in starts[1:]] == ["2021-01-04", "2022-01-03", "2023-01-03", "2024-01-02", "2025-01-02", "2026-01-02"]
    assert all(s.weekday() < 5 for s in starts)
    assert str(A.prev_session(cal, starts[1]).date()) == "2020-12-31"
