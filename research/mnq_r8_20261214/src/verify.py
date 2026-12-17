"""End-to-end verification: inputs, P0 reproduction, ledger hashes, first executable arm.

    python src/verify.py <run_id>

Steps
1. frozen input hashes;
2. run-dir checksums;
3. independent P0 reproduction in a temporary run dir + ledger hash vs the saved run;
4. independent re-run of the primary arm (A1 if it has trades, else the first arm
   with new-leg trades) + ledger hash vs the saved run;
5. reconciliation bridge residuals for every arm.
Exit code 0 only if all checks pass.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd

import attrib
import common
import feeds
import ledger
import matrix
import mnq_baseline as B
import repro
from common import CACHE_ROOT, FROZEN


def main(run_id: str) -> dict:
    run_dir = CACHE_ROOT / run_id
    report: dict = {"run_id": run_id, "checks": {}, "errors": []}

    def err(msg: str) -> None:
        report["errors"].append(msg)

    # 1) frozen inputs
    try:
        common.verify_input_hashes()
        report["checks"]["input_hashes"] = "PASS"
    except Exception as exc:  # noqa: BLE001
        report["checks"]["input_hashes"] = "FAIL"
        err(str(exc))

    # 2) run checksums
    sums = {}
    for line in (run_dir / "checksums.sha256").read_text().splitlines():
        h, name = line.split("  ", 1)
        sums[name] = h
    bad = [name for name, h in sums.items()
           if not (run_dir / name).exists() or common.sha256_file(run_dir / name) != h]
    report["checks"]["checksums"] = "PASS" if not bad else f"FAIL {bad[:5]}"
    if bad:
        err(f"checksum mismatch: {bad[:5]}")

    # 3) P0 reproduction in a temp dir + ledger hash
    saved_hashes = ledger.all_case_hashes(run_dir / "trades.csv")
    with tempfile.TemporaryDirectory() as tmp:
        t0 = time.time()
        rep = repro.run(Path(tmp))
        report["p0_ok"] = rep["ok"]
        report["p0_seconds"] = round(time.time() - t0, 1)
        if not rep["ok"]:
            err(f"P0 reproduction failed: {rep['errors']}")
        eng_trades = pd.read_csv(Path(tmp) / "engine_b0_trades.csv")
        eng_trades["case"] = "B0_full_base"
        h = ledger.ledger_hash(eng_trades, "B0_full_base")
    # the saved full-window paired B0 ledger is stored under the C1 arm (full window)
    b0_case = "C1_paired_b0" if "C1_paired_b0" in saved_hashes else "A1_paired_b0"
    saved = saved_hashes.get(b0_case)
    report["b0_case"] = b0_case
    report["checks"]["b0_full_ledger_hash"] = "PASS" if h == saved else f"FAIL {h} != {saved}"
    if h != saved:
        err(f"B0 full ledger hash mismatch vs {b0_case}")

    # 4) re-run the primary arm independently
    verdicts = pd.read_csv(run_dir / "verdicts.csv")
    arm = "A1" if int(verdicts.loc[verdicts.arm == "A1", "shared_leg_trades"].iloc[0]) > 0 else \
        str(verdicts.loc[verdicts.shared_leg_trades > 0, "arm"].iloc[0])
    report["replayed_arm"] = arm
    ctx = matrix.Ctx(Path(tempfile.mkdtemp()))
    t0 = time.time()
    res = matrix.execute(ctx, arm, "shared", tag=f"{arm}_shared")
    report["arm_replay_seconds"] = round(time.time() - t0, 1)
    h_arm = ledger.ledger_hash(res["trades"], f"{arm}_shared")
    saved_arm = saved_hashes.get(f"{arm}_shared")
    report["checks"][f"{arm}_shared_ledger_hash"] = "PASS" if h_arm == saved_arm else f"FAIL {h_arm} != {saved_arm}"
    if h_arm != saved_arm:
        err(f"{arm} ledger hash mismatch")

    # 5) bridge residuals
    recon = json.loads((run_dir / "reconciliation.json").read_text())
    bad_bridge = {a: r for a, r in recon.items()
                  if abs(r.get("residual", 1)) > 0.01 or abs(r.get("shared_recon_error", 1)) > 0.01
                  or abs(r.get("b0_recon_error", 1)) > 0.01}
    report["checks"]["bridge_residuals"] = "PASS" if not bad_bridge else f"FAIL {list(bad_bridge)}"
    if bad_bridge:
        err(f"bridge residuals too large: {list(bad_bridge)}")

    report["ok"] = not report["errors"]
    (run_dir / "verify.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    return report


if __name__ == "__main__":
    rid = sys.argv[1] if len(sys.argv) > 1 else "round1_20261212"
    rep = main(rid)
    print(json.dumps(rep, indent=2, ensure_ascii=False, default=str))
    sys.exit(0 if rep["ok"] else 1)
