#!/usr/bin/env python3
"""Figure for the v2 pre-2020 gate study (reads git-ignored cache results)."""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

HERE = Path(__file__).resolve().parent
CACHE = HERE.parents[1].parent / ".research_cache/pre2020_direction_20261211/results"


def main() -> None:
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.6))
    ax = axes[0]
    for case, label, color in (
        ("baseline_pre2020_risk1800", "v1.1 baseline, ~3.4x notional", "tab:blue"),
        ("q200_pre2020_risk1800", "q200 gate: long / flat", "tab:green"),
        ("d200_pre2020_risk1800", "d200 gate (from 2019-10-10)", "tab:orange"),
    ):
        daily = pd.read_csv(CACHE / f"{case}_daily.csv", index_col=0, parse_dates=True).equity
        ax.plot(daily.index, daily.to_numpy() / 50_000, label=label, color=color, lw=1.2)
    ax.set_yscale("log")
    ax.set_title("Pre-2020 OOS at deployed leverage (~3.4x)")
    ax.set_ylabel("multiple of cash")
    ax.legend(fontsize=7.5)
    ax.grid(alpha=0.3, which="both")

    summary = pd.read_csv(CACHE / "summary.csv")
    sel = summary[summary.case.str.contains("pre2020")].copy()
    sel["label"] = sel.case.str.replace("_pre2020_", "\n", regex=False)
    sel = sel.sort_values(["margin", "case"])
    ax = axes[1]
    colors = ["tab:blue" if "baseline" in c else ("tab:green" if "q200" in c else "tab:orange") for c in sel.case]
    ax.bar(range(len(sel)), sel.max_dd_pct, color=colors)
    ax.set_xticks(range(len(sel)), sel.label, fontsize=7)
    ax.set_ylabel("max drawdown %")
    ax.set_title("Max drawdown: frozen 5540 (1.2-1.4x) vs risk-matched 1800 (3.0-3.5x)")
    ax.axhline(0, color="black", lw=0.8)
    ax.grid(alpha=0.3, axis="y")
    fig.tight_layout()
    (HERE / "fig").mkdir(parents=True, exist_ok=True)
    fig.savefig(HERE / "fig/pre2020_direction.png", dpi=140)
    print(f"chart -> {HERE / 'fig/pre2020_direction.png'}")


if __name__ == "__main__":
    main()
