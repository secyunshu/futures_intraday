# B. 信号与机会计数（round-14 重做；只计数，不看盈亏）

**口径**：2021-06-01..2026-12-10；本地交易日；排除**当地现金休市/公告半日**（exchange_calendars：XTKS/XHKG/XSHG）、旧展期代理（`is_roll_excluded`）、四根观察 K 缺失/零量/开盘错位；r=第4收/第1开−1；q=此前最近 60 个**合格且 allowed** 观察窗 |r| 升序第 48 项（1-based，不含今日）；|r| 严格 > q 且 q>0；方向=涨做空/跌做多。**不使用 MNQ 空仓掩码、不使用旧 eligible、不使用旧 n_rth 全日完整度、不以退出 bar 存在筛信号/订单**。

- **信号**（`signal_ok`）：观察完整 + allowed + q>0 + |r|>q；**与 wait/entry/exit bar 是否存在无关**。
- **入场可用**（`entry_available`/`trade_ok`）：wait/entry bar 存在、正量、ET 时间对齐；**与退出 bar 无关**。
- **退出可用**（`exit_available`）：exit bar 存在/正量/对齐；缺失时引擎**延期**到目标后首个可成交 bar，不丢信号/入场。
- 输出：权威 raw 在 `.research_cache/asia_session_20261215/results/opportunities_*`；research 副本 `results/opportunities_*`；源 `src/shock_schedule.py`、`src/b_opportunities.py`。

| 市场 | 有效信号 | 入场可用 | 退出可用 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| OSE | 263 | 263 | 263 | 12 | 44 | 56 | 51 | 48 | 52 |
| MHI | 253 | 253 | 253 | 10 | 55 | 43 | 52 | 50 | 43 |
| CN | 255 | 255 | 255 | 9 | 51 | 44 | 55 | 45 | 51 |
| **并集北京日期** | **583** | **583** | **583** | **28** | **110** | **112** | **117** | **107** | **109** |

- **信号总数 771**（OSE 263 + MHI 253 + CN 255）；全窗并集 **583** 个不同北京日期，其中 **2021 预热 28 日**；**2022–2026 为 555**；复核段 2025–2026 为 **216**。
- **现金假日/半日/展期**：按现金日历排除大量“期货仍开/现金休市”日（OSE 53、CN 97、MHI 0 个现金休市；MHI 公告半日 10 个；旧 `is_roll_excluded` 保留）。逐日计数见 `opportunities_by_market_year.csv`。
- **旧 eligible=False 但旧 trade_ok=True 的 11 日**逐项核对（`DATA_AUDIT.md` §2）：OSE 2 + CN 9 **全部是当地现金休市日**，本轮新 `allowed=False`、`signal_ok=False`、`trade_ok=False`；旧 `eligible` 的 `n_rth` 判定不能作为早盘条件。
- **M 入场 391**（2022 起）→ 20% 门槛 **79**；**验收用 2022 起 555（≥79/≥50）及复核 216（≥15）；583 含 2021 预热，仅作全窗展示，不作为验收分母**。**B 不触发机会不足停止**；C 阶段实际 425 笔（见 `REPORT.md`）。
