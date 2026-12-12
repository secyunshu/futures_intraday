# 换月 gap 复核脚本与验证（WP2/G05）

脚本：`roll_gap_review.py`（冻结审计方法：RTH 09:45 open − 前一交易日 16:00 close − base × QQQ 缺口；
到期日前 2–6 个交易日候选、取超额最大且 ≥0.3% 的一天）。

## 1. 历史回验（本地数据）

```
validated 17/17 rolls; max |diff| = 0.0000 pts
source sha256 = 293e7df6c614ca87ce929a405a6f09738763c1ed4c7065d312f08ff444203214
```

`roll_gap_validation.csv` 保存每一行的 table/recomputed/diff（全部 0.0）。

## 2. 真实 App 数据端到端验证（read-only）

```
python research/live_readiness_20261212/roll_gap_review.py --date 2026-09-14 --fetch
```

输出与历史表一致：

```json
{"roll_day":"2026-09-14","prev_day":"2026-09-11","prev_close":29386.5,"roll_open":29194.75,
 "actual_gap":-191.75,"qqq_ret":-0.01616355,"expected_gap":-474.990219,"excess_gap":283.240219}
```

历史表值 283.2402186380899 → 差 <1e-6。说明 **App 历史 + 本脚本**可以在切换后直接产出待审核 gap。

## 3. 2026-12-14 切换后的操作（owner 审核）

```bash
# 切换发生后（有 12-14 09:45 及 16:00 bar 时）：
python research/live_readiness_20261212/roll_gap_review.py --date 2026-12-14 --fetch
# 人工核对证据（价格/时间/QQQ 缺口），确认符号与量级；
# 将 roll_day,excess_gap 追加到 mnq-v11/roll_gaps.csv（全精度），
# 跑 go test -run TestGateFixtureParity 并记录新的 roll-… 版本哈希。
```

**脚本不会自动写 roll_gaps.csv**：必须 owner/复核人确认后手动追加；追加前门禁保持 UNKNOWN。

## 4. 边界

- 到期锚点法假设"季度第三个周五前 2–6 个交易日内切换"；若数据源延迟或切换异常，候选可能为空 → 脚本会失败并提示，需人工核查。
- QQQ 基准若缺失，不得跳过基准直接使用原始跳空。
