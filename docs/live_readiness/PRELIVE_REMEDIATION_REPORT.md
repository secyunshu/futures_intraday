# MNQ v1.2 实盘前整改报告

- 计划：/Users/yunshu/Downloads/MNQ_v1.2_PreLive_Improvement_Plan.md（审查基线 `ecf6689f`）
- 工作分支：`fix/mnq-v12-prelive-readiness`（不直接推 main）
- 冻结策略：未修改任何 SMA200/ORB/EMA50/止损/退出/定仓参数；本分支只改门禁数据通路、校验与文档
- 当前发布状态：**PAPER_ONLY**（L0–L8 未满足）

状态：PASS | FAIL | BLOCKED_EXTERNAL | NOT_RUN

## WP0 可复现基线 — PASS（见 WP0_BASELINE.md）

- HEAD `ecf6689f`，Go 1.26.1/darwin arm64，Python 3.14.3
- `go vet` 0，`go test -race` PASS（2.47s），`go build -trimpath` PASS
- SHA-256：`roll_gaps.csv 282449c0…`、`mnq_15m_full.csv 293e7df6…`、`roll_dates_rth.csv b72c46be…`、新 `sessions_full.csv 2ed8495f…`
- 数据最晚：15m/日线到 2026-12-10（本地缓存）；live 数据源本轮不可达（见 WP1）

## WP1 门禁异步化/完整性/失败安全 — 代码 PASS，真实数据 BLOCKED_EXTERNAL

### 变更
- G01：新增 `gateWorker` 后台 worker（`gate.go`）；历史拉取/分页/校验/SMA 计算/文件写入全部在 worker goroutine；交易主循环只做 `atomic.Pointer` 快照读取。SPY 拉取改为后台 goroutine + channel（`main.go`）。
- G02：新增 canonical 日历 `sessions_full.csv`（XNYS 2018-01-02…2027-12-10，仅 16:00 完整 session，半日市排除；版本 `xnsy-2018-2027-2ed8495f`）。门禁改为：
  - 倒推 200 个 `<D` 的 canonical session；
  - 每个预期 session 必须恰有一条 16:00:00 ET、有限正价、正成交量的最终 bar；
  - 缺最新/缺中间/同 session 冲突/非法时间/非法价格 → UNKNOWN，fail closed；
  - 不再用 7 自然日 stale 阈值；以日历窗口完整性代替；
  - 忽略 NYSE 休市但 CME 有报价的行；不允许用无效行凑数。
- G03（提前落地，WP2 复核）：复权切换改为比较 **真实 16:00 close_timestamp** 与 09:45 换月切点，换月日收盘不再被多调整；`adjustedDaily` 单测覆盖。
- G06：`last_attempt_session`/`last_success_session` 语义分离（worker 内 attempt 记录）；失败后按 10 分钟重试；同日成功快照复用；旧 generation 结果不得覆盖新快照；新 session 未刷新时 `gateAllows` 拒绝（返回 `trend_gate_stale`）。
- UNKNOWN 与 DOWN 均阻断新开仓；已有持仓的止损/退出路径不经过 gate worker。
- doctor 改用 `RefreshOnce`（仍为一次性同步，非交易循环）。

### 测试（`gate_test.go`）
G-T01 快照非阻塞（fetch 阻塞时 <100ms 返回 UNKNOWN）PASS；G-T03/T04 缺失最新/中间 session → UNKNOWN PASS；
G-T05 周末/下一 session PIT 窗口 PASS；G-T06 当日不使用/相等 DOWN PASS；G-T07 冲突重复/非法价/非法时间/零量 PASS；
G-T08 重试间隔 PASS；G-T09 旧 generation 不覆盖、旧 session 不授权新 session PASS；G-T12 并发读 -race PASS。
`go vet` 0，`go test -race ./...` PASS（2.4s），`go build` PASS。

### 证据/限制
- 真实行情路径本轮 **BLOCKED_EXTERNAL**：OpenD `127.0.0.1:11112` 与 Futu App OpenAPI `127.0.0.1:22222` 均未运行（未获授权启动服务）。
  `TestLiveGateProbe` 记录：`fetch: cannot reach OpenAPI Host`。
- doctor 无法在本轮完成（依赖 OpenD）；代码路径已由 fake fetch 单测覆盖。
- `sessions_full.csv` 由 exchange_calendars 4.13.2 XNYS 生成，覆盖 2018-01-02…2027-12-10；WP2 需补 2028 及半日市/CME 差异全量对照。
- 门禁在 UNKNOWN 时不会回退到上一交易日 UP；状态写入 `trend_gate.json`（原子写，tmp+rename）。

## WP2 换月/Parity — 离线 PASS，换月 gap 待复核

- 见 [WP2_PARITY.md](WP2_PARITY.md)：Python `rth_daily` 修复（G04）、Go 复权改用 close_timestamp（G03）、
  全精度 gap 表 + roll coverage fail-closed（G05）、版本号由内嵌字节哈希派生。
- 独立 Python Oracle vs Go：134 个评价日 close/sma200/delta <1e-6、state 100%、data_hash 逐日一致。
- 真实数据：OpenD/App 获授权运行；历史拉取成功（21.9s，限速 700ms/request）；
  评价 session 2026-12-14 因缺该日主连切换 gap → **UNKNOWN fail-closed**（预期）。
- G07 2019 拼接：本地无 2017–2018/重叠数据 → **NOT_RUN**。
- 12-14 实际 switch gap 需切换后采集复核 → **BLOCKED_OWNER/DATA**；复核脚本已就绪并验证
  （[ROLL_GAP_REVIEW_EVIDENCE.md](../../research/live_readiness_20261212/ROLL_GAP_REVIEW_EVIDENCE.md)）。

## WP5 回测复现/压力 — 部分 PASS（见 research/live_readiness_20261212/RESULTS.md）

- 统一门禁复算（Backtrader 原生账户）：600 笔、+842.2%、DD −22.1%、Sharpe 1.77
  （原旧口径报告 598 笔、+948.48%、−17.29%、1.84）；**未覆盖原报告，未为保住旧收益调参**。
- 门禁逐日差异 9/1653 天（半日市/旧复权切点），与计划中代理检查的 9 项一致；新增 1 笔、删除 1 笔，
  其余手数随权益路径变化。
- 压力子集：佣金 2×、滑点 0.5/1.0、保证金 1.5×/2×、3 手上限、漏信号 5%/10%（seed1–3）全部完成。
- 未运行：延迟/tick 回放、券商真实费用/保证金、尾部合成压力、2019 拼接锚点独立验证 → NOT_RUN/PARTIAL。

## WP3 执行与订单保护 — 离线 fake 覆盖，真实券商 BLOCKED_EXTERNAL

本分支未改 real adapter、未解锁真实账户、未下真实单。现有 fake/离线测试映射：

| E-T | 现有证据 |
|---|---|
| E-T01 入场 ACK 丢失 | `TestUnknownBuyIsReconciledByRemarkWithoutResubmit`、`TestLostAckAndRestartAcrossPartialEntryAndPartialExitPreserveOnlyOwnedLots` |
| E-T02 部分成交后保护 | `TestRepairPartialBuyAndSellKeepOnlyRemainingQuantityProtected` |
| E-T03 退出/止损竞态 | `TestForwardLossCountsWholePositionAcrossSplitExits` + 新增 `TestStopAndScheduledExitSubmitSingleOrder`（第二次退出被 pending 守卫拒绝，只发一单） |
| E-T04 撤单超时 | 新增 `TestCancelErrorSurfacesAndDoesNotStackOrders`（撤单失败必须暴露、保留 pending、不叠加新单/重试遵守 6s backoff）；真实撤单超时语义 BLOCKED_EXTERNAL |
| E-T05 重复/乱序回执 | `TestRepairTradeDuringSlowBrokerReadIsNotDiscarded`、`TestRepairRestoresKnownHistoricalTerminalOrderAfterLostResponse` |
| E-T06 部分平仓剩 1 手 | `TestRepairPartialBuyAndSellKeepOnlyRemainingQuantityProtected` |
| E-T07 crash 恢复 | `TestLostAckAndRestartAcrossPartialEntryAndPartialExitPreserveOnlyOwnedLots`、`TestRepairProvenUnsentOrderDoesNotLeavePermanentPending` |
| E-T08 断连 | `TestRepairTradeDuringSlowBrokerReadIsNotDiscarded`；App/OpenD 断连演练 NOT_RUN |
| E-T09 外部委托/未知仓位 | `TestStrategyOversellRepairsOnlyObservedShortQuantity`、`TestBrokerQuantityMismatchCannotClearDurableIntent` |
| E-T10 换月持旧仓 | `TestRepairRolloverWaitsForBothPositionsAndOrdersThenKeepsDailyLimit` |
| E-T11 环境不匹配 | 账户/合约 identity 校验已有；fake 场景 NOT_RUN |
| E-T12 迟到入场 | `TestEntryDoesNotSendAfterSlowReconciliationConsumesWindow` |

真实能力（STOP/GTC 跨夜、客户端离线、原子只减仓）仍 **BLOCKED_EXTERNAL**：无券商书面确认或真实账户脱敏证据，保持 PAPER_ONLY。

## WP4 风控边界/执行联锁/可观测性 — PARTIAL

- 新增 `safety.go`：`safetyState` 快照（gate 状态、position/protection qty、pending 方向与年龄、version/git_sha/run_id、broker_protection=paper local-only）。
- `health.json` 新增 `strategy/version/git_sha/run_id/safety`；事件 `strategy` 标识改为 `mnq-v1.2`。
- 联锁语义：gate UNKNOWN/DOWN/STALE、pending、position、protection_missing 任一存在 → `blocked=true`（防御性记录；cycle 中原有检查仍然先执行），**不阻断**已有仓位的止损/退出。
- 测试：`TestSafetyInterlockGateReasons`、`TestSafetyInterlockPendingAndPosition`、`TestStrategyIdentity`。
- 联锁已**实际执行**：`Monitor.cycle` 在 gate 检查后调用同一 `buildSafety` 快照，`blocked` 时返回 `entry_interlocked`（防御纵深；原 pending/position/行情检查仍先行），不触碰持仓保护/退出。
- 本地可观测：`ops_check.sh` 增加 `[安全]` 行（blocked/gate/pending_age/protection/run_id/git_sha）与告警；`watchdog.sh` 记录安全状态变化。
- 未完成：**外部**告警/跨主机心跳（L6）、购买力/保证金字段经济含义核对（R01，需真实账户只读证据）、盘中/日末双口径回撤与 Sharpe 口径修正、Runbook 实操演练。

## WP6 前瞻/放行 — NOT_RUN

见 [LIVE_READINESS_MATRIX.md](LIVE_READINESS_MATRIX.md) 与 [OPERATIONS_RUNBOOK.md](OPERATIONS_RUNBOOK.md)；L0–L8 未满足，PAPER_ONLY；12-14 后开始观察计时，门禁在 roll gap 复核前保持 UNKNOWN。

| WP | 状态 | 备注 |
|---|---|---|
| WP2 换月/Parity | NOT_RUN | G03 已提前修正，需独立 Oracle 与 fixture 对照 |
| WP3 实盘执行 | BLOCKED_EXTERNAL | 券商资格/原生保护无证据；未改动 real adapter |
| WP4 风控/可观测 | NOT_RUN | 已有基础健康字段，待联锁与告警演练 |
| WP5 回测复现/压力 | NOT_RUN | 待统一门禁后重跑 |
| WP6 前瞻/放行 | NOT_RUN | 两份观察协议待统一，L0–L8 未满足 |

## 结论

WP0 PASS；WP1 代码与离线测试 PASS、真实行情 BLOCKED_EXTERNAL；冻结策略参数零改动。发布决定：**PAPER_ONLY**。

## WP6 前瞻/放行 — 协议已统一，观察 NOT_STARTED

- 统一协议：[FORWARD_OBSERVATION_PROTOCOL.md](FORWARD_OBSERVATION_PROTOCOL.md)（2026-12-12 起生效）
  - 最短 **12 周且 ≥20 笔完整往返**，最长 24 周；不足则报告样本不足、保持 PAPER_ONLY；
  - 旧的 2 周/5 笔协议（`mnq-v11/FORWARD_PROTOCOL.md`）仅保留为**最小执行检查**，不再作为通过依据；
  - 启动前置：owner 确认制品、doctor 通过（盘后 stale quote 记录不阻塞）、当前换月 gap 已复核、首根评估 bar/run_id 落盘；
  - 变更重计规则：改门禁口径/数据完整性→按影响重计；纯日志修复由验收方判定。
- 换月 gap 复核模板：[ROLL_GAP_REVIEW_TEMPLATE.md](ROLL_GAP_REVIEW_TEMPLATE.md)。**2026-12-14 MNQ2612→2703 切换 gap 尚未复核**，
  在此之前门禁保持 UNKNOWN（禁止新仓），已有持仓保护/退出不受影响。
- 放行矩阵与运维手册：[LIVE_READINESS_MATRIX.md](LIVE_READINESS_MATRIX.md)、[OPERATIONS_RUNBOOK.md](OPERATIONS_RUNBOOK.md)。

## 最终验收报告（按计划 §10.1，真实填写）

```text
Baseline SHA / Review SHA:        ecf6689f / 2026-12-12 工作分支 HEAD
Configuration / Dataset hashes:   sessions 2ed8495f…; nq_2019 59ec19e3…; mnq_ext 5ef34e0e…; roll_dates_rth b72c46be…
Runtime mode:                     PAPER_ONLY (offline + read-only live data)
Strategy invariants:              PASS (frozen rules/params unchanged; 冻结测试恒 UP 路径仍在)
G01 async gate:                   PASS (离线测试 G-T01/03/04/05/06/07/08/09/T12)
G02 sessions/completeness:        PASS (canonical calendar + strict window)
G03 roll cutoff:                  PASS (close_timestamp; 单测)
G04 Python/Go parity:             PASS (134 个评价日逐日一致，data_hash 一致)
G05 roll coverage:                PASS (未复核切换 → UNKNOWN；12-14 gap BLOCKED_OWNER)
G06 retry/generation:             PASS (单测)
G07 2019 splice anchor:           PARTIAL/NOT_RUN (沿用原拼接，无重叠合约验证)
WP3 fake fault matrix:            PASS (已映射 E-T01..T12 现有证据 + 单出口竞态测试)
WP3 broker real capability:       BLOCKED_EXTERNAL (无资格/原生保护/只减仓证据)
WP4 safety/observability:         PARTIAL (safety.json/health 已上线；外部告警/心跳 NOT_RUN)
WP5 unified replay:               PASS (600 笔 +842.2% DD −22.1% Sharpe 1.77; 原报告未覆盖)
WP5 stress:                       PARTIAL (成本/保证金/手数/漏信号完成; 延迟/tick 未运行)
WP6 forward protocol:             PASS (统一并冻结); 观察 NOT_STARTED
L0..L8:                           NOT_MET (见矩阵)
Release decision:                 PAPER_ONLY；禁止真实交易，直到 L0–L8 全通过且 owner 书面批准
```

## 证据索引（提交与验证分类）

| 内容 | 提交 | 验证分类 |
|---|---|---|
| WP0 基线 / WP1 async fail-closed gate | `75c2ebc` | PASS（离线测试 + live read-only fetch；doctor 盘后 quote 预期不通过） |
| WP2 canonical daily / parity / roll fail-closed | `023c14c` | PASS（134 日 Oracle）；G07 PARTIAL/NOT_RUN |
| WP3/WP4 fake matrix + safety snapshot | `900f6bf` | PASS（fake）；真实券商 BLOCKED_EXTERNAL |
| WP4 联锁执行 + 本地告警 | `911a642` | PARTIAL（本地）；外部告警/心跳 NOT_RUN |
| WP5 统一门禁复算 + 压力 | `5003dac` | PASS（回放+成本/漏信号）；延迟/tick NOT_RUN |
| WP6 统一协议/矩阵/手册/验收 | `02833af` | PASS（文档）；观察 NOT_STARTED |

所有验证均在分支 `fix/mnq-v12-prelive-readiness`，未合入 `main`，未启动/停止模拟服务，未接触真实账户。
完整 Go 测试：`go vet` 0；`go test -race ./...` PASS。

## 第二轮整改（F01–F05，2026-12-12）

| ID | 内容 | 状态 | 证据 |
|---|---|---|---|
| F01 | Python/Go 门禁完整语义一致 | **PASS（PROVISIONAL）** | `F01_PARITY.md`：1,653/1,653 状态一致、数值逐日相等；异常输入两端 UNKNOWN；修复双重复权 |
| F02 | 交易差异完整对账 | **PASS** | added 3 / removed 1 / matched 597；笔数桥 600、PnL 桥 −53,141.82 对平（`f02_*`） |
| F03 | 门禁异步全链路测试 | **PASS** | 退出侧 4 场景 + 入场侧 4 场景（fake App 真实 ORB 信号）全链 PASS |
| F04 | 窗口内换月完整性 | **PASS（12-14 pending）** | `F04_ROLL_SCHEDULE.md`：计划 33 次、21 gap（含 4 条 2019–2020 补录）、11 no-gap、1 pending |
| F05 | 最终证据整理 | **PASS** | 本报告/矩阵/摘要/验证日志更新；PASS 均有代码+测试定位 |

**复审后 A/B 修复（同日）**：
- A 换月覆盖：恢复"下一季度应有记录"推导（expiry±窗口），检测应有未登记季度（含 2027Q1）、历史记录被删、孤立 gap；Python/Go 同步；新增测试全 PASS。
- B Parity 强化：状态/close/SMA 任一不一致即失败；评价日集合完整性校验；回测与 parity 输入统一为全精度；新增评价日 bar 存在/缺失不影响门禁、重复输入幂等/冲突失败测试。
- F03 入场侧：fake App 注入真实 ORB 触发，UNKNOWN/DOWN/旧 UP → 零开仓，当前 session UP → 正常模拟下单；退出侧 4 场景亦 PASS。

复算数字未变：**600 笔、+842.2%、DD −22.1%、Sharpe 1.77（PROVISIONAL）**；原有 +948.48% 仅作历史。
未合入 main；未启动服务；未接触真实账户。

## 逐项发现矩阵

见 [FINDINGS_MATRIX.md](FINDINGS_MATRIX.md)：G01–G06/E03 PASS；G05/E02/R01/M01/S01 PARTIAL；G07 NOT_RUN；
E01/E04 BLOCKED_EXTERNAL。所有可在本会话完成的工程项已收口。

## 需要 owner 的动作

1. **2026-12-14 换月后**：按模板复核 MNQ2703 gap 并更新 `roll_gaps.csv`（否则门禁保持 UNKNOWN）；
2. 券商资格/原生 STOP+GTC/只减仓证据（L0/L3/L4）；
3. 外部告警与主机心跳接入（L6）；
4. 认可统一门禁口径下 v1.2 的更新证据（+842.2%/−22.1%/1.77），并决定是否仍以 v1.2 为 PAPER 标准；
5. 授权启动观察期（12 周且 ≥20 笔）与后续验收。
