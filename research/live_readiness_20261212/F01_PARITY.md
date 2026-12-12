# F01：Python/Go 门禁完整语义一致性（2026-12-12）

## 口径（两端同一份输入）

- 评价日 D：canonical XNYS 日历上第一个 ≥ 当天的 session；
- 严格使用 D 之前的 **200 个 canonical 完整 session**（16:00 close），任一缺失 → UNKNOWN，禁止向前补取；
- 换月调整：真实 16:00 close_timestamp < 09:45 切点；gaps 使用 `mnq-v11/roll_gaps.csv`（21 行全精度）；
- 换月覆盖：`roll_schedule.csv` 中 windowStart < switch ≤ D 的每条必须有正确状态（pending → UNKNOWN）；
- 有限正价；tri-state **UP / DOWN（相等）/ UNKNOWN**；D 日收盘不参与门禁。

## 全历史逐日比对（核心验收）

命令：

```bash
python research/live_readiness_20261212/f01_parity.py
```

结果（`f01_parity_summary.json`）：

| 项 | 值 |
|---|---|
| 评价 session 数 | **1,653**（2020-04-27…2026-12-10） |
| Go/Python 状态一致 | **1,653 / 1,653** |
| UP / DOWN / UNKNOWN | 1299 / 354 / 0（两端相同） |
| close / SMA200 数值一致 | 是（<1e-6，输入对齐后逐日相等） |
| 差异日期 | 无 |

脚本 `f01_parity.py` 让 Go 通过 `gate_dump_test.go`（env 守卫）输出逐日状态，Python 用独立 `gate_oracle.py` 复算；
两端读取同一 CSV（2 位小数 fixture）因此数值可逐位比较。

## 异常输入（跨语言）

`f01_cases.py` 与 Go 单测（`gate_test.go`）覆盖：缺失最新 session、缺失中间 session、非法/非有限价格、
未审核换月 → UNKNOWN；相等 → DOWN；正常数据 → UP/DOWN。全部通过。

## F01 过程中发现并修正的问题

1. **双重复权**：旧 `run_v12_unified.canonical_daily()` 先用 17 行表预调整日线，oracle 又用 21 行 gap 表调整一次。
   现改为 **raw splice + oracle 单点调整**；中间结果（如 +679.7%）作废，最终复算见 RESULTS.md。
2. **gap 表口径**：oracle/fixture 统一读取 `mnq-v11/roll_gaps.csv`（而非研究审计表），与 Go 一致。
3. **交易差异归因错误**：见 F02（旧文档"新增 1 笔、删除 1 笔"不准确）。

## 数据/版本

- 15m：`data/nq_15m_2019_2020.csv` + MNQ 缓存（splice，raw）
- 日历 `mnq-v11/sessions_full.csv` SHA-256 `2ed8495f…`
- gaps/schedule SHA-256 见 `manifest.json`
- Go gate 版本字符串：`cal-…` / `roll-…` / `sched-…`（由内嵌字节派生）
