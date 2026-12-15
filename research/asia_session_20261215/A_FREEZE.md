# A. 冻结、数据清单与基准（round-14 重做）

**计划唯一标准**：`futures_intraday/research/asia_session_20261215/PLAN_FINAL.md`，SHA-256 `e982675cce0a5ae3b87c7da7cfb106ee761aa78f4140ead293914f6915c6ab73`（与用户给定一致；未改计划）。**旧运行已先备份**：原 cache → `.research_cache/asia_session_20261215_backup_round14/`（独立缓存，未删除）；首轮返工运行 → 同备份下 `rework_run1/`；旧报告/测试/源码 → `backup_round14/`。本目录只新增/重写代码、测试、报告、小型汇总；标准/队列/旧文件/git/服务/券商均未改。

## 冻结项（round-14 增补）

- **引擎**：复用 `crossmarket_20261215` 的 MNQ v1.2/HALF_FAIL 原生 Backtrader 基准；`src/engine.py` 只增加亚洲首小时冲击路径（多空、无止损、定时退出、1× 名义/20% 初始保证金+开仓费、每北京日 1 笔、MNQ 空仓门控）、OSE 动态 USDJPY PIT、每臂窗口/压力、**退出缺失/零量延期**、**入场后敞口字段**。MNQ 逻辑未改。
- **旧基准**：R8 `HALF_FAIL`（非 R8 内部 B0）；600 信号、849 退出分笔、期末 466,610.86；`A_BASELINE.md`、`A_BASELINE` 逐日 0.00、逐笔一致。
- **日历（本轮修正）**：现金休市/公告半日使用 `exchange_calendars` 的 **XTKS（OSE）/ XHKG（MHI）/ XSHG（CN）** 会话与 `early_closes`；**不再用旧 n_rth 全日完整度**；展期仍用旧 `is_roll_excluded` 代理（实际逐月合约缺口，条件性）。A50 用 XSHG 作沪深共同开市日代理（未单独取 XSHE；沪深节假日一致假设）。
- **信号/执行**：观察 4 根完整正量、ET 对齐；等待/入场正量对齐；**退出 bar 不参与信号/入场判定**；退出缺失/零量由引擎等目标后首个正量 bar，记录延迟；没有可成交 bar 则保留仓位/残仓（本轮全样本退出可用，见 B；回归测试构造缺失/零量验证）。现金假日不入 q、不出现信号/成交。
- **时钟**：OSE 观察 08:00–09:00 北京（JST 09:00–10:00）；MHI 09:30–10:30 HKT；CN 09:30–10:30 SGT；信号后等一根 15m，入场结束标签 OSE 10:30 JST、MHI/CN 11:00 当地；退出 OSE 11:15 JST、MHI/CN 11:45 当地；IANA 转 ET，含 DST。
- **成本/保证金/FX**：MNQ 沿用 R8 1.25/边；亚洲 **$3/边**假设 + 1 tick 不利滑点；**亚洲所有成交（含入场/退出）有效价=open±1 tick**，原生截断用现金调整补齐并记 `native_price_points`；2× 压力 = 亚洲佣金×2 + 额外 1 tick；保证金 OSE 330k JPY / MHI 23,820 HKD / CN 1,000 USD；OSE 用 PIT USDJPY；**MHI 固定 7.8 联系汇率近似（无独立 USDHKD PIT；数据缺口/偏差，非完全满足计划“固定汇率仅诊断”）**；CN/MNQ USD；换汇成本未单列。
- **敞口**：入场前权益/名义/保证金+开仓费/偏离；事后核对 `entry_notional_pct ≤100%`、`entry_margin_pct ≤20%`；实际 dev 均为负（见 `diagnostics_exposure.csv`）。
- **窗口/样本**：信号 2021-06-01..2026-12-10；账户 2022-01-03 起（2021-12-31 锚 50k），连续至 2026-12-10；2022–2024 研究、2025–2026 复核、2026 YTD 单列；2025–2026 已查看，非 clean OOS；2027+ 前瞻未运行。
- **第15轮（仅后处理/报告）**：未改策略/参数/账户；`cbb_ci` 修正 Sharpe `sqrt(252)`、回撤含初始 1、CAGR 实际跨度；诊断措辞修正；`volume>0` 仅为 15m 成交可用性假设（无逐笔报价，不能证明开盘成交）；权威 `verification.json` 在 `.research_cache/asia_session_20261215/results/verification.json`，research `results/verification.json` 为副本；旧 accepted round14 备份在 `..._backup_round14/accepted_round14/`。
- **未改/未调参**：规则、阈值、成本、种子 20261215 未因结果调整；r=0 完整窗口与现金假日口径在复核后按计划修正并重跑，修正前结果未用于结论；未做参数搜索。

## 备份与可复现

- 备份：`.research_cache/asia_session_20261215_backup_round14/`（旧 cache/旧运行）；`backup_round14/`（旧报告、源码、测试、结果、失败测试日志 `round14_failing_first.log`、`rework_run1_results/`）。
- 本轮最终 `run_all.py` 从**空 active cache** 重建：`build_feeds`→`shock_schedule`→A 基准→B→C 原生账户→B→analyze→diagnostics→tables→verify；输出见 `REPORT.md` §9。
- `A` 结论：旧基准 600/849/466,610.86 通过（`A_BASELINE.md`）；本轮的现金假日/退出延期/零量修正不改变旧 MNQ 基准。
- **路径/源依赖**：active cache `.research_cache/asia_session_20261215/`（权威 raw：`.research_cache/asia_session_20261215/results/analysis.json`、`.research_cache/asia_session_20261215/results/diagnostics.json`、`.research_cache/asia_session_20261215/results/verification.json`、`.research_cache/asia_session_20261215/baseline/audit.json`、`.research_cache/asia_session_20261215/data/shock_schedule.csv`、`.research_cache/asia_session_20261215/runs/<arm>/*`）；research 副本 `results/verification.json`、`results/manifest.json`、`VERIFICATION.md`、`results/diagnostics_*`；只读依赖 `.research_cache/{crossmarket_20261215,nikkei_20261215,mnq_r8_20261214}`；Python 依赖 backtrader/pandas/numpy/exchange_calendars。`run_all.py` 仅用于全量重跑（会重跑账户）；本轮统计修正只跑 analyze/diagnostics/make_tables/verify/make_manifest。
