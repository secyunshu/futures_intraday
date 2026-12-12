# 运维与故障处置手册（PAPER 阶段）

原则：有持仓、未知单或保护不完整时，**不得**直接重启/换 binary/删 runtime。任何真实账户手工操作须 owner 明确授权并核对券商状态。

## 状态检查
- `health.json`：`status`、`safety.blocked/reasons`、`trend_gate.valid/session/up`、`pending_order`、`run_id`、`git_sha`
- `watch.json`：滑点、回撤、SPY 相对（只读研究指标，不阻断交易）
- `runtime/trend_gate.json`：门禁快照（含 provenance 版本）
- 日志事件：`safety_state`、`trend_gate_blocked/unknown/stale`、`contract_rolled`、`reconcile` 相关错误

## 故障处置
1. **门禁 UNKNOWN/STALE**：正常现象时继续运行（只拦新仓）；检查日线数据/换月 gap 表；禁用手工绕过。
2. **未知回执/挂单超时**：不重发；`status` 看 pending；按 engine 的 reconcile 修复；必要时只读对账，禁止手工改 state.json。
3. **保护缺失（position 有仓、stop 缺失）**：立即告警；运行中的本地止损路径必须保留；不得把未确认券商挂单当保护。
4. **行情断流/OpenD 掉线**：禁止新开仓；已有仓位的退出按既有 repair 路径；不要盲目重启。
5. **换月**：先确认旧合约平仓/无挂单/保护状态；切换后更新 `roll_gaps.csv`（需复核证据）并记录版本。
6. **磁盘/日志故障**：health/write 失败可见；不得无限阻塞退出。
7. **主机离线**：需独立 watchdog（未接入，L6 未通过）。

## 回滚
- 仅安全状态（平仓、无未知单、保护完整）且 owner 授权时进行；保留同一持仓/订单身份与 state schema 兼容。
- 回滚后重新跑 doctor、确认 gate provenance，并记录 run_id 变更；观察期是否重计由验收方判定。
