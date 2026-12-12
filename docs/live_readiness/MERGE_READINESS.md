# main 合入准备（2026-12-12）

- 分支：`fix/mnq-v12-prelive-readiness`
- 分支 HEAD：`3a4059a`
- 基线 main：`ecf6689f`
- 提交数：14
- 差异： 64 files changed, 9527 insertions(+), 219 deletions(-)
- 冻结策略/参数：**零改动**（engine.go/strategy.go 仅注入测试用 clock 字段；research/v11_replay 未改）
- 发布状态：**PAPER_ONLY**（L0–L8 未满足；实盘禁止）

## 合入条件（已满足）

1. 用户已独立复审 3f327a9 并接受 F01–F05 总体成果；
2. A 换月覆盖保护、B parity 强化、F03 入场侧最小集成测试已完成，测试通过；
3. `go vet` 0；`go test -race -count=1 ./...` PASS（92 个测试函数）；
4. 全历史 Go/Python 门禁 parity：1,653/1,653 状态一致、close/SMA 逐日相等；
5. 证据：`docs/live_readiness/`（FINAL_EVIDENCE、F03_INTEGRATION、F01_PARITY、F04_ROLL_SCHEDULE、矩阵、检查清单）。

## 合入方式（由 owner 执行或明确授权）

```bash
git checkout main && git pull --ff-only
git merge --no-ff fix/mnq-v12-prelive-readiness -m "Merge MNQ v1.2 pre-live remediation (PAPER_ONLY)"
git push origin main
```

合入后 main 的 README/RULES 将显示统一门禁证据（600 笔 / +842.2% / DD −22.1% / Sharpe 1.77，PROVISIONAL），
旧 +948.48% 保留为历史报告。

## 合入后仍禁止

- 启动真实交易；LIVE 阻塞项（券商资格/原生 STOP-GTC/原子只减仓/外部告警）仍未满足；
- 12-14 换月 gap 未复核前，门禁保持 UNKNOWN（禁新仓）；PAPER 启动须按 `START_CHECKLIST.md` 并取得 owner 明确授权。
