# 亚洲早盘补充 MNQ｜第 14 轮返工最终报告（asia_session_20261215）

**计划唯一标准**：`PLAN_FINAL.md` SHA-256 `e982675cce0a5ae3b87c7da7cfb106ee761aa78f4140ead293914f6915c6ab73`（未改）。**裁决：FAIL（经济失败；条件性研究）；不晋级、不登记前瞻、不 paper、不实盘、不部署；停止假设，不调参重试。** 结论仍受数据缺口限制（实际逐月合约、真实费率/保证金、A50 tick 历史、MHI PIT HKD 等），**不能称为实证通过**。

**旧运行已先备份、未删除**：原 cache→`.research_cache/asia_session_20261215_backup_round14/`；首轮返工运行→`..._backup_round14/rework_run1/`；旧报告/源码/测试/结果/失败测试日志→`backup_round14/`。本轮最终产物由 `run_all.py` 从**空 active cache** 重建；只在本目录和 `.research_cache/asia_session_20261215/` 新增/重写；未改计划/标准/队列/旧文件/git/服务/券商，未 outbound/QC/删除数据。

## 第15轮统计/报告修正（仅后处理；不改策略/参数/账户）

第15轮独立验收后**只修改后处理与报告**，用已验收缓存重算，不重跑账户、不改策略/参数：
- `cbb_ci`：Sharpe 差按 `sqrt(252)` 年化（与主表一致）；两组回撤路径先补初始净值 **1.0**（首日亏损计入）；新增**每次重抽按实际年跨度（1805 天 / 4.9418 年）年化复合收益率差**（CAGR）分位；原 `mean*252` 仅标“年化算术”，不再与 CAGR 混用。
- 第15轮先写失败测试 `tests/test_round15_stats.py`：修复前 **7 failed**（日志 `backup_round14/round15_failing_first.log`）；修复后 **25 passed**；独立 verify 增加 cbb 独立复算（Sharpe/DD/CAGR/年化算术）与 `verification.json` 双位置校验，**1,362 项 0 失败**。
- 报告补完整 **5/20/60** 表（日差、年化算术、CAGR、Sharpe、DD，单位明确）；修正诊断措辞（成本前合计也略亏，不是正毛利被吞，不等同零费率重跑）；明确 `volume>0` 仅为 15 分钟 K 线成交可用性假设、无逐笔报价、不能证明开盘成交。
- 旧备份：`backup_round14/accepted_round14/` 与 `..._backup_round14/accepted_round14/cache`；未删除、未改计划/队列/git。

## 0. 本轮先写失败测试，再修复

`tests/test_round14_redo.py` 在修复前运行 **9 failed**（日志 `backup_round14/round14_failing_first.log`），涵盖：现金休市被旧 `n_rth`/旧 eligible 漏掉、旧 `eligible=False` 而 `trade_ok=True`、`q` 未排除现金假日、去掉 exit bar 改变信号/入场、零量观察仍合格、2000 次未中心化 bootstrap、Holm 首次不拒绝未停止、diagnostics/funnel 缺失。修复后**第14轮测试 18 passed**（第15轮新增后总 **25 passed**）（含新增：截断未来数据因果、去 exit bar 不改入场、现金假日不入 q、零量、开盘错位、引擎缺/零量 exit 延期但保留入场、已知输入 bootstrap/Holm、已知 diagnostics、funnel 恒等式）。

## 1. 第 14 轮修复内容

1. **前视 `n_rth`/漏现金休市**：`shock_schedule.py` 用 `exchange_calendars` 的 **XTKS/XHKG/XSHG** `sessions`（现金休市）+ `early_closes`（公告半日）；**不再用旧 `n_rth` 全日完整度**；旧 `eligible` 仅作审计对照。旧 `eligible=False` 却旧 `trade_ok=True` **OSE 2 / CN 9 全部是现金休市**（§2 逐项），本轮全部 excluded、不入 q、不信号/成交。
2. **退出 bar 不筛信号/订单 + 持仓后缺失延期**：`signal_ok` 只依赖观察+日历+q+阈值；`entry_available/trade_ok` 只依赖 wait/entry；`exit_available` 单列。exit 缺失或 volume=0 时，引擎在目标后**首个正量/对齐/可成交 bar** 退出并记 `SHOCK_DELAYED_EXIT`/`SHOCK_EXIT_ZERO_VOLUME_WAIT`；测试用真实 MHI 数据删除/置零 exit bar 验证“入场不变、退出延期”；本轮全样本 771 信号 exit 均可用。
3. **零量/等待/开盘错位/现金假日 q**：观察四根须正量且 `dt_et` 与本地标签→ET 目标一致；wait/entry 须正量对齐；MHI 零量观察日（2021-06-28、2022-08-25、2023-10-09、2024-09-06）`obs_ok=False`、不入 q；现金假日/半日不入 q；测试验证截断未来不改变过去、去 exit bar 不改 q。
4. **居中零假设 10000 次 + 正确 Holm**：`centered_bootstrap_p` 对 `(d−obs)` 重采样、单侧 p，10000 次、20 日循环块、seed 20261215；`holm_stepdown` 首次不拒绝即停止；单市场三组均 10000 次；已知输入测试（常数正差 p<0.001、零均值 p>0.4；Holm `[0.02,0.02,0.02]→none`、`[0.01,0.04,0.04]→[T,F,F]` 等）。**核对否决门槛**：`all_pass` 仍 false；各压力保护独立重算均通过；`stress.pass=false`。
5. **计划 §3 诊断（非最终）**：`diagnostics.py` 输出等待段/持有段、方向/多空、费用/每笔保本/费用占比、被占仓、固定多空 1 手、逐月次数、实际入场后敞口偏离、机会逐级损耗；见 `DIAGNOSTICS` 表/`REPORT` §6。
6. **全量从干净产物运行**：备份后空 active cache，`run_all.py` 依次 build_feeds→shock_schedule→A→B→C→B→analyze→diagnostics→tables→verify；所有表更新；本报告无旧值（旧值在 `backup_round14/` 可查）。

## 2. 旧 `eligible=False` 但旧 `trade_ok=True` 的 11 日（全部现金休市，本轮排除）

| 市场 | 日期 | 现金事件 | 旧 eligible / n_rth | 本轮 allowed/signal/trade |
|---|---|---|---|---|
| OSE | 2023-01-03 | XTKS 新年休市 | False / 26 | False / False / False |
| OSE | 2026-02-23 | XTKS 天皇诞辰 | False / 26 | False / False / False |
| CN | 2021-09-20 | XSHG 中秋节 | False / 30 | False / False / False |
| CN | 2022-01-03 | XSHG 元旦 | False / 30 | False / False / False |
| CN | 2022-06-03 | XSHG 端午节 | False / 30 | False / False / False |
| CN | 2023-09-29 | XSHG 中秋节 | False / 30 | False / False / False |
| CN | 2024-10-02 | XSHG 国庆 | False / 30 | False / False / False |
| CN | 2024-10-03 | XSHG 国庆 | False / 30 | False / False / False |
| CN | 2024-10-04 | XSHG 国庆 | False / 30 | False / False / False |
| CN | 2025-06-02 | XSHG 端午节 | False / 30 | False / False / False |
| CN | 2025-10-02 | XSHG 国庆 | False / 30 | False / False / False |

**不要用旧 n_rth/eligible 做早盘条件**：这些日 `n_rth` 是完整 26/30，却不是可交易现金日；新日历将其排除。旧 `eligible` 的“当日完整”也非本策略早盘条件。公告半日：`XHKG early_closes` 10 日全 excluded；MHI 零量日 4 日 obs invalid（见 `DATA_AUDIT.md`）。

## 3. A. 旧 R8 HALF_FAIL 基准（未变）

| 项目 | 实测 | 目标 | 结论 |
|---|---:|---:|---|
| 入场信号 / 退出分笔 / R8 行 | 600 / 849 / 849 | 600 / 849 / 849 | PASS |
| 期末权益 | **466,610.860419** | 466,610.86 | PASS |
| 逐日最大绝对误差 | **0.000000**（n=1667） | ≤0.01 | PASS |
| 信号/入场/原始手数/退出时点价格 | 全部逐笔一致 | 全部 | PASS |

详见 `A_BASELINE.md`；权威 raw 为 `.research_cache/asia_session_20261215/baseline/audit.json`。

## 4. B. 机会计数（只看计数）

| 市场 | 有效信号 | 入场可用 | 退出可用 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| OSE | 263 | 263 | 263 | 12 | 44 | 56 | 51 | 48 | 52 |
| MHI | 253 | 253 | 253 | 10 | 55 | 43 | 52 | 50 | 43 |
| CN | 255 | 255 | 255 | 9 | 51 | 44 | 55 | 45 | 51 |
| **并集北京日期** | **583** | **583** | **583** | 28 | 110 | 112 | 117 | 107 | 109 |

- 有效信号 **771**；全窗并集 **583**（含 **2021 预热 28 日**）；**验收用 2022 起 555（≥79/≥50）及复核段 216（≥15）**；M 入场 391（2022 起）→ 20% 门槛 79；**583 仅作全窗展示，不作验收分母**；**B 不触发机会不足停止**。详见 `B_OPPORTUNITIES.md`、`results/opportunities_*`。

## 5. C. 原生账户、保护与对账

| 账户 | 入场/亚洲成交/分笔 | 期末 USD | 亚洲净额 |
|---|---:|---:|---:|
| **M** | 391 / 0 / 958 | **139,154.58** | 0 |
| **P** | 391 / 425 / 1808 | **118,437.67** | **−12,700.61** |
| A_OSE / A_MHI / A_CN | 251 / 242 / 246 | 44,263.53 / 47,824.56 / 46,001.00 | −5,736.47 / −2,175.44 / −3,999.00 |
| P_OSE / P_MHI / P_CN | 189 / 185 / 190 | 122,735.17 / 133,487.51 / 134,240.08 | −8,299.11 / −5,896.92 / −4,248.00 |
| M_NOHALF | 391 | 140,098.93 | 0 |
| P_NOASIA | 391 | 139,154.58 | 0 |

- **P−M = −20,716.91**；P 的 MNQ 净利 81,138.28，M 的 MNQ 净利 89,154.58；亚洲直接净额 −12,700.61。
- **原生对账**：M |−8.7e-11|、P |−3.6e-10|、P−M 归因 |−2.9e-10|；`P_NOASIA` 逐日=M。
- **保护**：M/P 信号 391/391、时点 100%；入场 391/391、时点 100%；MNQ×亚洲重叠 0；亚洲跨日残仓 0；被挤掉 MNQ 0。**各压力臂保护**（P_COST2/DELAY15/MARGIN15/去 OSE/MHI/CN/联合）均独立重算通过（信号/入场 100%、重叠/跨日/挤单 0）。
- **活动**：425 笔 / 425 独立日；单笔持有 45 分钟（合计 19,125 分钟）；MNQ 持仓 583,740 分钟（中位 1,320）；重叠 0 分钟；312 个亚洲成交日同日期美东无 MNQ 新开仓（复核段 105）；逐月见 `diagnostics_monthly.csv`。
- **分年**（M / P 收益%）：2022 −0.17 / −5.63；2023 25.25 / 22.79；2024 41.04 / 38.94；2025 44.21 / 36.46；2026 YTD 9.44 / 7.81；2022–2025 **0/4** 年跑赢。

## 6. D. 验收表与诊断（诊断非最终）

| 项目 | 验收线 | 实测 | 结论 |
|---|---|---|---|
| 扩大机会 | ≥79 笔；≥50 无同日 MNQ 新开仓日；复核≥15 | 425（108.7%）；312；105 | **PASS** |
| 保护 MNQ | 信号/入场 100%；重叠/跨日残仓/挤单 0 | 100%/100%；0/0/0 | **PASS** |
| 净贡献 | 亚洲净额、P−M 两段均 >0；≥2 市场正；扣最佳笔/年/2022 后仍正 | 亚洲 −12,700.61；研究 −15.37pp/复核 −10.84pp；仅 CN +2,075（1 市场）；扣最佳笔 −13,843.49；扣最佳年 −11,307.08；2023+ −9,973.02 | **FAIL** |
| 收益与风险 | CAGR +≥1pp、Sharpe +≥0.05、两种 DD 恶化≤2pp；2022–2025 ≥3 年跑赢 | CAGR 23.01→19.07（−3.95pp）；Sharpe 1.309→1.099（−0.211）；日末 DD −15.68→−20.57（−4.89pp）；15m −16.77→−21.52（−4.75pp）；0/4 | **FAIL** |
| 压力与集中度 | 成本×2/延迟15m/保证金×1.5/逐市场移除/联合：亚洲净额+P−M 均 >0 且不挤占 MNQ | 所有压力亚洲净额<0、P−M<0；无挤占；保护均 PASS | **FAIL** |
| 不确定性 | 配对日收益差 20 日循环块 10,000 次（seed 20261215）单侧 95% 下界 >0；5/60 日同报 | 均值/年化算术/CAGR/Sharpe 区间上界为负；**DD 差区间跨零，上界为正** | **FAIL** |

**5/20/60 完整表**（P−M 配对日收益差，循环块 10,000 次，seed 20261215，[下5%, 上95%]；样本实际跨度 **1805 天 / 4.9418 年**）：

| 块 | 日均差均值 | 年化算术 mean×252 [5%,95%] | CAGR 差（实际跨度复合）[5%,95%] | Sharpe 差（×√252）[5%,95%] | DD 差（含初始净值 1）[5%,95%] |
|---|---:|---:|---:|---:|---:|
| 5 日 | −0.0001288 | [−6.02%, −0.47%] | [−7.41%, −0.62%] | [−0.379, −0.047] | [−6.551pp, +1.478pp] |
| 20 日 | −0.0001283 | [−5.98%, −0.52%] | [−7.33%, −0.68%] | [−0.380, −0.049] | [−6.301pp, +1.366pp] |
| 60 日 | −0.0001272 | [−5.83%, −0.66%] | [−7.06%, −0.85%] | [−0.392, −0.052] | [−6.418pp, +1.038pp] |

**单位/口径**：日均差为小数；`年化算术` 仅为 `mean×252`，**不是 CAGR**；`CAGR 差` 为每次重抽按实际年跨度（1805/365.25=4.9418 年）的**年化复合**收益率差；Sharpe 每个路径先按 `sqrt(252)` 年化再差分（与主表 `Sharpe 1.309→1.099` 同单位）；DD 每个路径先补初始净值 1.0，再取最大回撤差（首日亏损计入）。**三组单市场叠加**（中心化 10,000 次）：P_OSE p=0.9937、P_MHI p=0.7693、P_CN p=0.7159；Holm step-down 0/3 拒绝；无独立入选权。

**压力/集中度**（亚洲净额 / P−M 期末 / 期末）：P −12,700.61 / −20,716.91 / 118,437.67；COST2 −20,988.86 / −42,489.81 / 96,664.77；DELAY15 −9,773.96 / −19,100.76 / 120,053.82；MARGIN15 −12,528.64 / −20,588.94 / 118,565.64；去 OSE −5,427.62 / −5,817.12 / 133,337.47；去 MHI −11,546.71 / −19,294.01 / 119,860.57；去 CN −13,355.98 / −21,945.63 / 117,208.95；联合 −19,330.04 / −42,819.50 / 96,335.08。

**计划 §3 诊断（非最终；不得作 gate）**
- **等待段/持有段**（P 交易，按方向）：long n=216，等待均值 −0.0181%、持有均值 +0.0063%，净 −6,718.36 USD；short n=209，等待均值 +0.0111%（方向后 −0.0111%）、持有均值 +0.0156%（方向后 −0.0156%），净 −5,982.25 USD。
- **合计（long+short，固定成交/手数）**：`gross_open = −375.50 USD`（long −470.68 + short +95.19）；`gross_eff = −5,194.61`；成本 **12,325.11**；净 **−12,700.61**。**成本前也略亏 −375.50，不是“正毛利被成本吞”；这是固定成交与手数下的诊断，不等同于重新跑零费率（本轮没有重跑零费率，零费率结果未提供）。**
- **每笔保本/费用**：long 每笔保本（每边）均值 −2.31 USD、**fee_ratio 均值 0.681（仅毛利>0 的笔）**；short 均值 −1.04 USD、**fee_ratio 均值 0.415（仅毛利>0 的笔）**；合计 **fee_ratio 均值 0.553（仅毛利>0 的笔）**；成本 12,325.11 放大已有小幅负毛利；逐笔列于 `diagnostics_trades.csv`，合计见 `diagnostics.json.wait_hold_combined`。
- **固定多空 1 手**（同一入场/退出时段、1 手、open-to-open、$3/边+1 tick/边）：全部 entry-available 事件 CN 固定多 +1,293 / 空 −1,293（净 −675/−3,261）；MHI +126.9/−126.9（净 −1,945.6/−2,199.4）；OSE −408.8/+408.8（净 −2,260.0/−1,442.5）。**P 实际交易** CN 多 +720/空 −720（净 −216/−1,656）；MHI −3.85/+3.85（净 −1,023/−1,015）；OSE −1,277.7/+1,277.7（净 −2,673.7/−118.3）。无稳定方向 edge。
- **被占仓**：skip busy 175 笔（OSE 62、MHI 57、CN 56）；skip simultaneous 70；skip date used 69；未出现 no-entry/zero-vol entry。方向/月见 `diagnostics_occupancy.csv`。
- **机会逐级损耗（funnel）**：有效信号 771（prestart 32 + account-window 739）→ account-window 739 = logged 739 → armed 425 → entries 425；skip busy 175 + simultaneous 70 + date used 69 = 314；**损失主要来自 MNQ 占仓/同日冲突/日期已用**，不是账本/数据缺口。
- **实际入场后敞口偏离**：425 笔；名义/权益均值 84.90%、最大 99.92%（dev 均值 −15.10pp）；保证金+开仓费/权益均值 7.96%、最大 14.27%（dev 均值 −12.04pp）；均≤上限（floor 造成负偏离）；`diagnostics_exposure.csv`。**实际入场价 vs 计划价** 平均 +0.118 点（1 tick 有效滑点由有效价模型另计）。
- **逐月次数**：`diagnostics_monthly.csv`（2022-01..2026-12；月 2–15 笔；中位空档 3 天、最长 27 天）。

## 7. 数据缺口、风险、未覆盖

1. **实际逐月合约**：2021–2025 不可得；本轮 main continuous + 旧 roll 代理；未逐月核验 LTD/结算/换月；**条件性研究，不是实证通过**。
2. **费用/保证金/成交**：$3/边、OSE 330k JPY/MHI 23,820 HKD/CN 1,000 USD 为假设/公开量级；未取真实费率、实际保证金、实际成交/流动性、换汇价差；无真实订单；A50 历史 tick 未核实（按 1 点）；±10/±15 限价未模拟。
   - **`volume>0` 仅是 15 分钟 K 线的成交可用性假设**：本轮用 15m bar 的正量/对齐决定“可交易”；**没有逐笔报价、盘口/委托簿、tick 成交数据，不能证明开盘价可成交**；`open±1 tick` 只是不利成交/滑点假设，不是实际可成交或实际滑点证据。
3. **MHI FX**：固定 7.80 联系汇率近似；未取独立 USDHKD PIT——相对计划“固定汇率仅诊断”是**数据缺口/偏差**；OSE PIT USDJPY、CN/MNQ USD。
4. **停市/半日**：使用 XTKS/XHKG/XSHG 日历与 XHKG early_closes；未逐日核台风/临时停市/特殊公告；MHI 2026-07-20 夜盘调整不影响早盘；A50 沪深共同开市用 XSHG 代理（未单独 XSHE）。
5. **样本/前瞻**：2025–2026 已查看，非 clean OOS；2026 仅 YTD；2021 及以前仅预热；无 2027+；历史多次查看不能靠分块消除选择偏差。
6. **风险**：亚洲无止损、定时退出不能限制跳空；成本×2/延迟/联合更差；P 的 MNQ 净利因复利/定仓下降 8,016.30；固定 $50k/整数手非资金管理建议；实际执行/流动性风险未验证。
7. **分类**：机会短缺=否（验收上界 2022 起 555；实际 425；PASS；583 含 2021 预热仅作展示）；数据阻断=非无法计算，但存在实际合约/费率/tick/HKD 数据缺口→条件性；**经济失败=是**；**统计不确定=是**（均值/年化算术/CAGR/Sharpe 区间为负，**DD 差区间跨零、上界为正**；不能证明正 edge，也不是证明永久无效，足以不晋级）。

## 8. 独立 verify、测试、自审

- **verify（独立于 `shock_schedule.py`）**：从原始 15m + `exchange_calendars` 独立重建 4,205 行日历/信号/入场/退出表；核对现金假日 11 日、半日、零量、错位、r/q/信号/入场/退出/目标 ET；核对全部实际成交时间、open±1 tick 有效价、$3/边佣金、原生逐笔/逐日/归因；独立重算 funnel、各压力保护、暴露上限、**中心化 10,000 次 p/Holm**；**1,362 项检查 0 失败，exit 0**（`VERIFICATION.md`；权威 raw 为 `.research_cache/asia_session_20261215/results/verification.json`，research `results/verification.json` 为其副本）。
- **pytest**：**25 passed**；覆盖口径/时点/PIT、截断因果、去 exit bar、现金假日 q、零量/错位、引擎退出延期、原生盈亏、funnel、已知 bootstrap/Holm、diagnostics、B/不上晋级、verify 子进程，以及第15轮 Sharpe 年化/回撤含初始 1/CAGR 实际跨度/路径与措辞。
- **失败先行**：第14轮修复前 9 failed、第15轮统计修复前 7 failed，日志均保存；修复后总 25 passed；未事后调参、未重跑策略（r=0/现金假日/退出语义是按计划/复核修正，修正前结果未用于结论）。
- **干净重跑**：`run_all.py` 从空 active cache 重建；旧运行在 `backup_round14`；所有表/报告更新；本报告无旧值。
- **未改**：计划 SHA 未变；未改旧文件/标准/队列/git；未 outbound/飞书/券商/QC；未删除数据；`CODEX_TASK_QUEUE` 按用户本次禁止未改；旧报告/代码/测试/结果均备份于 `backup_round14/`。
- **未覆盖**：真实逐月合约、真实费率/保证金/换汇/成交、A50 tick 历史、逐日停市公告、2027+ 前瞻、真实滑点/流动性、执行延迟。

## 9. 文件、命令与复现

**本目录新增/更新**：`REPORT.md`、`VERIFICATION.md`、`A_FREEZE.md`、`A_BASELINE.md`、`B_OPPORTUNITIES.md`、`DATA_AUDIT.md`、`src/{config,engine,shock_schedule,build_feeds,a_baseline,b_opportunities,run_accounts,analyze,diagnostics,make_tables,run_all,verify,make_manifest}.py`、`tests/{test_study,test_round14_redo,test_round15_stats}.py`、`results/{summary,yearly,stress,gates,opportunities_*,ledger_*,diagnostics_*,verification.json,manifest.json}.csv/json`、`backup_round14/`（旧报告/源码/测试/结果/失败日志/rework_run1_results/accepted_round14）。
**权威中间件**：`.research_cache/asia_session_20261215/{baseline/audit.json,data/shock_schedule.csv,runs/<arm>/*,results/analysis.json,results/diagnostics.json,results/verification.json,results/VERIFICATION.md}`。
**副本位置**：`results/verification.json`、`VERIFICATION.md`、`results/manifest.json`、`results/diagnostics_*`、`results/opportunities_*` 是 research 目录副本；权威 raw 在 active cache。`verify.py` 同时写 `.research_cache/asia_session_20261215/results/verification.json` 与 `results/verification.json`，并复制 `VERIFICATION.md`。
**源依赖**：Python `/Users/yunshu/project/venv/bin/python`（backtrader、pandas、numpy、exchange_calendars）；只读输入 `.research_cache/crossmarket_20261215/`（feed_MNQ/MHI/CN、USDJPY、raw MHI/CN、sessions）、`.research_cache/nikkei_20261215/`（OSE raw/sessions）、`.research_cache/mnq_r8_20261214/`（R8 HALF_FAIL）；`futures_intraday/research/crossmarket_20261215/src` 的 R8 指纹/规则来源；旧运行 `.research_cache/asia_session_20261215_backup_round14/`。源文件依赖链：`config.py`→`build_feeds.py`→`shock_schedule.py`→`a_baseline.py`→`run_accounts.py`→`analyze.py`→`diagnostics.py`→`make_tables.py`→`verify.py`→`make_manifest.py`；`tests` 读 active cache + 旧输入；`run_all.py` 编排（约 5–6 分钟，会重跑账户）。**仅后处理重算**（本轮实际执行，不重跑账户）见下。

**从项目根 `/Users/yunshu/project/trades`（本轮实际：仅后处理，复用已验收缓存、不重跑策略）：**
```bash
/Users/yunshu/project/venv/bin/python futures_intraday/research/asia_session_20261215/src/analyze.py
/Users/yunshu/project/venv/bin/python futures_intraday/research/asia_session_20261215/src/diagnostics.py
/Users/yunshu/project/venv/bin/python futures_intraday/research/asia_session_20261215/src/make_tables.py
/Users/yunshu/project/venv/bin/python futures_intraday/research/asia_session_20261215/src/verify.py
/Users/yunshu/project/venv/bin/python futures_intraday/research/asia_session_20261215/src/make_manifest.py
# 回归
/Users/yunshu/project/venv/bin/python -m pytest futures_intraday/research/asia_session_20261215/tests -q
```
**全量从头复跑**（会重跑 A–E 账户，约 5–6 分钟）：
```bash
/Users/yunshu/project/venv/bin/python futures_intraday/research/asia_session_20261215/src/run_all.py
```
**顺序**：build_feeds→shock_schedule→A baseline→B 上界→C 全部账户/压力→B（含 M 入场）→analyze（gates/5-20-60/中心化 p/Holm/独立 cbb）→diagnostics（§3 非最终）→make_tables→verify→manifest。**本次实测**：A PASS；B 上界 PASS；C 会计/保护 PASS；D FAIL；verify 1,362/1,362 PASS；pytest 25/25 PASS。

## 独立 Codex review（第16轮，已写入交付）

- Codex 独立 review 已重跑：**25 tests passed**（104 warnings）、**verify 1,362 项 0 失败**。
- 独立从原生 daily 重算 **8 个账户**的年化/DD/Sharpe、逐笔入场、亚洲净额、固定成交毛利与成本，均对平；**认可有条件负面交付**。
- 边界：Codex **未重跑全账户**、**未验证实盘与实际合约**；本报告仍为条件性研究，不晋级/不前瞻/不交易。
- 本轮只做文档收尾与本地保存：修正 2021 预热/验收分母、fee_ratio 仅毛利为正笔、DD 差区间跨零表述，刷新 manifest；**未改代码、未重跑账户**（第15轮统计修正已在代码中，本轮仅文档）。

## 10. 最终裁决

**FAIL（经济失败；条件性；不晋级、不登记前瞻、不 paper、不实盘、不部署）。** 亚洲早盘首小时冲击反转在 2022–2026 已查看样本无净贡献：425 笔亚洲交易直接亏 **12,700.61 USD**，P 比 M 少 **20,716.91 USD**；CAGR/Sharpe/两种回撤/年胜率/成本与延迟/保证金/去市场/联合/5-20-60 分块区间全失败；仅扩大机会、MNQ 保护与各压力保护通过。**停止该假设，不调参重试；不改现有 MNQ 规则/标准/账户/队列。** 所有数字为上述假设下的条件结果；补齐实际合约/费率/保证金/tick/FX 与 2027+ 前瞻前，不得表述为“实证通过”。
