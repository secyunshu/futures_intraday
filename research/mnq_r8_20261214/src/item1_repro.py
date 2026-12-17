"""Item 1: reproduce frozen v1.2 baseline and write P0 evidence."""
from __future__ import annotations
import json, sys
from pathlib import Path
import common, repro

def main(run_id: str = "round1_20261213") -> None:
    out = common.CACHE_ROOT / run_id / "p0"
    rep = repro.run(out)
    print(json.dumps({"ok": rep["ok"], "errors": rep["errors"],
                      "measured": rep["baseline_reproduction"].get("measured"),
                      "max_daily_diff": rep["baseline_reproduction"].get("max_daily_diff"),
                      "max_trade_net_diff": rep["baseline_reproduction"].get("max_trade_net_diff"),
                      "engine_parity": rep["engine_parity"]["ok"]},
                     indent=2, ensure_ascii=False, default=str)[:4000])
    sys.exit(0 if rep["ok"] else 1)

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261213")
