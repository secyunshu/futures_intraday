# F04：200 日窗口内换月价差完整性（2026-12-12）

## 审查发现

对冻结拼接（NQ 2019→MNQ）重新做审计后，发现旧 `roll_gaps.csv`（只含 2022-09 起 17 次）遗漏了
**2019–2020 的 4 次有实跳变的换月**：

| 换月 | 超额缺口 | 幅度 |
|---|---:|---:|
| 2019-03-11 | +25.329738 | 0.361% |
| 2019-06-19 | +27.582989 | 0.361% |
| 2019-12-18 | +32.616637 | 0.380% |
| 2020-03-16 | +208.545010 | 2.626% |

已写入 `mnq-v11/roll_gaps.csv`（全精度，21 行），并由 `roll_schedule.csv`（33 行）记录每次季度切换：
**21 reviewed_gap / 11 reviewed_no_gap / 1 pending（2026-12-14）**。

影响：这些缺口位于所有当前 2026 评价窗口之前，对窗口内 close 与 SMA200 施加同一常数，**方向不变**；
历史上 2020 窗口包含 2019-12-18 切点，门禁状态经逐日比对仍与旧口径差异 9/1653 天（不变）。
12-14 之后的窗口包含 pending 切换，门禁将保持 UNKNOWN。

## Go 侧强制规则（`checkRollCoverage`）

- 对 windowStart < switch ≤ D 的每条 **已审核计划**：
  - `pending` → UNKNOWN（owner 未审核，禁止新仓）；
  - `reviewed_gap` → `roll_gaps.csv` 必须有且只有该日一条（缺失 → UNKNOWN）；
  - `reviewed_no_gap` → 不得出现 gap 行（出现 → UNKNOWN）。
- 计划必须覆盖 windowStart，否则 UNKNOWN；gaps 必须严格递增、无重复、有限值。
- 12-14 实际切换：以 provider 实际切换时间和原始行情为准，用 `roll_gap_review.py --date 2026-12-14 --fetch`
  取证 → owner 审核 → 同时更新 `roll_gaps.csv` 与 `roll_schedule.csv`（status=reviewed_gap）→ 门禁解锁。
- **禁止自动接受未审核 gap**；复核前保持 UNKNOWN。

## 2026-12-14 换月复核（任务 B，2026-12-14 23:20 ET）

- **实际切换确认**：主连 12-11 16:00 收盘 26317.25 = MNQ2612 收盘；12-14 09:45 开盘 26641.75 = MNQ2703 开盘；
  12-14 16:00 收盘 26238.00 = MNQ2703 收盘 → provider 于 2026-12-14 开盘切换至 2703。
- **QQQ 基准**：12-11 收盘 640.57 → 12-14 开盘 641.58，+0.1577%。
- **超额缺口**：`(2703_open − 2612_close) − 2612_close × QQQ_ret = 283.005046`（1.075359%）。
  与 2026 年历次已审核超额（+211.29 / +309.37 / +283.24）同量级、符号合理。
- **更新**：`roll_gaps.csv` 追加 `2026-12-14,283.0050462869`（22 行）；`roll_schedule.csv` 2026-12-14
  `pending → reviewed_gap`（32 行：22 reviewed_gap / 10 reviewed_no_gap）；fixture 已按新表重建。

## 验收

- Go 单测：窗口内 reviewed_gap 缺失 → UNKNOWN；reviewed_no_gap 意外 gap → UNKNOWN；pending → UNKNOWN；
  已审核 2026-12-14 通过且门禁可计算（均 PASS；pending 用注入副本测试）。
- 12-14 真实切换证据：**已复核并更新**（见上）。
