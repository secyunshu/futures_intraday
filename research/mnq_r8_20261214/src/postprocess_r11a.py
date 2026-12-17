"""R1.1a post-process: P0 artifacts, failures evidence, environment, ledger hashes."""
from __future__ import annotations
import json, shutil, sys
from pathlib import Path
import common, ledger, repro
from common import CACHE_ROOT

def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    p0 = d / "p0"
    if not (p0 / "repro.json").exists():
        rep = repro.run(p0); print(f"[post] P0 ok={rep['ok']}")
    (d / "failures").mkdir(exist_ok=True)
    for f in ("docs/REVISION_R11A.md", "docs/R11A_FAILURES.md",
              "docs/tests_development_failures.log"):
        src = common.RESEARCH / f
        if src.exists(): shutil.copy2(src, d / "failures" / src.name)
    (d / "failures" / "NOT_RUN.md").write_text(
"""# NOT_RUN / 未验证项（R1.1a）
| 项 | 原因 | 影响 |
|---|---|---|
| 真实月合约、历史保证金、盘口、延迟、模拟执行 | 无数据/无券商证据 | 不能签署真实交易验收 |
| 逐笔/tick 回放与 bar 内秒级次序 | 无 tick/minute 数据 | 触发仅到 bar 标签，秒级 unknown |
| F01 Go/Python 门禁全历史对账 | 脚本会写旧运行缓存 | Python 门禁由 P0 精确复现覆盖 |
| 完整压力矩阵的独立逐笔重算 | 时间成本 | 已重跑主矩阵与全部压力，独立核算抽样 |
""")
    import subprocess
    env = {"python": sys.version, "executable": sys.executable,
           "source_head": common.source_head(),
           "git_status": common.git_status_porcelain().splitlines(),
           "platform": subprocess.check_output(["uname", "-a"], text=True).strip()}
    for mod in ("backtrader", "pandas", "numpy", "exchange_calendars"):
        try: env[mod] = __import__(mod).__version__
        except Exception: env[mod] = "NA"
    common.json_write(d / "environment.json", env)
    hashes = ledger.all_case_hashes(d / "trades.csv")
    common.json_write(d / "ledger_hashes.json", hashes)
    print(f"[post] {len(hashes)} ledger hashes")

if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_r11a")
