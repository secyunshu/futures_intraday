# 换月 gap 复核模板（主连切换）

触发：`trend_gate.valid=false` 且 reason 为 `roll gap table ... no reviewed gap for the <date> switch`。

## 工具

```bash
# 历史回验 / 切换后复核（read-only，不写表）：
python research/live_readiness_20261212/roll_gap_review.py                      # 17 次历史换月自检
python research/live_readiness_20261212/roll_gap_review.py --date 2026-12-14 --fetch
```

方法验证记录：[research/live_readiness_20261212/ROLL_GAP_REVIEW_EVIDENCE.md](../../research/live_readiness_20261212/ROLL_GAP_REVIEW_EVIDENCE.md)
（17/17 历史复现；App 数据对 2026-09-14 复现历史值 283.240219，差 <1e-6）。

## 步骤
1. **确认切换**：记录 provider 主连切换日、旧/新合约代码、可用时间（ET/UTC）、数据源标识。
2. **取证据**：切换日前后旧合约与新合约的同一时段（至少切换前最后 1 个完整 session 与切换后首个完整 session）15m 收盘。
3. **计算超额缺口**（与冻结研究同法）：`actual_gap - expected_gap`，其中 expected_gap 用切换前若干 session 的日历价差中位数；
   保留原始证据、方法版本、available_at。
4. **审核**：owner/复核人确认数值符号与量级合理（允许真实负/零 gap）；**不得**因为"历史上都为正"而拒绝负值。
5. **更新**：将 `roll_day, excess_gap` 追加到 `mnq-v11/roll_gaps.csv`（全精度，不排序乱序/不重复）；
   重新生成 fixture 并跑 `TestGateFixtureParity`；记录新 `roll-…` 版本哈希。
6. **记录**：本模板复制为 `docs/live_readiness/roll_review_<date>.md`，附证据哈希；更新 `gateRollVersion` 来源说明。
7. 在复核完成前：门禁保持 **UNKNOWN**，禁止新开仓；已有持仓保护/退出不受影响。

## 当前待办
- **2026-12-14** MNQ2612→MNQ2703 切换：表止于 2026-09-14，需按上述流程复核后更新；此前门禁 UNKNOWN（预期）。
