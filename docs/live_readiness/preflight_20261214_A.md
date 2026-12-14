# 12-14 换月日盘中预检（任务 A，2026-12-14 09:35 ET）

## 现状快照（只读）

- 时间：2026-12-14 09:35 ET；main HEAD `2a8e058`（合并 `1778d95` 之后另有一项离线研究提交）
- **PAPER 服务已在运行**：LaunchAgent `local.trades.mnq-v11-paper`，PID 1786，于 07:21 ET 启动（run_id `20261214T072141-1786`）
- 运行命令（plist）：`run --paper --contract US.MNQ2612 --entry-until 2026-12-10 --roll-to US.MNQ2703 --roll-on 2026-12-14`
- 已按计划在 09:00 ET 换月至 **US.MNQ2703**（health.contract=MNQ2703，state.contract=MNQ2703）
- 账户/状态：空仓、无挂单（`pending_order=false`，`managed_quantity=0`），ticker stream 正常，权益 $49,785.90
- **门禁 UNKNOWN（预期）**：`roll gap table ends at 2026-09-14 and has no reviewed gap for the 2026-12-14 switch` → `safety.blocked=true`，禁止新开仓
- 市场状态：开盘后 5 分钟、首根可评估 bar 为 10:30 ET（当前 `waiting_for_bar`，last_processed_bar 空）

## 预检结果

- `./bin/mnq-v11 doctor`：**失败，且仅因门禁**（`trend gate preflight failed: validate: roll gap table ends at 2026-09-14 ...`）。
  账户平仓/无工作委托/行情等其他条件通过；这是 12-14 换月 gap 尚未审核的**预期状态**。
- **重要差异**：正在运行的是 **旧构建** binary（git_sha `02833af`，构建于 12-12 18:31，早于 F01/A/B/F03/F04 最终修复），
  其内嵌 roll 表止于 2026-09-14，且不支持新的 roll_schedule 窗口完整性检查。
  **必须在任务 B 中：更新 gap → 用 main 最新代码重编译 → 重启 LaunchAgent 加载新 binary 与更新后的内嵌表**。
- 未发现持仓、未知挂单或异常发单；**未停止/未重复启动服务**（旧进程空仓且被 UNKNOWN 门禁阻断，无交易风险）。

## 换月与 2703 参数推导

- 2703 到期月 2027-03；`rollDate(2027-03)=2027-03-15`（周一）→ `--roll-on 2027-03-15`，`--roll-to US.MNQ2706`
- `validateCutoff` 要求 `entry-until` 的下一现金开盘严格早于 roll：2027-03-11（周四）→ 下一开盘 03-12 09:30 < 03-15 09:00 ✓；
  2027-03-12 不满足。因此 2703 参数应为 `--contract US.MNQ2703 --entry-until 2027-03-11 --roll-to US.MNQ2706 --roll-on 2027-03-15`（启动前仍用二进制参数校验确认）。

## 任务 B 待办（05:10 北京 / 16:10 ET）

1. `roll_gap_review.py --date 2026-12-14 --fetch` → 审核 gap 证据
2. 更新 `roll_gaps.csv` + `roll_schedule.csv`（2026-12-14 pending → reviewed_gap）
3. 重编译 main（含 A/B/F01/F03/F04 修复）；记录 binary SHA 与 cal-/roll-/sched- 版本
4. `go vet` + `go test -race` + fixture parity/roll 测试
5. 确认空仓/无挂单 → 更新 LaunchAgent plist 为 2703 参数 → `bootout` + `bootstrap` 重启 → 验证新 git_sha 与 `gate valid=true`
6. 写证据、commit/push、飞书摘要
