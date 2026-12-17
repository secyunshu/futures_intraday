"""Post-process a finished matrix run: P0 artifacts, verdict JSON, evidence, checksums."""
from __future__ import annotations

import ast
import json
import shutil
import sys
from pathlib import Path

import pandas as pd

import common
import repro
from common import CACHE_ROOT


def _maybe_eval(v):
    if isinstance(v, str) and v[:1] in "[{(":
        try:
            return ast.literal_eval(v)
        except Exception:  # noqa: BLE001
            return v
    return v


def main(run_id: str) -> None:
    d = CACHE_ROOT / run_id
    # 1) P0 artifacts inside the run directory
    p0 = d / "p0"
    if not (p0 / "repro.json").exists():
        rep = repro.run(p0)
        print(f"[post] P0 ok={rep['ok']}")

    # 2) verdicts.json with parsed dict columns
    v = pd.read_csv(d / "verdicts.csv")
    rows = []
    for _, r in v.iterrows():
        row = {k: _maybe_eval(val) for k, val in r.items()}
        rows.append(row)
    common.json_write(d / "verdicts.json", rows)

    # 3) evidence copies
    (d / "failures").mkdir(exist_ok=True)
    shutil.copy2(common.RESEARCH / "docs" / "REVISION.md", d / "failures" / "REVISION.md")
    not_run = """# NOT_RUN / 未运行项（如实记录）

| 项 | 原因 | 影响 |
|---|---|---|
| 逐笔盘口 / tick 回放 | 本地无 tick/minute 回放数据 | 延迟、冲击、bar 内次序无法验证 |
| 真实券商费用 / 维持保证金 / 强平 | 无券商证据 | 费用与保证金均为模型输入，标 PROXY_ONLY |
| 逐月真实合约与换月缺口 | 只有微型主连缓存 | 外部腿用 H gate 排除换月窗；真实能力未验证 |
| F01 Go/Python 门禁对账 | 脚本会写入 `.research_cache/live_readiness_20261212`（旧运行目录），任务要求旧文件只读 | 本研究的 Python 门禁路径由 P0 精确复现覆盖；Go 路径未复核 |
| live 交易链测试（tests/test_entry_exit.py 等） | 需要模拟盘与服务，任务禁止触碰 | 与本研究无关 |
| 隔夜跳空 / 保证金上调 / 暂停的合成压力 | 未预登记该脚本 | 风险异常只按已实现成交统计 |
"""
    (d / "failures" / "NOT_RUN.md").write_text(not_run)

    # 4) environment
    import subprocess

    env = {
        "python": sys.version,
        "executable": sys.executable,
        "source_head": common.source_head(),
        "git_status": common.git_status_porcelain().splitlines(),
        "pip_freeze_offline_note": "no packages installed for this study",
        "platform": subprocess.check_output(["uname", "-a"], text=True).strip(),
        "cpu_count": __import__("os").cpu_count(),
    }
    for mod in ("backtrader", "pandas", "numpy", "exchange_calendars"):
        try:
            env[mod] = __import__(mod).__version__
        except Exception:  # noqa: BLE001
            env[mod] = "NA"
    common.json_write(d / "environment.json", env)

    # 5) checksums
    lines = []
    for p in sorted(d.rglob("*")):
        if p.is_file() and p.name not in ("checksums.sha256", "verify.json") and "logs" not in p.parts and "failures" not in p.parts:
            lines.append(f"{common.sha256_file(p)}  {p.relative_to(d)}")
    (d / "checksums.sha256").write_text("\n".join(lines) + "\n")

    # 6) ledger hashes
    import ledger

    hashes = ledger.all_case_hashes(d / "trades.csv")
    common.json_write(d / "ledger_hashes.json", hashes)
    print(f"[post] {len(hashes)} ledger hashes written")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "round1_20261212")
