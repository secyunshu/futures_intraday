# 审查发现逐项矩阵（计划 §0 的 G/E/R/M/S）

基线 `ecf6689f`；分支 `fix/mnq-v12-prelive-readiness`；发布状态 **PAPER_ONLY**。
状态：PASS / PARTIAL / BLOCKED_EXTERNAL / NOT_RUN。

| ID | 发现 | 整改/证据 | 状态 | 责任方/剩余 |
|---|---|---|---|---|
| G01 | 日线/SPY 同步拉取阻塞主循环 | 后台 `gateWorker` + `atomic.Pointer` 快照；SPY 异步 goroutine；live fetch 21.9s 限速成功；快照读取非阻塞测试 | **PASS** | 已完成 |
| G02 | 7 天 stale 不能保证完整 session | canonical `sessions_full.csv`（XNYS 16:00 session，半日市排除）；严格 200 窗口逐日校验；缺失/冲突/非法 → UNKNOWN | **PASS** | 已完成 |
| G03 | 日线 midnight 与 09:45 切点比较错误 | `adjustedDaily` 改用真实 close_timestamp；单测覆盖换月日 | **PASS** | 已完成 |
| G04 | Python 最后 RTH bar 与 Go 16:00 不一致 | `rth_daily` 只取 16:00；**全历史 1,653 评价日 Go/Python 状态 100% 一致、数值逐日相等**（F01） | **PASS** | 已完成；PROVISIONAL 待复审 |
| G05 | 内嵌换月表止于 2026-09-14，新缺口不追加 | 重建 2019–2026 完整计划（21 gap/11 no-gap/1 pending）；窗口级完整性检查；`roll_gap_review.py` 历史复现 + App 端到端；12-14 pending → UNKNOWN | **PARTIAL** | owner：切换后取证审核并更新 gap/schedule |
| G06 | 失败只在成功后更新状态、重试可能失效 | `last_attempt_session` 与成功分离、10 分钟重试、旧 generation 不覆盖、新 session 未刷新 → `trend_gate_stale` | **PASS** | 已完成 |
| G07 | 2019 NQ 拼接锚点未验证 | 沿用原研究 NQ→MNQ 暖机拼接（d200 由 2020-04 起有效）；无 2017–2018/重叠合约数据 | **NOT_RUN** | 需外部数据；当前不影响 2020+ 结论 |
| E01 | 券商 STOP/GTC 跨夜、离线、真实触发未验证 | paper 仅本地结构止损；无券商书面确认/真实证据 | **BLOCKED_EXTERNAL** | owner + 券商 |
| E02 | 查询 Sellable 与发 SELL 非原子、退出竞态 | 新增单出口竞态测试（止损+定时退出仅一单）、撤单超时测试（暴露/不叠单/backoff）；real 原子只减仓无证据 | **PARTIAL** | fake PASS；real 能力 BLOCKED_EXTERNAL |
| E03 | Go 下单面向 SIMULATE，不能切 REAL | 保持 paper 隔离，未改 real adapter/未解锁账户 | **PASS**（隔离正确） | 无需整改 |
| E04 | 真实开仓资格曾被拒 | 未复核 | **BLOCKED_EXTERNAL** | owner + 券商 |
| R01 | 3.5×/50% 不是损失上限；购买力/保证金语义待核实 | safety 快照含 position/protection/pending/绑定；压力矩阵（成本/保证金/漏信号）完成；券商字段语义、强平规则未核实 | **PARTIAL** | 需真实账户只读证据 + owner 试验上限 |
| M01 | watch stop 只读、执行安全/门禁错误需显式告警 | `safety.go` 升级为 **entry interlock**；health 增 version/git_sha/run_id；ops_check/watchdog 本地告警；外部告警未接 | **PARTIAL** | 外部告警/跨主机心跳 NOT_RUN |
| F01 | Python/Go 全语义一致性 | 全历史 1653/1653 状态一致、数值相等；异常输入两端 UNKNOWN；双重复权 bug 已修 | **PASS** | PROVISIONAL 待复审 |
| F02 | 交易差异完整对账 | added 3 / removed 1 / matched 597；笔数与 PnL 桥完全对平 | **PASS** | 已完成 |
| F03 | 门禁异步全链路测试 | 退出侧 4 场景 + **入场侧 4 场景全链 PASS**（UNKNOWN/DOWN/旧UP 零开仓；当前 UP 正常下单） | **PASS** | 已完成 |
| A | 换月覆盖保护强化 | 应有季度记录缺失、历史记录删除、孤立 gap、2027Q1 未登记 → 均 UNKNOWN；Python 同步 | **PASS** | 已完成 |
| B | Parity 强化 | 状态/close/SMA 任一不一致即失败；评价日完整性校验；全精度输入统一；评价日 bar 缺失/存在不影响、重复输入幂等/冲突失败 | **PASS** | 已完成 |
| F04 | 窗口内换月完整性 | 计划/gap 完整性规则 + 4 条历史缺口补录；12-14 pending | **PASS（12-14 待审）** | owner 审核 |
| F05 | 证据整理 | 文档/矩阵/日志已更新，全部 PASS 附代码与测试定位 | **PASS** | 最终 SHA 待提交 |
| S01 | v1.2 收益非独立统计显著；隔夜归因需对照 | 未做新统计宣称；统一门禁复算如实下调至 +842.2%/−22.1%/1.77；标签保持 `WEAK_EVIDENCE`；归因对照 NOT_RUN | **PARTIAL** | 研究排序 P2，不影响工程放行 |

## 结论

- 计划中**可在本会话内完成的工程项已全部完成**（G01–G06、E03、E02/M01 的离线部分），并有测试与证据。
- **未通过项全部为外部/owner 依赖**：券商资格与原生保护（L0/L3/L4）、外部告警（L6）、12-14 换月 gap 复核（L2/L7）、前瞻观察启动（L7）、G07 数据缺失、S01 研究级验证。
- 发布决定：**PAPER_ONLY**；不得据此安排真实交易。
