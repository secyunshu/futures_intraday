from __future__ import annotations
import pytest
import r8_verify


def test_missing_nonzero():
    out = r8_verify.verify("__nonexistent__")
    assert not out["ok"] and out["errors"]


@pytest.mark.slow
def test_real_r8():
    out = r8_verify.verify("round1_20261214_r4")
    assert out["ok"], out["errors"][:5]
