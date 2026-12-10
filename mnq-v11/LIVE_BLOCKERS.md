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
- 账户：真实期货账户（FUTUSECURITIES，账户 ID 已脱敏），资金 0，无持仓。

## 2. GTC 止损：各通道支持情况（2026-12-10 重测，结论已修正）

**此前本条测错了账户。** Python SDK 的 `OpenSecTradeContext` 只能看到证券账户，
看不到期货账户；必须用 **`OpenFutureTradeContext`**。期货账户实测为：

| 账户 | ID | 环境 | 资金 |
|---|---|---|---|
| 期货真实 | 281756476471301405 | REAL | **$0** |
| 期货模拟（US，程序在用） | 21536878 | SIMULATE | $49,795.64 |
| 期货模拟 HK/SG/JP | 13679094 / 13679096 / 13679097 | SIMULATE | — |
| 证券模拟（此前误测） | 13679089 | SIMULATE | STOCK_AND_OPTION，**不支持期货** |

### 实测矩阵

| 通道 | STOP+DAY | STOP+GTC | STOP_LIMIT+GTC | LIMIT+GTC | MARKET+GTC |
|---|---|---|---|---|---|
| **US 期货模拟 21536878** | ❌ 美国市场期货不支持止损市价单 | ❌ 模拟交易不支持多日有效订单 | ❌ 同左 | ❌ 同左 | ❌ 同左 |
| **期货真实 281756476471301405** | ✅ 受理 | ✅ **受理，`time_in_force` 正确记录为 GTC** | ✅ 受理 | 未测 | 未测 |

### 结论修正

1. **不是 IP 问题。** 模拟盘的拒绝原因是两条平台限制：期货模拟**完全不支持多日有效订单**，
   且美国期货在模拟环境**不支持 STOP / STOP_LIMIT 任何期限**（只有限价、市价可用）。
2. **真实期货账户接受 STOP + GTC**，与早先 REST 通道的结论一致，本次由 OpenD SDK 直接复核。
   此前"模拟盘不支持 → 无法证明 GTC"的推论**不再成立**：模拟盘根本测不了这件事。
3. **真实 GTC 单停在 `WAITING_SUBMIT`**，观察 18 秒未推进到 `SUBMITTED`，随后已撤销。
   最可能是**期货账户资金为 $0、无法完成保证金校验**，而非 TIF 被拒。
4. 因此，验证 GTC 的真实阻断项是 **给期货账户入金**（当前 $0），不是 GTC 支持性，也不是 IP。

### 仍需入金后才能验证的部分

- 挂单是否真正进入 `SUBMITTED` 并在**跨交易日**保留；
- 客户端离线 / 重连后券商侧是否继续监控；
- 监管限制（errcode 108100188）针对**开仓**；保护性 SELL 止损属于**平仓**，预期不被拦，
  但需在持仓状态下实测确认。

### 复现要点

```python
from futu import OpenFutureTradeContext
trd = OpenFutureTradeContext(host='127.0.0.1', port=11112, security_firm=SecurityFirm.FUTUSECURITIES)
trd.place_order(price=0.0, qty=1, code="US.MNQ2612", trd_side=TrdSide.SELL,
                order_type=OrderType.STOP, trd_env=TrdEnv.REAL, acc_id=281756476471301405,
                aux_price=20010.0, time_in_force=TimeInForce.GTC)
```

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
- 实测：`acctradinginfo` 对 `US.MNQ2612` 返回 200 与保证金；REST 模拟交易可对模拟期货账户（market_id=11）成交。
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
