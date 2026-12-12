# WP2：换月复权与 Python/Go 一致性（2026-12-12）

## 变更

- **G04 修复**：`research/trend_direction_20261211/prepare_trend_data.py::rth_daily` 改为
  - 只取每个 session 的 **16:00:00 bar**；半日市（无 16:00）与 CME-only session 排除；
  - 同一 session 多个 16:00 bar 且价格不同 → 失败（不再静默取最后一个）；
  - 旧实现（窗口内最后一根）保留在历史报告里，未覆写原结果。
- **G03 修复**：Go `adjustedDaily` 用真实 `close_timestamp` 与 09:45 换月切点比较（换月日收盘不再被多调整）。
- **G05 修复**：`roll_gaps.csv` 恢复全精度（原 6 位小数导致 Go/Python 复权差 ~1e-5 点）；
  门禁增加 **roll coverage fail-closed**：若评价 session 已到下一个季度主连切换日（表最后一条 +3 个月，日历推导）
  而 gap 表无该 switch 的已审核 gap，则 **UNKNOWN**（`roll gap table ends at ... and has no reviewed gap for ...`）。
  版本号改为由内嵌文件字节 SHA-256 派生（`cal-…` / `roll-…`），任何编辑都会改变 provenance。
- **G02 续**：`sessions_full.csv`（XNYS 完整 16:00 session，2018-01-02…2027-12-10）作为 canonical 日历，替换 7 天 stale 判断。

## 独立 Oracle / fixture

- 生成脚本：`research/live_readiness_20261212/build_gate_fixture.py`
- 输入：`data/mnq_15m_full.csv`（许可数据，本地；仅派生 334 行小 fixture 入库）、`mnq-v11/sessions_full.csv`、`research/trend_lab/results/audit/out/roll_dates_rth.csv`
- 输出：`mnq-v11/testdata/gate_daily_fixture.csv`（session, close_time, raw_close）、
  `mnq-v11/testdata/gate_expected.csv`（evaluation_session, expected_as_of, close, sma200, delta, state, data_hash）
- 冻结口径：D 之前 200 个 canonical session、16:00 close、close<09:45 切点复权、相等→DOWN
- 覆盖窗口：2025-08-01…2026-12-02；**134 个评价日**（UP 115 / DOWN 19）

## 验证

```bash
cd mnq-v11 && go test -race -run 'TestGateFixtureParity|TestRollCoverage|TestCalendar|TestWorker|TestComputeGate|TestCollect|TestConcurrent' ./...
```

- `TestGateFixtureParity`：Go 与 Python Oracle 在 134 个评价日上 **close/sma200/delta 差 < 1e-6、state 100% 一致、data_hash 逐日一致** → PASS
- `TestRollCoverageFailsClosedAtUnreviewedSwitch`：2026-12-11 通过、2026-12-14 UNKNOWN → PASS
- 全量 `go vet` + `go test -race ./...` PASS（2.6s）
- 真实数据路径（OpenD/App 已获授权启动，端口 11111/11112/22222）：
  - 历史拉取在限速（700ms/请求，21.9s）下成功；
  - 评价 session = **2026-12-14**（周六判定下一 session），因缺 2026-12-14 主连切换 gap → **UNKNOWN（fail closed）**，reason 已记录。这是预期的 G05 行为：该 gap 需在切换发生后用新旧合约数据复核并更新 `roll_gaps.csv`（owner review）。
  - `doctor` 仍因盘后无新鲜 tick（stale quote 12h+）不通过；这是市场闭市时的预期行为，非门禁缺陷。

## 未完成

- G07（2019 NQ 拼接锚点）：本地无 2017–2018 数据/重叠合约，无法验证 → **NOT_RUN**。
- 换月实际数据证据（12-14 switch）需在切换日采集并复核 gap → **BLOCKED_OWNER/DATA**。
- 旧口径差异清单（半日市、复权边界）需在 WP5 统一门禁重跑中逐日归因。
