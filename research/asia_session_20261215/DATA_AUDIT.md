# 数据、日历、合约、时钟、成本与 PIT 审计（round-14 重做）

## 1. 数据范围/来源（不变的条件性边界）

| 市场 | 标的/缓存 | 15m 范围（本地） | 行数 | 用途 |
|---|---|---|---:|---|
| MNQ | `feed_MNQ`（旧 crossmarket/R8） | 2020-04-27..2026-12-10 ET | 156,315 | MNQ 基准/M/P |
| OSE | `JP.NK225Mmain_15m`（旧 nikkei 缓存，Futu） | 2021-06-01..2026-12-12 JST | 112,325 | 亚洲 OSE |
| MHI | `HK_MHImain_15m`（旧 crossmarket，Futu） | 2020-01-01..2026-12-12 HKT | 109,076 | 亚洲 MHI |
| CN | `SG_CNmain_15m`（旧 crossmarket，Futu） | 2020-10-01..2026-12-12 SGT | 126,840 | 亚洲 CN |
| FX | 旧 `USDJPY_day.csv` | 2017..2026 | — | OSE PIT 折算 |

**主连/实际合约**：实际逐月合约 2021–2025 不可得（富途仅 2026 部分合约：`JP.NK225M2703/2706/2709`、`HK.MHI2703`、`SG.CN2703` 等 15m 部分）；本轮按计划用 **main continuous + 旧 `is_roll_excluded` 展期代理**，未逐月核验代码/LTD/结算/换月；**条件性研究，不是实证通过**。`.research_cache/asia_session_20261215/data/actual_contract_probe.json` 留证。

## 2. 本轮日历修正：现金休市/公告半日/零量/退出独立性

旧 `shock_schedule.py` L18–21 用旧 `n_rth < expected` 判半日，是**前视**（用了当日午后完整度），且只用期货会话，漏掉“期货仍有行情、当地现金休市”的日期。旧 `eligible=False` 但旧 `trade_ok=True` 的 **OSE 2 / CN 9** 逐项如下（本轮全部 `allowed=False`、`signal_ok=False`、`trade_ok=False`，且**不进 q**）：

| 市场 | 本地日期 | 现金事件（exchange_calendars） | 旧 eligible / 旧 n_rth | 本轮 |
|---|---|---|---|---|
| OSE | 2023-01-03 | XTKS 新年休市 | False / 26 | allowed=False |
| OSE | 2026-02-23 | XTKS 天皇诞辰休市 | False / 26 | allowed=False |
| CN | 2021-09-20 | XSHG 中秋节休市 | False / 30 | allowed=False |
| CN | 2022-01-03 | XSHG 元旦休市 | False / 30 | allowed=False |
| CN | 2022-06-03 | XSHG 端午节休市 | False / 30 | allowed=False |
| CN | 2023-09-29 | XSHG 中秋节休市 | False / 30 | allowed=False |
| CN | 2024-10-02 | XSHG 国庆休市 | False / 30 | allowed=False |
| CN | 2024-10-03 | XSHG 国庆休市 | False / 30 | allowed=False |
| CN | 2024-10-04 | XSHG 国庆休市 | False / 30 | allowed=False |
| CN | 2025-06-02 | XSHG 端午节休市 | False / 30 | allowed=False |
| CN | 2025-10-02 | XSHG 国庆休市 | False / 30 | allowed=False |

- **新日历**：`XTKS`（OSE）/`XHKG`（MHI）/`XSHG`（CN，沪深共同开市日代理；未单独取 XSHE，假设沪深节假日一致）；`sessions` 判现金休市，`early_closes` 判公告半日。
- **公告半日**：`XHKG early_closes` 10 日（2021-12-24、2021-12-31、2022-01-31、2024-02-09、2024-12-24、2024-12-31、2025-01-28、2025-12-24、2025-12-31、2026-02-16）；全部 `allowed=False`。XTKS/XSHG 无 early_closes；仍以缺 K/零量处理其它数据阻断。
- **旧 `n_rth` 仅作历史审计对照，不再作 halfday 条件**；旧 `eligible` 也不作早盘条件。现金假日不入 q、不出信号/成交；**不能用退出 bar 存在筛信号/订单**（`trade_ok` 只依赖 wait+entry；`exit_available` 单列）。
- **零量**：MHI 观察窗零量 28 根，集中于 **2021-06-28、2022-08-25、2023-10-09、2024-09-06**（旧 n_rth/eligible 之外的零量数据阻断；不是现金假日）；这些日 `obs_ok=False`、不进入 q、不信号。OSE/CN 窗口 15m 观察/等待/入场/退出无零量。
- **开盘错位**：每根观察/等待/入场/退出 K 的 `dt_et` 必须等于由其本地结束标签 + IANA 时区（含 DST）算出的目标 ET 时间；不等则 `obs_ok/entry_available/exit_available=False`；测试构造 5 分钟错位验证。
- **退出缺失/零量**：若 exit bar 缺失或 volume=0，信号/入场仍有效；引擎在目标时点之后的**首个正量、对齐、可交易 bar** 退出，并记 `SHOCK_DELAYED_EXIT` / `SHOCK_EXIT_ZERO_VOLUME_WAIT`；测试用真实 MHI 数据删除/置零 exit bar 验证“入场不变、退出延期”。本轮全样本 771 个信号 `exit_available=True`，但回归已覆盖缺失/零量路径。
- **旧 `eligible` 对照**：MHI 0 例；OSE 2、CN 9 全部为现金休市（上表），不是半日或退出缺失。

## 3. 时钟与目标窗口（不变）

- OSE：观察 08:00–09:00 北京=09:00–10:00 JST（结束 09:15/09:30/09:45/10:00）；信号 10:00 JST；等 15m；入场 10:15 JST（结束 10:30）；退出 11:00 JST（结束 11:15）；持 45m。
- MHI：观察 09:30–10:30 HKT（结束 09:45/10:00/10:15/10:30）；信号 10:30；入场 10:45（结束 11:00）；退出 11:30（结束 11:45）；持 45m。
- CN：09:30–10:30 SGT，同 MHI。
- 结束标签→本地时区→ET（America/New_York，含 DST）。目标时间由本地日期+标签独立计算，**不依赖 exit bar 是否存在**。
- 未核：逐日台风/临时停市/半日公告（除 XHKG early_closes）、MHI 2026-07-20 夜盘调整（早盘窗口不受影响）、A50 tick 历史变更。

## 4. 成本、保证金、外汇（条件性）

- 亚洲 **$3/边全费假设**；MNQ 沿用 R8 1.25/边；**1 tick 不利滑点**；**亚洲所有成交有效价=open±1 tick**（Backtrader 原生截断部分用现金调整补齐，`fills` 记有效价、`native_price_points` 保留原生价）；2× 压力 = 亚洲佣金×2 + 额外 1 tick；入场延迟 15m；亚洲保证金×1.5；逐市场移除/联合。
- 保证金：OSE 330,000 JPY、MHI 23,820 HKD、CN 1,000 USD（公开量级/旧研究假设；非实盘）；$50k 下 1× 名义 / 20% 初始保证金+开仓费；整数手；不能限制跳空。**入场后实测**：P 425 笔 `entry_notional_pct` 均值 84.90%、最大 99.92%；`entry_margin_pct` 均值 7.96%、最大 14.27%；名义/保证金偏离均 ≤ 0（floor 造成负 slack）；详见 `diagnostics_exposure.csv`。
- **OSE** 用 ET 当日可得上一 USDJPY 收盘（PIT）；**MHI 固定 7.80 联系汇率近似——未取到独立 USDHKD PIT，是相对计划“固定汇率仅诊断”的数据缺口/偏差**；CN/MNQ USD；未单列换汇成本；动态 `CommInfo.mult/margin`，不是对价格序列整体乘 FX。
- A50 历史 tick 变更未核实（按 1 点）；±10%/±15% 限价/冷却未单独模拟；实际费率/保证金/成交/流动性未验证。

## 5. PIT 与因果性

- 信号只用截至信号 K 的四根观察 K；q 只用此前 60 个合格且 allowed 窗口（不含今日、现金假日/半日/零量/错位不入 q）；截断未来数据不改变历史信号/r/q（测试）；去掉 exit bar 不改变信号/入场/q（测试）；不读待成交 K 高低收量选单。
- 执行按目标时间下一根开盘；回测原生 Backtrader；P/M 对账与保护独立 verify；**诊断（等待/持有/固定多空/敞口/漏斗）非最终，不进入 D gate**。
- **`volume>0` 的边界**：本轮只用 15 分钟 K 线的正量、对齐与 open±1 tick 作为“可交易/可成交”的假设；**没有逐笔报价、盘口/委托簿、tick 数据，不能证明开盘价可成交，也不能证明实际滑点/成交**；所有成交为模型成交。
- **第15轮统计修正（仅后处理）**：`cbb_ci` 的 Sharpe 差按 `sqrt(252)` 年化、回撤含初始净值 1、CAGR 按实际跨度 1805 天/4.9418 年复合；`mean*252` 仅标“年化算术”。权威 `verification.json`：`.research_cache/asia_session_20261215/results/verification.json`；research `results/verification.json` 为其副本。
- 数据缺口使全部结果为**条件性**；实际合约/费率/保证金/回溯 tick/前瞻数据补齐前不得称实证通过。
