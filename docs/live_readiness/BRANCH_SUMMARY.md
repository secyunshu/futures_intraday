# fix/mnq-v12-prelive-readiness 分支总结（供 owner 审查）

- 基线：`main` = `ecf6689f`（2026-12-12 整改开始前）
- 分支：`fix/mnq-v12-prelive-readiness`（多次提交，已推送；**未合入 main**）
- 冻结策略：`engine.go`/`strategy.go`/`research/v11_replay/`/`RULES_COMBO.md` **零改动**（已用 git diff 校验）
- 运行时：未启动/停止模拟服务；未接触真实账户；未声明 LIVE_READY
- 发布决定：**PAPER_ONLY**

## 提交

| 提交 | 内容 |
|---|---|
| `75c2ebc` | WP0 基线 + WP1 异步 fail-closed 门禁（canonical sessions、UNKNOWN、重试/代际） |
| `023c14c` | WP2 Python/Go parity（134 日 Oracle）+ 全精度 roll gap + 未复核切换 fail-closed |
| `900f6bf` | WP3/WP4 fake 故障映射、单出口竞态测试、safety 快照/health |
| `911a642` | WP4 联锁执行（entry_interlocked）+ 本地 ops 告警 |
| `5003dac` | WP5 统一门禁复算（600 笔 +842.2% / DD −22.1% / Sharpe 1.77）+ 压力矩阵 |
| `02833af` | WP6 统一前瞻协议、换月 gap 模板、证据修正、L0–L8 矩阵、验收报告 |
| `5bbc93c` | WP3 撤单超时测试 + 证据索引 |

## 验证（详见 VERIFICATION_LOG.md / GO_TEST_LIST.txt）

- `go vet`: exit 0
- `go test -race -count=1 ./...`: PASS（2.4s，96 个测试）
- `go build -trimpath`: PASS；binary sha256(16)=`be925e26ad82f5a2`
- Shell 脚本语法检查通过
- 敏感/体积：仅新增日历、roll gap 表、小型 fixture、基线 trades/daily（≤88KB）；无 runtime/凭据/账户数据

## 关键结论（如实）

1. v1.2 在**统一门禁口径**下为 **600 笔、+842.2%、DD −22.1%、Sharpe 1.77**，低于旧口径历史报告（598 笔、+948.5%、−17.3%、1.84）；原报告未覆盖，未调参找回旧数字。
2. 门禁与数据完整性 P0 缺陷已修（异步、UNKNOWN fail-closed、canonical 200 session、真实 close_timestamp 复权、未复核换月 fail-closed）。第二轮 F01 进一步做到全历史 Go/Python 1,653/1,653 一致，F04 补齐 2019–2020 换月记录。
3. 真实券商能力（资格、STOP/GTC 跨夜、客户端离线、原子只减仓）**无证据 → BLOCKED_EXTERNAL**。
4. 外部告警/跨主机心跳、延迟/tick 压力、G07 拼接锚点独立验证 → **NOT_RUN/PARTIAL**。
5. 前瞻观察**未开始**；且在 **2026-12-14 换月 gap 复核前门禁保持 UNKNOWN**（禁止新仓，持仓保护照常）。

## 第二轮整改（F01–F05）

- F01 Go/Python 全历史门禁 1,653/1,653 一致（PROVISIONAL）；F02 交易对账桥全对平；
  F03 退出侧全链 4 场景 PASS、入场侧 NOT_RUN；F04 2019–2026 换月计划完整性（12-14 pending）；
  F05 最终证据见 FINAL_EVIDENCE.md。
- 复算仍为 600 笔 / +842.2% / DD −22.1% / Sharpe 1.77（PROVISIONAL）；未调参。

## 建议

- 该分支可进入 owner/独立复审；**不建议**直接合入 main 或开始真实交易。
- 复审通过后可合入并部署为 PAPER 观察版；换月后先按 `ROLL_GAP_REVIEW_TEMPLATE.md` 更新 gap，再启动 12 周/≥20 笔观察。
- 合并前需 owner 明确接受更新后的证据口径（+842.2%）与全部 BLOCKED_EXTERNAL/NOT_RUN 项。
