from __future__ import annotations
import json, sys
from pathlib import Path
import pandas as pd
import common
from common import CACHE_ROOT
import r7_run


def main(run_id="round1_20261214"):
    d = CACHE_ROOT / run_id
    arms = ("ORB_FULL", "HALF_FAIL", "HALF_TIME", "ORB_C3")
    scen = ("base", "double", "margin1p5", "seg2020_22", "seg2023_26")
    out = {}
    for a in arms:
        for s in scen:
            b = {"trades": pd.read_csv(d / f"B0__{s}_trades.csv"), "ending_equity": float(pd.read_csv(d / f"B0__{s}_daily.csv", index_col=0, parse_dates=True)["equity"].iloc[-1])}
            x = {"trades": pd.read_csv(d / f"{a}__{s}_trades.csv"), "ending_equity": float(pd.read_csv(d / f"{a}__{s}_daily.csv", index_col=0, parse_dates=True)["equity"].iloc[-1])}
            out[f"{a}__{s}"] = r7_run.attribution(b, x)
    common.json_write(d / "attribution.json", out)
    files = {}
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json", "manifest.json"):
            files[str(p.relative_to(d))] = common.sha256_file(p)
    (d / "checksums.sha256").write_text("\n".join(f"{h}  {f}" for f, h in files.items()) + "\n")
    common.json_write(d / "manifest.json", {"run_id": run_id, "hashes": files})
    print({k: (round(v["direct"], 1), round(v["size_path"], 1), round(v["end_diff"], 1), round(v["residual"], 4)) for k, v in out.items() if k.endswith("__base")})


if __name__ == "__main__": main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261214")
