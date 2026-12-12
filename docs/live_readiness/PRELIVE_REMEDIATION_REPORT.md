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
- 12-14 实际 switch gap 需切换后采集复核 → **BLOCKED_OWNER/DATA**。

## WP3–WP6 — NOT_RUN（后续按顺序）

| WP | 状态 | 备注 |
|---|---|---|
| WP2 换月/Parity | NOT_RUN | G03 已提前修正，需独立 Oracle 与 fixture 对照 |
| WP3 实盘执行 | BLOCKED_EXTERNAL | 券商资格/原生保护无证据；未改动 real adapter |
| WP4 风控/可观测 | NOT_RUN | 已有基础健康字段，待联锁与告警演练 |
| WP5 回测复现/压力 | NOT_RUN | 待统一门禁后重跑 |
| WP6 前瞻/放行 | NOT_RUN | 两份观察协议待统一，L0–L8 未满足 |

## 结论

WP0 PASS；WP1 代码与离线测试 PASS、真实行情 BLOCKED_EXTERNAL；冻结策略参数零改动。发布决定：**PAPER_ONLY**。
