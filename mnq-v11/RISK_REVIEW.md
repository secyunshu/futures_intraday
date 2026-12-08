# MNQ v1.1 组合熔断与券商保护复核

2026-12-08。模拟盘保持停机。实盘保护仍有券商行为验收门槛。

## 组合回撤

采用已观察到的 USD 账户总净值高水位。每约 15 秒用独立 OpenD 只读连接请求刷新。当前净值较峰值跌到 15% 时将熔断时间持久写入账户绑定状态，禁止新买，撤掉可识别的未完成买单余量。已有持仓按原止损和 09:30 定时退出。熔断在反弹、重启及换月后延续。首次有效净值作为起点，缺失、错误币种、过时或持久写入失败均禁止开仓。按账户总净值，不对入金出金做自动还原。 [查询账户资金](https://openapi.futunn.com/futu-api-doc/trade/get-funds.html)

5 万美元、2020-04-27 至 2026-12-04、09:30 定时退出的原生 Backtrader 诊断，以每根 15 分钟账本权益采样。滑点 0.25 点/边、佣金 $1.25/边。触发后未安排人工复位。

| 口径 | 无熔断回撤 | 启用熔断后的日末回撤 | 熔断后全段年化 | 启用后交易笔数 |
|---|---:|---:|---:|---:|
| 固定一手 | 4.46% | 4.46% | 7.92% | 735 |
| 2.5× 名义 | 26.78% | 15.15% | 20.02% | 221 |
| 3× 名义 | 31.49% | 17.96% | 24.72% | 221 |

两个杠杆账户均在美东 2022-02-27 18:15 窗口触发。熔断只停止开新仓，隔夜跳空及剩余持仓会使回撤超过门槛。历史模型与纸面券商实际账户采样频率不同，证据在本机 `.research_cache/mnq_v11_equity_protection_20261208/risk.csv`。六个原生账户逐根对账误差为 $0。

## 夜盘 GTC 与只减仓

账户只读核查及放行用例见 [券商保护验收记录](BROKER_VERIFICATION.md)。

- OpenD 公开协议支持实盘美期期货 STOP，另有 GTC 定义。OpenD 下单字段中的 `session` 适用于美股，`positionID` 标注用于日本券商。富途 App 的 MNQ 卖出 STP 期限菜单可选 GTC，实际夜盘触发及是否在客户端退出后继续由券商监控待证。 [OpenD 实盘订单支持](https://openapi.futunn.com/futu-api-doc/qa/trade.html) · [OpenD 下单字段](https://openapi.futunn.com/futu-api-doc/trade/place-order.html)
- 富途 **Web REST** 下单文档有可用于指定平仓的 `position_id`，可作为改善止损和定时退出的候选。文档中的 `position_open_type=DISABLE_POSITION_OPEN` 仅适用于跟踪止损。本策略保留固定止损，停止单的候选为 STOP/GTC，定时退出的候选为 MARKET/DAY，均显式指定持仓 ID。 [Web REST 下单](https://open.futunn.com/zh-cn/api/trading/trade/place-order) · [枚举定义](https://open.futunn.com/zh-cn/api/trading/naming-dictionary)
- 离线预览可用 `bin/mnq-v11 protection-plan --contract US.MNQ2703 --position-id 123456 --contracts 2 --stop-price 26100.25`。示例 ID 和价格为测试值。该命令无网络读取或发送订单的路径。实际两个订单不应盲目并发。09:30 应先判断同一个 GTC 是否正在触发、已成交或已取消，再核对持仓 ID 和剩余数量。
- 放行证据需要券商确认或等效可验证记录。固定止损单应持久跨期货交易日，客户端离线后仍能在期货夜盘触发。指定的 MNQ 持仓已平或数量不足时，固定 STOP 的延迟触发及 MARKET 都必须只减仓，拒绝或仅成交剩余量，不能开空。REST 字段的文字描述尚不足以确认具体账户在竞争和部分成交下的行为。

## Review

- 改动包含 Go 账户净值熔断和后台只读采样、CLI 离线候选生成、测试与运行说明。调度和实盘环境没有启动。
- 通过 27 项主测试及其中两个模拟资金协议回包的子测试、go vet、离线编译；通过实际 OpenD 验证 SIMULATE 期货账户 USD 净值，并写入隔离临时目录做基线验证。历史复算、保护计划离线输出及单独的实际只读记录保存在本机 `.research_cache/mnq_v11_equity_protection_20261208/`。
- 实盘鉴权与授权、真实 GTC 夜盘触发、不存在持仓时的券商拒绝、部分成交后保护单调整及实盘接口并发均未验证。本次没有实盘订单或模式变更。可交付为模拟熔断及实盘验证准备，实盘维持不放行。
