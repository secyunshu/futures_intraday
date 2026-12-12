# F03：门禁异步化全链路测试（2026-12-12）

## 已实现（fake broker + fake tape + 可控时钟 + 阻塞日线 fetch）

`mnq-v11/f03_integration_test.go`，全部 PASS（`go test -race -run TestF03`）：

| 场景 | 结果 |
|---|---|
| 日线接口阻塞时，持仓价格触及止损 | cycle 在 **<200ms** 内发出唯一 SELL，gate 保持 UNKNOWN（`TestF03BlockedDailyFetchDoesNotDelayStopExit`） |
| 后台刷新期间触发定时退出 | 已 latch 的 `next_open` 仓位照常退出（`TestF03TimedExitDuringGateRefresh`） |
| 上一 session 的 UP 快照 + 新 session 持仓止损 | 快照不授权新 session，但**止损退出照常**（`TestF03StaleGateSnapshotStillExitsPosition`） |
| 行情源持续异常 | `stop_loss` 退出不被行情错误阻塞（`TestF03QuoteFailureDoesNotBlockStopExit`） |

这些是**完整 chain**（Monitor.cycle → Engine.reconcile → 本地止损判断 → Engine.Exit → Broker.Place），
不是仅 atomic 快照读取测试。

## 尚未实现（NOT_RUN）

- **入场侧**完整链："信号 bar → gate UNKNOWN → 不 Place BUY"：需要在 fake App 中构造满足 ORB/B 的 15m 序列
  与 78 根历史结构，目前未实现；组件级断言（`gateAllows=false`、`buildSafety.Blocked=true`）已有单测。
- "跨交易日刷新未完成时平仓/入场"：跨日期的退出路径已由 stale-gate 测试覆盖；入场侧同上 NOT_RUN。
- 未运行即 **NOT_RUN**，不将组件测试标为 PASS。

## 命令

```bash
cd mnq-v11 && go test -race -count=1 -run 'TestF03' -v ./...
```
