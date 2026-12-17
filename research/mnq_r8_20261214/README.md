# MNQ R8 — 固定 HALF_FAIL 的反证与停止条件

> **2026-12-17 所有者决定**：本目录的固定 HALF_FAIL 已直接升级为 PAPER 默认标准 MNQ v1.3（跳过前瞻观察）。见 [ADOPTION.md](ADOPTION.md) 和 [RULES_V1_3.md](../../docs/trend_lab/RULES_V1_3.md)。本目录的“仅前瞻候选、不部署”仍是 R8 研究时的历史状态；此次直接升级是所有者决策，不是独立 OOS 验证。


只新增 R8 两目录；旧研究只读。先读 `PROTOCOL.md`、`REPORT.md`、`HANDOFF.md`。运行输出在
`.research_cache/mnq_r8_20261214/round1_20261214_r3/`。
```bash
PY=/Users/yunshu/project/venv/bin/python
cd /Users/yunshu/project/trades/futures_intraday/research/mnq_r8_20261214
shasum -a 256 -c config/FREEZE.sha256
$PY -m pytest -q
$PY src/r8_run.py round1_20261214_r3
$PY src/r8_analysis.py round1_20261214_r3
$PY src/r8_verify.py round1_20261214_r3
```
