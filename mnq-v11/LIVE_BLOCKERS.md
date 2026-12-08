# MNQ v1.1 实盘放行阻断项（2026-12-08 实测）

模拟盘保持停机。以下均为当日实测结果，不是推测。

## 1. 监管限制：中国大陆不能开仓（阻断级）

REST 真实账户下单返回：

```
errcode 108100188
Due to regulatory requirements, you are currently located in China mainland
and cannot open new positions.
```

- 触发条件：近价限价单（GTC 与 DAY 均触发），远价单先被价格距离校验拦截。
- 参考：https://www.futuhk.com/support/topic2_2380
- 影响：**当前位置用真实账户开新仓不可行**，与 GTC、策略、程序无关。
- 账户：`281756476471301405`（FUTUSECURITIES 期货，真实），资金 0，无持仓。

## 2. GTC 止损：各通道支持情况

| 通道 | 结果 | 依据 |
|---|---|---|
| OpenD 模拟 | ❌ 拒绝 | `模拟交易不支持多日有效订单`（止损单与市价单均如此） |
| OpenD 真实 | 未验证 | 账户受监管限制，且程序只接受 trdEnv=0 |
| REST 模拟 | ❌ 不支持 | 文档：`order_type` 仅 1=限价/3=市价；`time_in_force` 只读固定 DAY |
| REST 真实 | ✅ **参数被接受** | `STOP` + `aux_price` + `time_in_force=GTC` 走到 `need_order_confirm`（购买力不足），未报 TIF 不支持；同参数下 DAY 与 GTC 返回一致 |

结论：**REST 真实通道在参数层支持美期 GTC 止损**；但"挂单真实生效并跨日保留"仍需入金后确认下单才能验证。程序当前只发 `orderMarket + timeInForce=0(DAY)`，未使用该能力。

**App UI 佐证（2026-12-08 19:06 截图）**：牛牛 App 的 MNQ2612 下单面板中，类型「止损限价单」的「期限」下拉提供三档——当日有效 / 指定日期前有效 / **撤前有效（GTC）**，且可选中。说明富途 App 后端接受美期止损单的 GTC 期限，与 REST 探针结论一致。

未解的只剩一点：挂单后**是否跨交易日保留、客户端离线/重连后是否仍在**。这需要真实入金 + 合规地点下单后隔夜观察。

注意：保护性止损建议用「止损单」（触发后市价）而非「止损限价单」，后者在跳空穿过限价时不成交。需确认切换成「止损单」后 GTC 是否仍可选。

## 3. 保证金远高于早先假设

`GET /api/v1.0/accounts/{acc}/acctradinginfo?code=US.MNQ2612&order_type=STOP`：

```
long_required_im:  5539.547
short_required_im: 5225.74
```

- 早先按 $2,500/手 估算；**实际约 $5,540/手**（2.2 倍）。
- $50k 账户：1 手 11.1%、2 手 22.2%、3 手 33.2% 保证金占用。
- 尚需向券商确认该字段是否为初始保证金、是否含隔夜加成。

## 4. REST 支持美期（与官方能力表不符）

- 官方 Trading Capabilities 表标注 `US Futures = —`；
- 实测：`acctradinginfo` 对 `US.MNQ2612` 返回 200 与保证金；REST 模拟交易可对账户 `21536878`（market_id=11）成交。
- 结论：能力表与实测矛盾，以实测为准。

## 5. 执行成本实测（各一次，非统计分布）

| 渠道 | 买入 | 卖出 | 往返 |
|---|---:|---:|---:|
| REST 模拟 | 26,602.50 | 26,602.00 | −0.50 点 |
| OpenD 模拟（SDK） | 26,634.50 | 26,633.75 | −0.75 点 |
| 回测假设 | — | — | −0.50 点 |

均为隔夜时段、单样本；RTH 分布由后台采样器采集（点差 + 逐笔年龄）。

## 6. 换月预检（已修复 2026-12-08）

原实现：`readyForRoll()` 复用交易路径的 `fresh()`（≤10 秒），而下一季合约在薄时段每 30–90 秒才成交一次，导致预检反复失败。演习实测曾出现 `rollover_blocked: stale or future quote 1m35s / 1m55s`，约 41 秒后才成功。

修复：
- 新增 `freshWithin()`，交易路径继续用 `quoteMaxAge = 10s`，换月预检用 `rollQuoteMaxAge = 2m`；
- `App` 增加 `Timeout` 字段，换月预检单独用 10 秒预算（交易路径仍为 3 秒），避免薄合约 `get-ticker` 被超时杀掉；
- 新增 3 项测试覆盖阈值分离、超龄/未来时间拒绝、空值与非法价拒绝。

验收：三次强制换月演习均为 **rolled=1, blocked=0**（此前为 blocked 多次 + 41 秒延迟）。

## 7. 只减仓无协议支持

- `TrdSide` 注释："客户端下单只传 Buy 或 Sell 即可，SELL_SHORT / BUY_BACK 服务器可能会传回"；
- 实测：空仓 + SELL 自动转为卖空（服务端原话），无法阻止反向开仓；
- `position_id` 仅日本券商；REST 的 `position_id` 以 forex 平仓为必填场景。
- 现有保护仅为发单前 `Sellable == 持仓数量` 校验。

## 复现

脚本与日志在 `.research_cache/mnq_v11_live_checks_20261208/`（token.json 权限 600，不入库）。
