# 冻结的最小离线前瞻比较协议（HALF_FAIL 候选，2026-12-14）

状态：**仅协议；未启动任何服务/任务/推送/账户动作。** 本协议不构成部署或收益承诺。

## 候选与固定规则
- 候选：R7 HALF_FAIL（ORB60 连续两根相邻完整 15m 收盘严格低于冻结 L−1e−6，下一根开盘
  减 floor(原手数/2)，仅一次；余仓原止损/次日 NYSE 09:30；单手不减；B 不动）。
- 固定 L：信号时 RTH 首小时/前78根候选；固定成本 1.25/边、滑点1tick、50k、3.5×/50%。
- 禁止：改比例、改根数、加筛选器、用未来数据、手工成交、把历史当 OOS。

## 被动观察记录（只读，不交易）
每个前瞻交易日/信号记录 JSONL：
`session_date, signal_dt, sleeve, L, close1_label, close1, close2_label, close2,
decision_dt, trigger, action(partial/none), qty_orig, qty_partial, qty_rest,
entry_dt, entry_px, stop_px, partial_exit_dt, partial_exit_px, remainder_exit_dt,
remainder_exit_px, reason, fees, net, equity_signal, data_issue, source(paper/offline)`。
- 仅使用已收盘 bar；触发/减仓/余仓按固定规则；任何缺条/半日/异常记 `data_issue` 不补造。
- 观察窗：事前登记、连续未使用交易日 ≥ 与历史同规模（建议≥252日）；样本不足或规则偏离
  即暂停分析，不调参。
- 验收：独立按同一原生规则重算事件、费用、手数、止损优先与权益；与离线日志一致；
  统计含 252/504 滚动降回撤率、同时改善、CAGR 差与 bootstrap；不达标即停止。

## 禁止动作
不启动常驻任务、不下单、不推送、不改队列/服务/账户、不开放实盘；前瞻样本需另行事前授权。
