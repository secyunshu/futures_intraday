# 实盘放行矩阵（L0–L8）

审查基线 `ecf6689f`；工作分支 `fix/mnq-v12-prelive-readiness`；**当前发布：PAPER_ONLY**。
状态：PASS / FAIL / BLOCKED_EXTERNAL / PARTIAL / NOT_RUN

| Gate | 判定依据 | 状态 | 证据/待办 |
|---|---|---|---|
| L0 | 真实账户资格及合规确认 | BLOCKED_EXTERNAL | 无券商书面资格/权限证据；E04 历史拒绝未复核 |
| L1 | P0 门禁/执行安全缺陷完成，完整 Go 测试及 race 通过，制品身份明确 | PARTIAL | WP0/WP1 PASS；WP3 fake 覆盖但 real adapter 未验收；health 已有 version/git_sha/run_id；尚未提交 WP3 全部 E-T 证据 |
| L2 | 统一门禁全历史 oracle、跨语言一致性、换月与数据完整性 | PARTIAL | WP2 Oracle 134 日逐日一致；roll coverage fail-closed；2019 拼接 NOT_RUN；12-14 switch gap 待复核 |
| L3 | 券商原生保护真实证据（跨夜/夜盘/离线） | BLOCKED_EXTERNAL | 仅 paper 本地结构止损；无 STOP/GTC 真实证据 |
| L4 | 定时退出与止损竞态、只减仓、部分成交/无主仓位券商证据 | BLOCKED_EXTERNAL | 离线 fake 覆盖多场景（见 WP3 映射），无券商证据 |
| L5 | 名义/保证金/实盘风险边界及费用、强平压力 owner 批准 | NOT_RUN | 需 owner 定义的账户白名单/试验上限 |
| L6 | 执行故障演习、独立告警、回滚/恢复手册通过 | PARTIAL | safety 快照已作为 entry interlock 执行；ops_check/watchdog 本地告警；**外部**告警/跨主机心跳未接，演练未做 |
| L7 | 前瞻模拟达到冻结样本/周期 | NOT_STARTED | 统一协议已冻结（12 周且 ≥20 笔）；12-14 后开始，当前门禁 UNKNOWN（roll gap 未复核） |
| L8 | 策略统计、压力测试、剩余风险人工复审 | NOT_RUN | 待 WP5 统一门禁重跑 |

结论：**L0–L8 未满足，禁止安排真实交易；PAPER_ONLY。**
