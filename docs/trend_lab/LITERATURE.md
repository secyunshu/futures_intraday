# MNQ 15 分钟日内趋势突破 · 文献与实证资料综述

> 目的：为「MNQ 15 分钟 K 线日内趋势突破」提供**可检验的规则候选**，不写策略代码，不改数据与现有代码。
> 证据分级：**强**＝预注册/样本外/多市场复现或顶刊；**中**＝有可复现代码与成本假设的公开回测，或单一市场的严谨研究；**弱**＝无成本假设、无样本外、样本小；**仅轶事**＝论坛/博客单口径结论。
> 本文件只做文献整理，所有数字均为原作者的，不是本项目回测结果。

---

## 0. 五条先记住的结论

1. **「日线趋势突破有效」≠「15 分钟通道突破有效」。** 通道突破的强证据（Szakmary 2010，28 个商品期货、约 50 年）是日线级别的，不能外推到日内；NQ/ES 的**日内** Donchian 几乎没有可复现的公开研究，这块要自己产出。
2. **ORB 是唯一有预注册 + 样本外失败记录的方向性证据**：NQ 开发期 Sharpe 0.63，样本外 2015–2019 变 **−0.33**，D-SR 0.83 < 0.95 门槛。
3. **成本是第一杀手。** NQ 3,616 笔 ORB 毛 +73.3R/PF 1.07 → 加滑点费用后 **−47.4R/PF 0.96**。毛边 < 3–4% R 的突破系统成本后必负。
4. **空头是独立假设。** MNQ/MES 首小时区间突破的空头 6 年 **−63.2R**，只在 2020/2022 赚钱；成本吃掉 51–65% 毛利，2/3 利润来自 2022。
5. **「波动率收缩→扩张」和「多次测试阻力」缺数据。** NQ 日线 727 次 NR7 后续波动仅 **0.97×** 正常 bar，方向 39.6% 上 / 27.6% 下。

---

## 1. Donchian / 通道突破：实证证据

### 1.1 有实证支持的（日线、多市场）

- **Szakmary, Shen & Sharma (2010), JBF 34(2): 409–426**：48 年、28 个商品期货市场，通道突破类规则在**大多数市场**显著正收益，对数据挖掘与交易成本稳健，**分散组合**远好于单一合约（[摘要](https://econpapers.repec.org/scripts/a/abstract.pf?p=y;h=RePEc:eee:jbfina:v:34:y:2010:i:2:p:409-426)）。通道突破最硬的学术背书。强度：**强（日线）**。
- **Hurst, Ooi & Pedersen (2017)**：1880 年以来每个十年 TSMOM 均为正，但为月度、多资产、分散组合（[SSRN 2993026](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2993026)）。强度：**强（月度/多资产）**。
- 参数惯例：Turtle 20 日入场 / 10 日出场；N 越大越像日线趋势，越小越像噪声。趋势跟踪在 2010s 后边际变薄的证据是月度的，不能推到 15 分钟。

### 1.2 没有实证支持的（日内、单标的）

- 在 NQ/ES 日线或 15 分钟上做 Donchian 的公开结果几乎全是 SEO 型回测站（如 pinescriptforge "Donchian vs Ichimoku on NQ"），无成本假设、无样本外、无代码。强度：**仅轶事**。
- 8/13/20/26/40/52/78 根这个窗口谱系**无公开研究覆盖**。26 根≈1 个交易日（6.5h/15min）这个锚点合理，但"1 日突破"在日线上本身就是最弱的通道参数之一，预期效应应**很小**。

### 1.3 前视偏差（直接决定回测有效性）

`H_t = max(High_{t-N} .. High_{t-1})`，`Close_t > H_t` 为向上突破。必须**排除当前未完成 K 线**：Backtrader 里写成 `Highest(high, N)[-1]`，写成 `[0]` 会把当根高点算进通道。更隐蔽的是**成交价**：信号在 `Close_t` 确认，成交只能发生在 `Open_{t+1}`；任何"在突破当根 bar 的最高/最低点成交"的回测都提前使用了信号。此外各平台 Donchian 定义不一致（是否含当前 bar、用 High 还是 Close、N 还是 N−1）是 Backtrader 官方专门警告的坑（[Cross-Backtesting Pitfalls](https://www.backtrader.com/blog/posts/2019-09-04-donchian-across-platforms/donchian-across-platforms/)）。

---

## 2. ORB（开盘区间突破）：最核心的一节

### 2.1 正面证据

- **Zarattini & Aziz (2023), "Can Day Trading Really Be Profitable?"（SSRN 4416622）**：QQQ 5 分钟 ORB，2016–2023，报告显著正 alpha，是日内突破文献里被引用最多的（[PDF](https://concretumgroup.com/wp-content/uploads/2026/02/Can-Day-Trading-Really-Be-Profitable.pdf)）。
- **独立复现（[giovannibrusco 仓库](https://github.com/giovannibrusco/zarattini-2023-orb-qqq)）** 比原论文更有价值：无滑点 $138,639/1,775 笔/PF 1.79/Sharpe 1.06；加滑点与安慰剂后 $25,191/825 笔/Sharpe 0.57；**盈亏平衡滑点 ≈ 2.2 美分/股**；NQ 确认过滤器单笔显著（t=2.05）但 **76% 的 PnL 来自 2022 一年**。→ 有 alpha，但极度依赖单一年份与极低执行成本。强度：**中**。

### 2.2 负面证据（更重要）

- **预注册复现（Ludwig J Marx, QuantConnect）**：51 变体全部计入 deflated Sharpe。开发期 2020–2026 真单 MNQ 成交 Sharpe **0.63**；**样本外 2015–2019（NQ）Sharpe −0.33、年化 −4.0%**；全样本 2015–2026 Sharpe 0.31、CAGR 8.5%、最大回撤 32%。两条关键诊断：① 按当日振幅分档，最安静 1/5 为 **−27bp/日**、最宽 1/5 为 **+37bp/日**，但振幅收盘后才知道；② 最好 10 笔贡献 66% 利润，**中位交易是完整 −1R 亏损**。强度：**强**（[论坛](https://www.quantconnect.com/forum/discussion/21814/opening-range-breakout-on-nasdaq-100-futures-pre-registered-replicated-with-real-orders-failed-out-of-sample/p1)）。
- **成本敏感性（test-max）**：NQ ORB（15 分钟区间 + 5 分钟确认 + 次 bar 开盘入场）2010–2026、3,616 笔：毛 **+73.3R / PF 1.07** → 加 1 tick 双边滑点 + $4.50 费用后 **−47.4R / PF 0.96**。2R 目标仅 3.1% 命中，77.8% 在 11:00 时间出场，逐年 −25.6R ~ +14.4R。强度：**强（成本结论）**。

### 2.3 区间长度：越长越好，但有上限

- **BacktestingMax 15 分钟 ORB**（MNQ/MES/YM/RTY，2020–2025，1%/笔风险，含成本）：MNQ 的 1/5/15 分钟图分别 **+110% / +158% / +110%**，PF 1.12–1.16，回撤 15.6–17.3%，但**没有一组通过四道检验**（双周期为正、2024–2025 PF≥1.2、MC 回撤<30%、≥100 笔）（[页面](https://www.backtestingmax.com/backtests/opening-range-breakout-15-minute)）。强度：**中**。
- 同一引擎把区间从 15 分钟缩到 5 分钟：MNQ 只剩 **+4.1% / +31.4%**，MES 转负；15 分钟区间在 8 个对照中 **7 个更好**。
- 60 分钟区间（IB）在 4 市场 12 测试中全部为正，但 PF 仅 1.03–1.18，**MNQ 在 2024–2025 三种周期全亏**；与 15 分钟区间对照，15 分钟在 8 个测试中 **7 个更好**（[页面](https://www.backtestingmax.com/backtests/first-hour-breakout)）。
- 方向：**30 分钟区间最优（与项目内 30 分钟 > 60 分钟一致），15 分钟次之，5 分钟太薄，60 分钟边际下降**。

### 2.4 入场时间窗

- 「11:00 后不再入场」是流行规则。检验结果：2020–2023 上 12 个测试里 10 个为正（基准 9 个），但 **2020–2025 全样本中 5/6 的 MNQ/MES 测试变差**；被砍掉的 520 笔 11:00 后交易合计 **+46.1R**。→ **"晚期突破不值钱"在这批数据里被证伪**。强度：**中**（仅 YM 上该规则过四检验，样本稀疏）。

### 2.5 止损 / 目标 / 平仓

| 选择 | 结果 | 来源 |
|---|---|---|
| 止损放区间另一侧（全宽） | MNQ/MES 上**收益更高、回撤更小**（DD 15.6–25% vs 24–38%） | BacktestingMax |
| 止损放区间中点（半宽） | 2024–2025 12/12 为正，但 2020–2025 在 MNQ 的 1R 止盈版本上过检验、总收益更低 | 同上 |
| 止盈 2R | MNQ 三个周期最优；命中率 20.8% | 同上 |
| 止盈 1R | 胜率升到 50.7–55.0%，但 MNQ 收益腰斩、MES 全亏 | 同上 |
| 不止盈、持到 16:00 | MNQ +65% ~ +149%（与 2R 接近），MES 2024–2025 全亏 | 同上 |
| 日内平仓 vs 隔夜 | 主流 ORB 文献全部日内平仓；项目当前 ORB 允许隔夜，需单独测 | — |

结论：**宽止损 + 2R 目标或日内持有**是当前证据最支持的结构；1R 止盈是"胜率幻觉"。证据强度：**中**。

---

## 3. PDH/PDL 与 HOD/LOD 突破

### 3.1 证据

- **PDH/PDL（前日高/低点）**：NIFTY 期货公开回测显示 **PF 0.97（<1）**，明确结论是"区间日反复穿越导致双杀"——在 ±1% 震荡日里 68 个仓位合计亏 ₹4.2 万，趋势日才赚（[Quantsapp](https://www.quantsapp.com/backtesting/strategies/pdh-pdl-breakout-futures-and-option-buy)）。证据强度：**弱**（单一市场、非 NQ）。
- **HOD/LOD（当日至今高/低）**：没有独立强证据。它本质上就是 N 很小的 Donchian（从开盘累计），与 ORB 高度共线，不能当作独立假设。
- **水平位有微观结构效应，但没有稳定方向边缘**：Osler (2003) 用 9,655 笔订单证明止损单在整数关口聚集，价格触及后出现"price cascade"，加速**只持续数小时、不给日线级别漂移**（[ECONSTOR PDF](https://www.econstor.eu/bitstream/10419/60715/1/351236996.pdf)）。这支持"前高/整数位附近会有加速"，但不支持"突破后必然延续"。证据强度：**中（机制）/ 弱（可交易性）**。

### 3.2 常见失效模式

1. **震荡日双向突破**：BacktestingMax 硬数据——窄 IB 日有 **14.4–26.0%** 出现"先破上沿再破下沿"（正常日 5.9–14.6%）；**双向突破日里 90.3% 的交易在止损位被打掉**。证据强度：**强**。
2. **与 ORB 共线**：前日高常落在开盘区间上沿 ±10 点内，"PDH 突破"与"ORB 突破"经常是同一笔交易，分开统计会严重高估两个假设的独立性。
3. **"多次测试后突破失败率更高"**：无数据；反向逻辑（止损堆积更厚→加速更快）同样成立，**双方都只有轶事**。

---

## 4. 质量过滤器：哪些被证明、哪些是噪声

| 过滤器 | 证据 | 强度 | 判断 |
|---|---|---|---|
| **NR7 / 区间收缩→扩张** | NQ 日线 727 次 NR7：后续移动 **0.97×** 正常 bar；突破方向 39.6% 上 / 27.6% 下 / 32.7% 留在区间内（[Fractiz](https://www.fractiz.com/patterns/nr7/)） | **中** | **证伪**：压缩可测，扩张不可测。原始出处 Crabel 1990 是轶事 |
| **窄 IB → 大突破** | 窄 IB 日突破概率更高（94.1–97.5% vs 84.7–93.6%），**但双向突破概率翻倍**，MNQ 上中位延伸 **79.2 vs 82.2 点（更小）**；只做窄日总收益更低 | **中** | **证伪（按点数）**；相对 IB 的比例更大只是分母变小 |
| **相对成交量放大** | Zarattini ORB 原论文用 rvol 过滤；QuantifiedStrategies 股票 ORB：rvol<100% 时 **−0.02R**/笔，>100% 时 **+0.08R**，>30× 时 **+0.38R** | **弱-中** | 方向一致，但都是股票样本、无 OOS |
| **ATR squeeze / Bollinger squeeze** | 无独立高质量证据；只有波动率聚集（GARCH）的事实，**不是方向性边缘** | **仅轶事** | 不建议作为主过滤器 |
| **VIX / 波动率 regime** | Alpha Architect 的 VIX-趋势 OOS 检验：短窗口在高波动期更好、长窗口在平静期更好，"部分确认"但非稳定增益（[Alpha Maven](https://alpha-maven.com/index.php/story/managed-futures/vix-and-trend-following-revisited-nearly-a-decade-of-out-of-sample-evidence)） | **弱** | 可作条件变量，不宜硬门槛 |
| **已实现波动率分档（收盘后）** | QC 复现：最安静 1/5 −27bp/日，最宽 1/5 +37bp/日 | **中（但不可交易）** | 只能用**前一日 ATR** 或**开盘区间宽度**做代理 |
| **多次测试阻力** | 无数据 | **仅轶事** | 不要进主规则 |
| **200 日均线** | 对 15 分钟日内突破无增量信息（趋势已隐含在日内结构中） | **仅轶事** | 低优先级 |

**最可信的一条**：突破策略在**高波动日**表现显著更好（QC 的振幅分档 + 窄 IB 双向突破双杀，两条独立证据同向）。但"高波动"必须用**事前可观测**的量（前一日 ATR、开盘 15/30 分钟区间宽度、隔夜 gap 绝对值）来代理。

---

## 5. 日内动量的时间结构

- **Gao, Han, Li & Zhou (2018), "Market Intraday Momentum", JFE 129(2): 394–414**：SPY 上**第一个半小时收益显著预测最后一个半小时收益**，样本内与样本外均显著；在**高波动日、高成交量日、衰退期、宏观公告日**更强；对另外 10 只高活跃 ETF 同样成立（[ScienceDirect](https://www.sciencedirect.com/science/article/abs/pii/S0304405X18301351) / [PDF](https://www.archive.org/download/gov.uscourts.nysd.590344/gov.uscourts.nysd.590344.161.2.pdf)）。证据强度：**强**。
- 第七个半小时也预测最后一个半小时（Zhang, Ma & Zhu 2019, Economic Modelling，中国市场，[链接](https://www.sciencedirect.com/science/article/abs/pii/S0264999318306692)）；中国商品期货（铜、螺纹、豆粕、豆油）第一个半小时预测最后一个半小时。强度：**中**。
- **Zarattini, Aziz & Barbon (2024), SFI WP 24-97 "Beat the Market"**：SPY 日内动量策略，5 分钟 bar，用开盘区间 + VWAP + "Noise Area"（无趋势均衡区）过滤，不限于最后 30 分钟（[EconPapers](https://econpapers.repec.org/paper/chfrpseri/rp2497.htm)）。强度：**中**（工作论文）。
- **关键区分（对你的策略最重要）**：学术"日内动量"的强证据是**"开盘→收盘"的跨时段预测**，而不是**"任意时点突破后同向延续"**。你的 15 分钟突破属于后者，其学术证据弱得多，主要靠 ORB 文献支撑。
- 时间结构：波动率 U 型（开盘/收盘高、午盘低）；动量在开盘后 30–60 分钟最强（与 ORB 文献一致）；午盘反转无强证据；尾盘动量有 Gao et al. 支撑，但那是"最后半小时受开盘指引"，不是"尾盘突破延续"。

---

## 6. 多空不对称

- **硬证据**：MNQ/MES/YM/RTY 的 60 分钟区间突破，空头只在 2020、2022 两个大跌年赚钱，**6 年合计 −63.2R**（[BacktestingMax](https://www.backtestingmax.com/backtests/first-hour-breakout)）。证据强度：**强**。
- **但有条件**：同一批数据里，15 分钟区间 + 全区间止损时，空头在 MNQ+MES 合计 **+39.3R**；换成 5 分钟区间 + 全区间止损，空头 **−28.2R / −57.9R**。→ **空头不是恒劣，而是对止损宽度和区间长度极敏感**。证据强度：**中**。
- **机制**：股指长期正漂移 + 波动率不对称（下跌波动更大 → 空头突破更容易假突破后急反弹）+ 隔夜收益与日内收益的分解（Lou, Polk & Skouras 的 "tug of war"；市场层面开盘反转→收盘动量的证据见 [FMA 论文](https://www.fmaconferences.org/Cyprus/Papers/MarketIntraday.pdf)）。证据强度：**中**。
- **项目内部已观测到同向结果**：只做多优于多空都做（回撤 10.3% → 6.4%，收益几乎不变，见 `docs/orb_spec.md`）。
- 操作结论：**默认只做多**；空头作为**独立假设**（独立记账、独立样本外），不要在多空合并 PnL 里稀释掉不对称性。

---

## 7. 成本现实（MNQ）

### 7.1 合约与成本结构

| 项目 | 数值 | 来源 |
|---|---|---|
| 合约乘数 | **$2 / 指数点** | [CME](https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100.html) |
| 最小跳动 | **0.25 点 = $0.50** | 同上 |
| 券商佣金 | $0.29/边（低价券商）；$0.62/边（含交易所费口径） | [MetroTrade](https://www.metrotrade.com/futures-broker-commission-calculator/)、BacktestingMax |
| 全包往返 | **$1.2–2.0 ≈ 0.6–1.0 点** | 推算 |
| RTH 价差 | 1–2 tick（项目实测 0.5–0.75 点；夜间 2–3 tick） | `docs/slippage_measurement.md` |
| 突破滑点 | stop/market 单，1 tick（0.25 点）为合理下限 | 同上 |

### 7.2 每笔需要多少点毛边

现实假设（佣金 0.6–1.0 点 + 价差 0.25–0.5 点 + 滑点 0.5 点）：

> **每笔往返成本 ≈ 1.4–2.0 个指数点（$2.8–4.0）≈ 1R 的 3%–7%**（1R = 30–40 点止损）。

这正是 test-max 翻转的算术：NQ ORB 毛边 **+73.3R / 3,616 笔 = +0.020R/笔**，成本 **0.033R/笔** → 净 **−0.013R/笔**。

**门槛**：每笔毛边 0.02R（≈0.8 点）→ **必死**；0.05R（≈2 点）→ 净 +0.02R，需 ≥2,000 笔才有统计意义；0.10R（≈4 点）→ 净 +0.05R，可活。换算：胜率 45%/盈亏比 2.0 → 期望 +0.35R；胜率 40%/盈亏比 1.5 → 期望 0.0R，成本后必负。

**年化量级**：每天 1 笔 × 250 天，成本 250 × 1.5 点 × $2 ≈ **$750/年/手**（$50k 的 1.5%）。低频下成本不致命，**致命的是一笔 0.02R 的薄边**。

**两个额外陷阱**：① 成本按**手数**计而手数按风险倒数定 → **低波动日手数多、成本/R 更高**，恰是突破最难做的日子；② 止损滑点是**执行延迟**成本而非价差：项目实测 60 秒轮询约 5 点、15 秒约 2.5 点、5 秒约 1.5 点（`docs/slippage_measurement.md`），回测基准应用 **2–3 点**而非 0.25 点。

---

## 8. Backtrader 回测常见陷阱

1. **市价单成交在下一根 bar 的开盘。** 官方文档："Market: to be executed with the 1st tick of the next bar (namely the open price)"（[Broker](https://www.backtrader.com/docu/broker/)）。`next()` 里 `close > H` 后 `self.buy()` 成交价是 `Open_{t+1}`——这是对的；错的是用 `self.data.close[0]` 当成交价算仓位/盈亏。
2. **前视三处**：① 通道用了当前 bar（`Highest(...)[-1]` 写错）；② 用当根 bar 的 high/low 当突破成交价；③ `next_open` 里读当轮 bar 数据。
3. **`cheat_on_open` 用法。** `bt.Cerebro(cheat_on_open=True)` + `next_open()`。文档明确：在 `xxx_open` 里**指标尚未重算、仍是上一轮的值**，broker 尚未评估挂单（[文档](https://www.backtrader.com/docu/cerebro/cheat-on-open/cheat-on-open/)）。
4. **stop 单的盘中撮合是假的。** Backtrader 用每根 bar 的 open 判断触发，按 stop 价成交（跳空按 open），**不按 bar 内路径撮合**：同 bar 双触（止损+止盈）时成交顺序取决于订单创建顺序。需 `set_filler` 或**保守规则（双触按止损）**——BacktestingMax/QC 都是这么做的。
5. **EOD 强平的时点。** 15 分钟 bar（最后一根 15:45–16:00）在 `next()` 里 `self.close()` 会成交在**下一根 bar 的开盘**（可能是盘后/次日），把日内策略变成隔夜策略。正确做法：定时器 15:55 触发 + `cheat_on_open` 按 open 平，或显式定义为"16:00 那根 bar 开盘市价平"，并处理半天交易日 13:00 收盘。
6. **换月复权。** Backtrader **无内置换月拼接**，官方要求自行处理或喂拼好的数据（[Rollover](https://www.backtrader.com/docu/data-rollover/rolling-futures-over/)）。必须用**后向复权连续合约**：NQ 换月 10–40 点价差，未复权会在换月日**伪造通道突破/假止损**。项目 `docs/orb_spec.md` 已列为已知风险第 1 条。
7. **佣金与滑点。** 期货用 `setcommission(commission=..., mult=2.0, margin=..., stocklike=False)`；`set_slippage_*` 的 `slip_open` **默认 False**，开盘成交不滑价 → 系统性低估成本（[Slippage](https://www.backtrader.com/docu/slippage/slippage/)）。
8. **数据口径。** 15 分钟 bar 是否含 09:30 那根（集合竞价）、开盘首根成交量口径各家差异极大（QC 复现发现开盘 1 分钟量 2025-03 放大 4 倍、2026-05 掉到 1/10，疑似集合竞价有时含有时不含），会让成交量过滤器误判 regime。
9. **参数搜索的统计校正。** 51 个变体不进 deflated Sharpe 等于自欺；至少记录变体总数并做 D-SR 或 Bonferroni 校正。

---

## 9. 可检验规则候选清单（按优先级）

> 每条都写成可量化条件。"预期方向"是**待检验的先验**，不是结论。
> 所有条目默认：15 分钟 bar、RTH 09:30–16:00 ET、信号在 `Close_t` 确认、成交在 `Open_{t+1}`、单笔 1% 风险、成本 1.5 点/往返。

| # | 规则候选 | 可量化条件 | 主要来源 | 预期方向 | 优先级 |
|---|---|---|---|---|---|
| R1 | **Donchian 通道突破（基准）** | `Close_t > max(High_{t-N..t-1})`，N ∈ {8,13,20,26,40,52,78}；次 bar 开盘做多；止损 1.5×ATR(14)；16:00 平 | Szakmary 2010（日线外推）；Crabel | 正但弱；N 越大越接近日线趋势，26 附近应有高原 | ★★★★★ |
| R2 | **ORB 30 分钟（项目主假设）** | 区间 = 09:30–10:00 高低；10:00 后首个 `Close > 上沿` → 次 bar 开盘做多；止损 1.0×ATR(14) | 项目已验证 18/18 双正；BacktestingMax 15m>5m | 正；15/30 分钟区间优于 5 分钟 | ★★★★★ |
| R3 | **ORB 15 分钟** | 区间 = 09:30–09:45；09:45 后首个 `Close > 上沿` → 次 bar 开盘 | Zarattini 2023；BacktestingMax | 正；但交易更多、单笔更薄 | ★★★★☆ |
| R4 | **区间宽度归一化过滤** | 区间宽度 / ATR(20) ∈ [0.8, 2.0] 才交易；剔除过窄（噪声）与过宽（成本/R 过高） | BacktestingMax（风险过滤的副作用）；成本推导 | 提升每笔 R 与净期望 | ★★★★☆ |
| R5 | **通道/区间宽度 vs 前一日 ATR 分位** | `ATR(14)_{t-1}` 在过去 60 日的分位 ∈ [40%, 90%] 才交易 | QC 振幅分档（安静 −27bp / 最宽 +37bp） | 正；但注意这是"解释性"证据，须防 I 类错误 | ★★★★☆ |
| R6 | **成交量确认** | 突破 bar 成交量 ≥ 过去 14 个交易日**同一时段**均量的 1.2× | Zarattini rvol 过滤；QuantifiedStrategies +0.08R | 弱正；可能只削样本不增期望 | ★★★☆☆ |
| R7 | **PDH 突破（正交化后）** | `Close_t > PDH` 且 `abs(PDH − ORB上沿) > 0.5×ATR` 才算独立信号 | Quantsapp PF 0.97（弱）；Osler 机制 | 接近 0 或负；作为**空假设对照** | ★★★☆☆ |
| R8 | **HOD/LOD 突破** | `Close_t > max(High_{09:30..t-1})` 且距开盘 60–300 分钟 | 与 Donchian 小 N 共线 | 弱正；主要检验是否被 R1 吸收 | ★★☆☆☆ |
| R9 | **低优先级对照（预期无效）**：① 多次测试过滤（K=8/13/26 内触及上沿 ±0.1×ATR 且未突破 ≥2 次）；② 突破前浅回撤（前 5 根最低点距上沿 ≤0.5×ATR）；③ NR7 日（前一日为 7 日最小 range） | 同左 | 均为轶事；NR7 已被 Fractiz 证伪 | **预期无效甚至负**；放进同一批跑，作为 I 类错误探测器 | ★☆☆☆☆ |
| R10 | **入场时间窗** | 仅 09:45–11:30 入场 vs 全天 vs 11:00 后 | BacktestingMax（11:00 后 520 笔 +46.1R） | "早入场更好"的常见说法**可能被证伪** | ★★★★☆ |
| R11 | **空头独立检验** | 同 R2/R3 只做空 | BacktestingMax 空头 −63.2R；15m 区间下 +39.3R | 负或接近 0，且高方差 | ★★★★☆ |
| R12 | **出场结构 4 因子对照** | ① 2R 止盈 ② 全区间止损 ③ ATR(14) 移动止损 ④ 16:00 平仓；2×2 组合 | BacktestingMax（2R>1R；hold≈2R） | 宽止损 + 2R/持有；1R 止盈是胜率幻觉 | ★★★★★ |
| R13 | **隔夜 vs 日内平仓** | 16:00 平 vs 持到次日开盘 | 文献全是日内平 | 隔夜会引入跳空风险且证据不支持 | ★★★☆☆ |
| R14 | **成本阶梯** | 0.25 / 1.0 / 1.5 / 2.5 / 4.0 点滑点，看净期望过零点 | test-max（毛 PF 1.07 → 净 0.96） | 找出**盈亏平衡滑点**，是策略生死线 | ★★★★★ |

---

## 10. 对我的研究设计的建议

### 10.1 最值得优先测试的 10 个假设（按顺序）

| H | 假设 | 验收标准（不达标即放弃） |
|---|---|---|
| H1 | 15 分钟 Donchian 突破（N=8..78）在 MNQ 上有正期望 | 成本 1.5 点后全样本净 > 0，且**参数热图是高原**（相邻 N 至少 3 个连续为正） |
| H2 | 48/26 根（≈3 日/1 日）比 8/13 根更好 | 收益-回撤比单调性或单峰；若最优是单个 N 的尖峰 → 判为过拟合 |
| H3 | 30 分钟 ORB 优于 15 分钟优于 5 分钟 | 三档 PF 单调；与项目已有 18/18 结果一致 |
| H4 | 宽止损（区间另一侧/1.5×ATR）优于窄止损 | 同等风险预算下 DD 更低且净收益不降 |
| H5 | 2R 止盈 ≈ 持有到收盘，均优于 1R | 1R 版本胜率更高但净收益显著更低 |
| H6 | 空头在成本后为负或零 | 空头独立记账的每笔期望 < 多头；若两者接近 → 说明没有不对称，反而要重估多头 |
| H7 | 成交量过滤（rvol ≥ 1.2）提升每笔 R | 过滤后每笔期望上升 **且** 样本 ≥ 300 笔；若只是样本变少而期望不变 → 噪声 |
| H8 | NR7 / 区间收缩**无效** | 若 NR7 子样本显著优于全样本 → 才需重新审视（先验是无效） |
| H9 | 11:00 后入场并不更差 | 分组比较，若 11:00 后组每笔期望 ≥ 前组 → 常见说法被证伪 |
| H10 | 策略收益集中在少数年份/少数交易 | 剔除最佳 10 笔后仍显著为正；否则视为尾部依赖（QC：66% 利润来自 10 笔） |

### 10.2 最容易踩的 7 个坑

1. **把日线趋势证据当日内证据。** Szakmary 2010 的 28 市场结论是月度级别的；用它给 15 分钟策略背书是范畴错误。
2. **毛边当净边。** 毛 PF 1.07 → 净 PF 0.96 是已经实测发生过的翻转。**任何结果先跑成本阶梯（R14），再看参数稳定性。**
3. **前视三连**：通道含当前 bar、突破 bar 的 high/low 当成交价、`next_open` 里读当根收盘。三者都会让 PF 虚高 0.1–0.3。
4. **不做换月复权。** NQ 换月 10–40 点跳空会伪造突破与假止损；项目 `orb_spec.md` 已列为已知风险。
5. **参数搜索不进统计校正。** 51 个变体的最佳结果，D-SR 只有 0.83。变体数必须记录并折算。
6. **只在"好年份"下结论。** 2022 一年贡献了这批文献里 2/3 的利润；必须按年分解并做"剔除最佳年/最佳 10 笔"的稳健性检查。
7. **把 ORB、PDH、HOD 当三个独立假设。** 它们在 NQ 上高度共线（前日高≈开盘区间上沿）。**必须先做信号相关性/重合率矩阵**，否则三个"独立验证"其实是同一个假设的三次重复。

### 10.3 建议的验证流程

1. **基线**：R2（30 分钟 ORB，只做多，宽止损）→ 已过 18/18，作为对照基准。
2. **增量**：R1（Donchian 参数热图）→ 看是否在 R2 之外提供增量。
3. **过滤**：R4/R5/R6 逐个**单独**加，每次只改一维，记录样本量变化。
4. **成本阶梯 + 稳健性**：0.25/1/1.5/2.5/4 点滑点曲线找盈亏平衡点；再做分年、剔除最佳 10 笔、随机方向安慰剂（≥1,000 次）。
5. **样本外**：预留最后 2 年完全不看，只跑最终规则一次。

---

## 参考链接

- Szakmary, Shen & Sharma (2010), JBF — [EconPapers](https://econpapers.repec.org/scripts/a/abstract.pf?p=y;h=RePEc:eee:jbfina:v:34:y:2010:i:2:p:409-426)｜[TapeScript 解读](https://tapescript.io/blog/channel-breakout-donchian)
- Hurst, Ooi & Pedersen (2017) — [SSRN 2993026](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2993026)
- Gao, Han, Li & Zhou (2018), JFE 129(2) — [ScienceDirect](https://www.sciencedirect.com/science/article/abs/pii/S0304405X18301351)｜[PDF](https://www.archive.org/download/gov.uscourts.nysd.590344/gov.uscourts.nysd.590344.161.2.pdf)
- Zarattini & Aziz (2023) ORB QQQ — [SSRN 4416622](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=4416622)｜[PDF](https://concretumgroup.com/wp-content/uploads/2026/02/Can-Day-Trading-Really-Be-Profitable.pdf)
- 独立复现（成本敏感性）— [giovannibrusco/zarattini-2023-orb-qqq](https://github.com/giovannibrusco/zarattini-2023-orb-qqq)
- 预注册 + 样本外失败（NQ/MNQ）— [QuantConnect 论坛](https://www.quantconnect.com/forum/discussion/21814/opening-range-breakout-on-nasdaq-100-futures-pre-registered-replicated-with-real-orders-failed-out-of-sample/p1)｜[论文](https://ludwigjmarx.com/research/wp1-opening-gap-breakouts)｜[回测报告](https://www.quantconnect.cloud/backtest/737aabdee9588fffd28b21c70ea61438)
- 15 分钟 ORB on MNQ/MES — [BacktestingMax](https://www.backtestingmax.com/backtests/opening-range-breakout-15-minute)
- 60 分钟 IB 突破 on MNQ/MES — [BacktestingMax](https://www.backtestingmax.com/backtests/first-hour-breakout)
- NQ ORB 成本敏感性 — [test-max](https://test-max.com/blog/opening-range-breakout-nq-strategy/)
- NR7 on NQ 日线 — [Fractiz](https://www.fractiz.com/patterns/nr7/)｜[StockCharts 背景](https://chartschool.stockcharts.com/table-of-contents/trading-strategies-and-models/trading-strategies/narrow-range-day-nr7)
- 相对成交量与 ORB — [QuantifiedStrategies](http://www.quantifiedstrategies.com/stocks-in-play-trading-strategy-day-trading/)
- PDH/PDL 回测（NIFTY）— [Quantsapp](https://www.quantsapp.com/backtesting/strategies/pdh-pdl-breakout-futures-and-option-buy)
- 止损单聚集与价格级联 — Osler (2003) — [ECONSTOR PDF](https://www.econstor.eu/bitstream/10419/60715/1/351236996.pdf)
- 日内反转/动量与隔夜分解 — [FMA 论文](https://www.fmaconferences.org/Cyprus/Papers/MarketIntraday.pdf)
- Zarattini, Aziz & Barbon (2024) "Beat the Market" — [EconPapers](https://econpapers.repec.org/paper/chfrpseri/rp2497.htm)
- VIX 与趋势跟踪 OOS — [Alpha Maven](https://alpha-maven.com/index.php/story/managed-futures/vix-and-trend-following-revisited-nearly-a-decade-of-out-of-sample-evidence)
- MNQ 合约规格 — [CME](https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100.html)
- 期货佣金 — [MetroTrade](https://www.metrotrade.com/futures-broker-commission-calculator/)
- Backtrader 语义 — [Broker](https://www.backtrader.com/docu/broker/)｜[Cheat-On-Open](https://www.backtrader.com/docu/cerebro/cheat-on-open/cheat-on-open/)｜[Rollover](https://www.backtrader.com/docu/data-rollover/rolling-futures-over/)｜[Slippage](https://www.backtrader.com/docu/slippage/slippage/)｜[Cross-Backtesting Pitfalls](https://www.backtrader.com/blog/posts/2019-09-04-donchian-across-platforms/donchian-across-platforms/)
- 项目内部证据 — `docs/slippage_measurement.md`、`docs/orb_spec.md`、`docs/hypotheses.md`

---

## 附录：被标注为「常见说法但没有数据」的清单

| 说法 | 状态 |
|---|---|
| 「多次测试的阻力位突破更可靠」 | 无数据；反向机制（止损堆积→加速）同样有逻辑，方向不确定 |
| 「突破前波动率收缩 → 突破更有力」 | NQ 日线 NR7 实测 0.97×，**证伪** |
| 「窄开盘区间 → 大趋势日」 | 突破概率略高，但双向突破概率翻倍、按点数延伸更小，**证伪（按点数）** |
| 「11:00 后的突破容易失败」 | 2020–2025 上 11:00 后 520 笔合计 +46.1R，**与说法相反** |
| 「必须用量能/VWAP 确认」 | 方向一致但只有股票样本、无 OOS，**弱** |
| 「空头突破在股指上永远更差」 | 取决于止损宽度：宽止损时空头 +39.3R，窄止损时 −63.2R |
