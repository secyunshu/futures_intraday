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

## 验收

- Go 单测：窗口内 reviewed_gap 缺失 → UNKNOWN；reviewed_no_gap 意外 gap → UNKNOWN；pending → UNKNOWN（均 PASS）。
- 12-14 真实切换证据：**NOT_RUN**（等切换日数据与 owner 审核）。
