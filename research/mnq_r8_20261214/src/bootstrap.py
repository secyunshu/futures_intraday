"""Circular block bootstrap of paired daily return differences (PROTOCOL §6)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def paired_block_bootstrap(
    daily_a: pd.Series,
    daily_b: pd.Series,
    *,
    block: int = 20,
    draws: int = 10_000,
    seed: int = 20261212,
    ci: float = 0.95,
) -> dict:
    """Block bootstrap the annualised arithmetic mean of (r_a - r_b) on common days."""
    idx = daily_a.index.intersection(daily_b.index)
    a = daily_a.reindex(idx).astype(float).pct_change()
    b = daily_b.reindex(idx).astype(float).pct_change()
    diff = (a - b).dropna()
    n = len(diff)
    if n < 2:
        return {"n_days": n, "mean_diff_annual": float("nan"), "ci_low": float("nan"),
                "ci_high": float("nan"), "draws": draws, "block": block, "seed": seed}
    vals = diff.to_numpy()
    rng = np.random.RandomState(seed)
    nblocks = int(np.ceil(n / block))
    starts_all = rng.randint(0, n, size=(draws, nblocks))
    offsets = np.arange(block)
    means = np.empty(draws)
    for i in range(draws):
        idxs = (starts_all[i][:, None] + offsets[None, :]).ravel() % n
        means[i] = vals[idxs[:n]].mean() * 252.0
    lo = float(np.percentile(means, 100 * (1 - ci) / 2))
    hi = float(np.percentile(means, 100 * (1 + ci) / 2))
    return {
        "n_days": int(n),
        "mean_diff_daily": float(vals.mean()),
        "mean_diff_annual": float(vals.mean() * 252.0),
        "ci_low": lo,
        "ci_high": hi,
        "draws": int(draws),
        "block": int(block),
        "seed": int(seed),
        "p_positive": float((means > 0).mean()),
    }


def block_bootstrap_rows(
    pairs: list[tuple[str, pd.Series, pd.Series]],
    *,
    block: int = 20,
    draws: int = 10_000,
    seed: int = 20261212,
) -> pd.DataFrame:
    rows = []
    for name, a, b in pairs:
        r = paired_block_bootstrap(a, b, block=block, draws=draws, seed=seed)
        r["case"] = name
        rows.append(r)
    return pd.DataFrame(rows)
