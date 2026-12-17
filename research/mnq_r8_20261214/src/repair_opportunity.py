"""Rebuild opportunity.csv with the fixed runtime-signal join (no re-run of trades)."""
from __future__ import annotations
import sys
from pathlib import Path
import pandas as pd
import matrix
from common import CACHE_ROOT


def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    ctx = matrix.Ctx(d / "repair_ctx")
    sig = pd.read_csv(d / "signals.csv")
    frames = []
    for arm in ("A1", "A2", "A3", "A4", "B1", "C1"):
        case = f"{arm}_shared_base"
        assigned = {"signals": sig[sig["case"] == case]}
        frames.append(matrix._opportunity(arm, ctx, assigned, None, None, None))
    out = pd.concat(frames, ignore_index=True)
    out.to_csv(d / "opportunity.csv", index=False)
    print("opportunity rows", len(out), "cols", list(out.columns))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_r11")
