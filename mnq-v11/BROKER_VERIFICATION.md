# MNQ 券商保护验收记录

2026-12-08（北京时间）。本次完成实盘账户的只读历史核查及 API 字段复核。**夜盘 GTC 和仅减仓均缺实际执行证据，实盘继续不放行。**

## 已核查

- OpenD 返回一户富途香港真实环球期货账户。只读查询了 2026-09-11 至 2026-12-08 的 `MNQ2609`、`MNQ2612`、`MNQ2703` 当日委托、历史委托和历史成交。三个代码的查询均成功，返回委托和成交均为零。另查当前三个代码的真实持仓，均为零。概要存于本机 `.research_cache/mnq_broker_protection_verification_20261208/`，Git 不保存账户标识、订单号及凭据。
- 富途 Web REST 登录刷新返回 `invalid_grant`，未调用任何账户写接口。公开文档确认持仓接口返回 `position_id`，下单时可指定持仓。文档未指明该 MNQ 持仓消失或数量不足时，普通 STOP 和 MARKET 会拒绝、缩量还是回退。显式的 `DISABLE_POSITION_OPEN` 仅适用于跟踪止损。 [REST 持仓](https://open.futunn.com/zh-cn/api/trading/account/get-positions) · [REST 下单](https://open.futunn.com/zh-cn/api/trading/trade/place-order) · [开仓类型](https://open.futunn.com/zh-cn/api/trading/naming-dictionary)
- 富途香港公开说明期货侧「卖出」可允许卖空，「平仓」默认不允许卖空。App 的 STP 界面提供 GTC。止损触发只在设定允许的时段进行。现有材料未逐合约确认 MNQ 固定止损的夜盘触发范围和客户端断开后的有效性。 [止损市价单](https://www.futuhk.com/hans/support/topic2_551from_platform%3D1%26%26lang%3Den-us)
- OpenD 模拟仅有市价单、限价单和 DAY。公开 Web 模拟下单文档同样列市价、限价，有效期默认为当日。开发者门户介绍了沙盒，公开资料未找到可复刻该账户固定 STOP/GTC、按持仓 ID 平仓和期货夜盘触发的独立 UAT 权限及试验说明。 [OpenD 模拟规则](https://openapi.futunn.com/futu-api-doc/qa/trade.html) · [Web 模拟下单](https://open.moomoo.com/api/sim-trade/input-order) · [富途开发者门户](https://open.futunn.com/zh-cn)

## 放行用例

优先请富途提供等效 UAT、可核验的回报样例或书面确认，并确认回复适用于富途香港环球期货、具体 MNQ 月合约和所选 API 通道。不要把生产环境的无仓 SELL 当作安全试验。

| 用例 | 需要记录 | 通过条件 |
|---|---|---|
| GTC 跨期货交易日且夜盘触发 | 固定 STOP/GTC 受理回读、交易日切换前后的订单状态、App/OpenD 和策略客户端均离线的时间、夜盘触发或成交回报及仓位 | 同一保护跨 Globex 交易日有效，客户端离线期间在适用期货夜盘触发。能关联成交时观察到多仓减少。 |
| 指定仓位已归零 | 原持仓 ID、归零时间及对应成交回报、引用该 ID 的定时 MARKET 响应、已挂 STOP 若随后触发的结果和最终持仓 | 两种退出均拒绝或保持零成交，只减仓且没有新增空头。 |
| 指定仓位部分减少，且两条退出路径相遇 | 减仓前后持仓、两条订单的受理和终态、累计成交量和最终持仓 | 券商拒绝超额或按剩余数量成交，两个出口累计最多减掉已有多仓。 |

给富途期货/API 技术支持的两条核心问题已保存至本机证据目录。普通实盘交易不属于本次只读核查，本次未解锁、下单、改单、撤单或联系第三方。

## Review

已核对九次委托/成交查询的成功及零记录、三个指定合约的当前仓位、Web REST 登录失败与公开文档的字段边界。未取得能验证夜盘触发与仅减仓的券商侧订单证据。本地代码、二进制、LaunchAgent 及模拟账户配置保持原样。本次交付为核查结果与即用验收条件。
