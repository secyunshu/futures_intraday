# 复核指南（Review Guide）

> 当前交付从 [2020–2026 结果](research/v11_replay/RESULTS.md) 及 [离线复现](research/v11_replay/README.md) 开始。下面的章节保留各阶段研究与故障核验的索引。涉及旧仓位参数、统计结论和部署状态时，以最新规则及验收记录为准。


本仓库是 MNQ（微型纳斯达克100）15 分钟日内趋势策略的**研究 + 回测 + Go 模拟盘**项目。
这份指南告诉你：从哪读起、每个结论的证据在哪、哪些能自己验证、哪些不能。

---

## 0. 先看这个：仓库里有两代规则，别读错

| 文档 | 状态 | 说明 |
|---|---|---|
| `docs/trend_lab/RULES_COMBO.md` | ✅ **现行标准（v1.1）** | ORB60 + 情况B 组合，隔夜持有，当前研究结论与模拟盘依据 |
| `docs/playbook.md` | ⚠️ **已归档（v3.1）** | 2026-12-03 的旧口径（BOLL/MACD/量能六条件），已被 v1.1 取代，**不要用它评估现状** |

`docs/ARCHIVE_strategy_v1.md`、`docs/strategy_v1_retraction.md` 记录了更早一代（v1）及其被证伪的过程。

---

## 1. 30 分钟速览路径

1. `docs/trend_lab/RULES_COMBO.md` — 现行规则：入场、止损、退出、仓位、淘汰标准
2. `docs/trend_lab/REPORT.md` — 主报告：版本对比、分年表现、SPY 对照、结论与局限
3. `docs/trend_lab/SELF_REVIEW_RULES_COMBO.md` — **自我审查结论**（见下方"当前判定"）
4. `mnq-v11/README.md` — Go 模拟盘怎么跑、状态怎么读

## 2. 2 小时深入路径

研究侧（按顺序）：

```
RULES_COMBO.md          规则定义
  ↓
P0_REVIEW.md            上线前 4 项 P0 检验（含硬失败项）
  ↓
OOS_2019_REVIEW.md      2019-01~2020-04 真样本外
  ↓
PRE2020_OVERNIGHT_REVIEW.md   2020 年前数据 + 隔夜版
  ↓
SESSION_24H_REVIEW.md   24 小时时段变体
WEEKLY_2026_REVIEW.md   2026 逐周表现（崩盘/急弹）
DATA_AUDIT.md           数据口径与门禁
LITERATURE.md           文献对照
```

工程侧：

```
mnq-v11/DESIGN.md              程序结构与状态机
mnq-v11/REVIEW.md              代码复核
mnq-v11/PARITY_REVIEW.md       Go 实现 vs Python 研究口径的逐笔对账
mnq-v11/RISK_REVIEW.md         回撤熔断为何被移除（含数据）
mnq-v11/MONITORING.md          §9 只读监控实现
mnq-v11/MONITORING_REVIEW.md   监控自审 + 真实故障记录 + 遗留风险
mnq-v11/LIVE_BLOCKERS.md       实盘阻断项实测清单
mnq-v11/BROKER_VERIFICATION.md 券商行为验收
mnq-v11/SNAPSHOT.md            当前部署快照
```

---

## 3. 当前判定（诚实结论，请以此为准）

`SELF_REVIEW_RULES_COMBO.md` 的判定是 **`WEAK_EVIDENCE / PAPER_TRADE_ONLY`**：

- 4 项 P0 检验中 **1 项硬失败**：Deflated Sharpe（N=200 → **DSR 0.80 < 0.95**），Bonferroni p=0.12
- 因此规则状态为"可进模拟盘、**不可实盘**"
- 2019-01~2020-04 真样本外：年化 +0.47%、Sharpe 0.25（弱正）
- 2020-04~2026-12 全样本（1 手/§50k）：CAGR 4.61%、最大回撤 −2.37%、Sharpe 1.44

**这意味着**：报告的收益数字来自**已被多次调参的同一段历史**，不能当作可外推的期望。

---

## 4. 结论 → 证据对照

| 结论 | 证据文件 | 原始结果 |
|---|---|---|
| 组合策略优于单 ORB | `docs/trend_lab/REPORT.md` | `research/trend_lab/results/combo_variants.csv` |
| 15 分钟 EMA50 对齐是唯一稳定增量 | `REPORT.md` §质量过滤器 | 同上 |
| 宽止损优于窄止损 | `REPORT.md` §止损 | 同上 |
| 2019-2020 真样本外为弱正 | `OOS_2019_REVIEW.md` | `results/p0_risk.csv`、`results/p0_placebo.csv` |
| 2026 逐周表现 | `WEEKLY_2026_REVIEW.md` | `results/weekly2026.csv` |
| 24 小时时段不更优 | `SESSION_24H_REVIEW.md` | `results/session24_variants.csv` |
| 多重检验后不显著 | `SELF_REVIEW_RULES_COMBO.md` P0-3 | 报告内嵌 |

---

## 5. 你能自己验证什么

**能**：

- `go test -race ./...` — 42 项测试，含 Go 实现与研究口径的逐笔对账（`mnq-v11/testdata/mnq_15m_parity.csv`）
- `go build ./...` — 无第三方依赖
- 重跑研究：`research/trend_lab/` 下的脚本用 Backtrader 原生 broker/订单/分析器；数据已随仓库提供
- 核对任何报告数字：对应的 `results/*.csv` 已包含（`*.pkl` 特征缓存未包含，可由 `tl_run.py` 重新生成）

**不能**：

- 复现实盘/模拟盘的券商行为（需要富途账户 + OpenD，且**美期 GTC 在模拟环境被服务端拒绝**，见 `LIVE_BLOCKERS.md`）
- 验证未来表现（样本只有一段 6.6 年历史，且以牛市为主）
- 验证数据源的商业授权（数据来自富途 OpenAPIHost，见 `data/DATA.md`）

---

## 6. 已知被自我推翻的结论（请一并复核）

项目保留了纠错记录，这些**不是**当前结论：

| 曾经的结论 | 现状 |
|---|---|
| v1.0 ORB 策略有效 | **证伪**：2019-2020 真样本外 −$550 / Sharpe −0.29（`strategy_v1_retraction.md`） |
| 风险预算法（按止损距离定仓）可行 | **否定**：会把 OOS Sharpe 从 0.84 打到 0.13–0.57（`RULES_COMBO.md` §6） |
| 回撤熔断能改善风险 | **移除**：1 手从不触发；只砍仓反而恶化回撤（`RISK_REVIEW.md`） |
| "实盘风险是回测的 2.5 倍" | **撤回**：该判断有误，见 `REVIEW.md` 附录 |

---

## 7. 建议重点质疑的 5 个点

如果你只挑几处深入，建议这几处：

1. **DSR 0.80 是否足以否定策略**（`SELF_REVIEW_RULES_COMBO.md` P0-3）
2. **2019-2020 真样本外只有 Sharpe 0.25**，2020 后的好表现是否只是同一段牛市
3. **隔夜持仓的尾部风险**：结构止损在跳空时失效，实测 3 手最差一夜约 −18%
4. **样本内调参痕迹**：`WEEKLY_2026_REVIEW.md` 与 `SESSION_24H_REVIEW.md` 的阈值均在同一段历史选取
5. **Go 实现与研究口径是否真的等价**：看 `PARITY_REVIEW.md` 的逐笔对账方法与残留差异（2026-06-12 因换月日排除而不同）

---

## 8. 数据与授权

`data/` 下为富途 OpenAPIHost 导出的行情 CSV，**仅供本仓库内部复核使用，不要再分发**。
字段口径、时间范围、重取方式见 `data/DATA.md`。
