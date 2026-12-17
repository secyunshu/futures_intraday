# trend_lab · MNQ 15 分钟日内趋势策略研究

> 2026-12-06 完成。目标：以 MNQ 15 分钟 K 线为标的，探索日内趋势突破策略（含镜像做空），
> 给出量化规则、Backtrader 回测、按年收益/回撤/Sharpe，并与 SPY 长持对比。

## 先看什么

| 顺序 | 文件 | 内容 |
|---|---|---|
| 1 | [REPORT.md](REPORT.md) | **主报告**：数据/方法、12 家族广度、事件研究、出场与成本、最终规则、SPY 对比、稳健性、结论 |
| 2 | **[RULES_COMBO.md](RULES_COMBO.md)** | **组合规则 v1.1（ORB60 + 情况 B，含隔夜持有）**：历史基础规则、优先级、止损、仓位、结果、淘汰标准 |
| **2a** | **[RULES_V1_3.md](RULES_V1_3.md)** | **当前标准 v1.3（2026-12-17）**：v1.2 + ORB HALF_FAIL；默认方案、PAPER_ONLY |
| 2b | [RULES_TREND_GATE.md](RULES_TREND_GATE.md) | v1.2 历史规格：v1.1 + 日线 SMA200 趋势闸门（已被 v1.3 取代） |
| 2c | [SELF_REVIEW_RULES_COMBO.md](SELF_REVIEW_RULES_COMBO.md) | 对组合规则的自我 review：已通过项、P0/P1 问题、放行条件 |
| 2d | [PLAN_SITUATION_B.md](PLAN_SITUATION_B.md) | 情况 B 的 A–F 消融研究计划（对齐 GPT 第二段回答） |
| 2e | **[P0_REVIEW.md](P0_REVIEW.md)** | 四项 P0 的补完结果与 review |
| 2f | **[OOS_2019_REVIEW.md](OOS_2019_REVIEW.md)** | **真样本外 2019–2020 检验：失败 → 规则已归档（FALSIFIED_OOS）** |
| 2g | [SESSION_24H_REVIEW.md](SESSION_24H_REVIEW.md) | 全天/夜盘变体诊断：夜盘开新仓全亏；只有"RTH 入场+隔夜持有"有增量但 OOS 弱 |
| 2h | [WEEKLY_2026_REVIEW.md](WEEKLY_2026_REVIEW.md) | 2026 逐周检验（V1 隔夜版）：崩盘段小亏、4 月反弹段明显跑赢 |
| 2i | [PRE2020_OVERNIGHT_REVIEW.md](PRE2020_OVERNIGHT_REVIEW.md) | 2020 前数据边界（仅 2019 起）与 V1 分段：2019 +0.89%、2020Q1 −1.45% |
| 3 | [RULES.md](RULES.md) | 旧版单策略规则（ORB60），已被 RULES_COMBO 取代，保留作对照 |
| 3 | [DATA_AUDIT.md](DATA_AUDIT.md) | 数据审计：换月、交易日历、SPY/QQQ 基准口径 |
| 4 | [LITERATURE.md](LITERATURE.md) | 文献综述：ORB/Donchian/PDH 的实证证据与陷阱 |

## 一句话结论

**唯一在样本外仍稳健的日内趋势规则是「09:30–10:30 开盘区间突破 + 15 分钟 EMA50 趋势过滤
+ 区间另一侧宽止损 + 16:00 强平」；镜像做空不成立。**

2.5× 名义下：CAGR 15.3%、最大回撤 13.5%、Sharpe 0.88；同期 SPY 总收益 CAGR 16.9%、回撤 24.6%、Sharpe 1.00。
3× 名义下：CAGR 18.6%、回撤 16.3%。2022 年策略 +23.8%（SPY −18.9%），与 SPY 日收益相关 0.39。

## 代码与结果

```
research/trend_lab/
  tl_data.py / tl_signals.py / tl_event.py / tl_engine.py / tl_metrics.py / tl_bench.py / tl_run.py
  run_event_scan.py        事件研究（12 家族 × 过滤 × horizon）
  run_bt_batch.py          第一轮 56 组 Backtrader 回测
  run_bt_batch2.py         第二轮 48 组（区间另一侧止损/过滤器/空头/组合）
  run_sensitivity.py       参数敏感性（入场窗/趋势/ORB 长度/止损）
  run_placebo.py           随机日安慰剂
  run_final.py             最终候选完整评估
  make_report.py           汇总表与图
  results/                 全部 CSV
  results/audit/           数据审计脚本与输出（来自 data-audit）
  figs/                    图
```

## 关键图

- `figs/equity_vs_spy.png`：2.5× 名义 vs SPY 总收益（对数净值）
- `figs/annual_returns.png`：逐年收益对比
- `figs/cost_ladder.png`：滑点 vs 净盈亏

## 重要提醒

- 2024–2026 不是纯净预注册样本外（项目前期已观察过 2025–2026）。
- 利润高度集中（前 10 笔 54.1%），2025-04-09 单笔占 24.9%。
- 执行延迟 15 分钟即损失约一半 OOS 边际；必须自动化。
- 2.5× 名义单笔风险中位 3.3%、95 分位 7.2%；建议从 1–1.5× 起步。
- 上实盘前请按 RULES.md §8 做 3–6 个月纸面前向观察。
