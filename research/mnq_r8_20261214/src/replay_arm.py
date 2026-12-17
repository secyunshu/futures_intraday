"""Single-arm replay for R1.1.

    python src/replay_arm.py <arm> <mode> <out_dir>

<mode> b0 | b0_alt_sized | diag_leg | shared | shared_<scenario>
       | shared_rollpad2 | shared_miss10_s1|s2|s3 | instart_shared | instart_b0 | mountctl
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

import common
import matrix
from common import FROZEN


def main(arm: str, mode: str, out_dir: Path) -> dict:
    common.verify_input_hashes()
    out_dir.mkdir(parents=True, exist_ok=True)
    ctx = matrix.Ctx(out_dir)
    win = FROZEN["arms"][arm]["window"]
    b0 = matrix.execute(ctx, arm, "b0", tag=f"B0_{win}_base", with_leg=False)
    state = matrix.build_b0_state(b0)
    first = matrix.build_b0_first_stop(b0)
    start = ctx.starts[arm]
    if mode == "b0":
        res = b0
    elif mode == "b0_alt_sized":
        res = matrix.execute(ctx, arm, "b0", scen_name="comm2_slip2", with_leg=False,
                             b0_scenario_sizing=True, tag=f"{arm}_b0_alt_sized")
    elif mode == "diag_leg":
        res = matrix.execute(ctx, arm, "legonly", b0_state=state, b0_first_stop=first,
                             tag=f"{arm}_diag_leg_base")
    elif mode == "shared":
        res = matrix.execute(ctx, arm, "shared", tag=f"{arm}_shared_base")
    elif mode == "mountctl":
        res = matrix.execute(ctx, arm, "shared", allow_leg=False, tag=f"{arm}_mountctl_b0")
    elif mode == "instart_shared":
        res = matrix.execute(ctx, arm, "shared", start=start, tag=f"{arm}_instart_shared")
    elif mode == "instart_b0":
        res = matrix.execute(ctx, arm, "b0", with_leg=False, start=start, tag=f"{arm}_instart_paired_b0")
    elif mode.startswith("shared_"):
        tag = mode[len("shared_"):]
        if tag in matrix.SCENARIOS:
            res = matrix.execute(ctx, arm, "shared", scen_name=tag, tag=f"{arm}_{mode}")
        elif tag == "rollpad2":
            res = matrix.execute(ctx, arm, "shared", leg_pad=2, tag=f"{arm}_{mode}")
        elif tag.startswith("miss10_s"):
            seed = int(tag[-1])
            if FROZEN["arms"][arm]["group"] == "C":
                d0 = matrix.execute(ctx, arm, "legonly", b0_state=state, b0_first_stop=first,
                                    tag=f"{arm}_diag_tmp")
                opp = pd.DataFrame({"outcome": ["TRIGGER"] * len(matrix.c1_trigger_sessions(d0)),
                                    "session": matrix.c1_trigger_sessions(d0)})
            else:
                opp = ctx.opp[arm]
            masks = matrix.signal_day_mask(opp, matrix.MISS_SEEDS)
            missed = frozenset(pd.Timestamp(d).date() for d in masks[seed])
            res = matrix.execute(ctx, arm, "shared", missed=missed, tag=f"{arm}_{mode}")
        else:
            raise SystemExit(f"unknown mode {mode}")
    else:
        raise SystemExit(f"unknown mode {mode}")
    res["trades"].to_csv(out_dir / "trades.csv", index=False)
    res["daily"].rename("equity").to_csv(out_dir / "daily.csv", index_label="dt")
    res["signals"].to_csv(out_dir / "signals.csv", index=False)
    res["orders"].to_csv(out_dir / "orders.csv", index=False)
    res["marks"].to_csv(out_dir / "marks.csv", index_label="dt")
    common.json_write(out_dir / "summary.json", res["m"])
    common.json_write(out_dir / "data_issues.json", res["data_issues"])
    print(json.dumps({"arm": arm, "mode": mode, "ending_equity": res["ending_equity"],
                      "trades": len(res["trades"]), "data_blocked": res["data_blocked"],
                      "metrics": res["m"]}, indent=2, ensure_ascii=False, default=str)[:3000])
    return res


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
