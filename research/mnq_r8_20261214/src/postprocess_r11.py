"""R1.1 post-process: P0 artifacts, failures/evidence, environment, ledger hashes."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import common
import ledger
import repro
from common import CACHE_ROOT


def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    p0 = d / "p0"
    if not (p0 / "repro.json").exists():
        rep = repro.run(p0)
        print(f"[post] P0 ok={rep['ok']}")
    (d / "failures").mkdir(exist_ok=True)
    for f in ("docs/REVISION_R11.md", "docs/R11_FAILURES.md",
              "docs/tests_development_failures.log"):
        src = common.RESEARCH / f
        if src.exists():
            shutil.copy2(src, d / "failures" / src.name)
    not_run = """# NOT_RUN / 未运行项（R1.1）
| 项 | 原因 | 影响 |
|---|---|---|
| 逐笔盘口 / tick 回放 | 无 tick/minute 数据 | 延迟、冲击、bar 内次序未验证 |
| 真实券商费用/维持保证金/强平 | 无券商证据 | PROXY_ONLY |
| 逐月真实合约与换月缺口 | 只有微型主连缓存 | 外部腿用 gate 排除 |
| F01 Go/Python 门禁对账 | 会写旧运行缓存 | Python 门禁由 P0 精确复现覆盖 |
| live 交易链测试 | 需服务，任务禁止 | 与本研究无关 |
"""
    (d / "failures" / "NOT_RUN.md").write_text(not_run)
    import subprocess
    env = {"python": sys.version, "executable": sys.executable,
           "source_head": common.source_head(),
           "git_status": common.git_status_porcelain().splitlines(),
           "platform": subprocess.check_output(["uname", "-a"], text=True).strip(),
           "cpu_count": __import__("os").cpu_count()}
    for mod in ("backtrader", "pandas", "numpy", "exchange_calendars"):
        try:
            env[mod] = __import__(mod).__version__
        except Exception:  # noqa: BLE001
            env[mod] = "NA"
    common.json_write(d / "environment.json", env)
    hashes = ledger.all_case_hashes(d / "trades.csv")
    common.json_write(d / "ledger_hashes.json", hashes)
    print(f"[post] {len(hashes)} ledger hashes")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_r11")
