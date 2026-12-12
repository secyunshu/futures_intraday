# PAPER 启动检查清单（12-14 换月后）

前置：仍为 PAPER_ONLY；未通过检查不得启动；启动需 owner 明确授权。

## A. 换月与门禁
- [ ] 12-14 实际切换已发生，`roll_gap_review.py --date 2026-12-14 --fetch` 取证完成
- [ ] owner 审核 gap 数值（符号/量级），更新 `mnq-v11/roll_gaps.csv`（全精度）
- [ ] 更新 `mnq-v11/roll_schedule.csv`：12-14 行 status pending → reviewed_gap（或 no_gap）
- [ ] `go test -run 'TestGateFixtureParity|TestRollCoverage' ./...` 通过
- [ ] 重新编译，记录 binary SHA-256、`gate` 版本串（cal-/roll-/sched-）

## B. 启动前
- [ ] `./bin/mnq-v11 doctor`：账户平仓、无工作委托、行情/日线可计算；记录输出
- [ ] 账户/合约/环境校验通过（paperEnvironment=US_FUTURES_SIMULATE）
- [ ] `runtime/` 为新目录或已确认旧状态安全（无持仓/未知单/保护）
- [ ] 记录 run_id、首根评估 bar、启动时间到 `runtime/ops.log`
- [ ] 服务以 LaunchAgent/caffeinate 方式常驻；watchdog 在跑

## C. 启动命令（示例，需 owner 授权后执行）
```sh
cd mnq-v11
./bin/mnq-v11 run --paper --dir runtime \
  --contract US.MNQ2703 --entry-until 2027-03-19 \
  --roll-to US.MNQ2706 --roll-on 2027-03-15
```

## D. 启动后
- [ ] `health.json` 出现 strategy=mnq-v1.2 / git_sha / run_id / safety / trend_gate
- [ ] 当日门禁状态与独立重算一致；UNKNOWN/DOWN 记录原因
- [ ] 无订单日也保留 ops 记录；每周对账成交/权益/滑点
- [ ] 观察目标：12 周且 ≥20 笔完整往返；券商证据/外部告警未齐前仍不得 LIVE
