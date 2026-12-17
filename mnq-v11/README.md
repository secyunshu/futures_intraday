# MNQ ORB60＋情况 B 模拟盘（当前标准 v1.3）

Go CLI 通过富途牛牛 App 读取实际月合约报价和 15 分钟线，通过 OpenD 执行美期期货模拟订单。`run` 按 [v1.3 策略标准](../docs/trend_lab/RULES_V1_3.md) 动态定仓，完整 v1.1 基础规则见 [RULES_COMBO.md](../docs/trend_lab/RULES_COMBO.md)。CLI 输出 JSON，启动制品及验收状态见 [动态定仓验收](DYNAMIC_ENTRY_REVIEW.md)。

## 查看与运行

```sh
cd /Users/yunshu/project/trades/futures_intraday/mnq-v11
bin/mnq-v11 status --dir "$PWD/runtime"
bin/mnq-v11 doctor
tail -f runtime/service.ndjson
```

- status 读取最近心跳。心跳过期或最近检测到故障时退出码为 1。ticker_feed 为 stream 时代表正在收到 App 逐笔推送。运行时文件保存在 runtime。
- `doctor` 只读核对 OpenD 模拟账户的 MNQ 净仓及工作委托，检查行情，并通过实时报价和账户预算预览动态定仓。`smoke --paper` 会实际做一手模拟往返，用独立状态文件，并与常驻程序互斥。
- 系统服务由用户态 LaunchAgent 管理，注销或关机时无法运行。caffeinate 阻止空闲休眠。止损和可选止盈由本机监测逐笔成交触发。行情明确断流、缓冲丢失或持仓恢复时，程序记下保护性退出原因。已锁定的保护性止损可借助健康的 OpenD 在夜盘报价断流后发出退出，未知回执继续阻止重复发单。
- 计划退出为下一 NYSE 交易日 09:30 美东。ORB 与情况 B 同根触发时 ORB 优先。默认止盈倍数 0，即保留 v1.1 的结构止损和定时退出。若开展带固定目标的独立纸面试验，可通过 --take-profit-r 指定倍数。
- US.MNQ2612 最后允许开仓日为美东 12 月 10 日。部署模板配置 --roll-to US.MNQ2703 --roll-on 2026-12-14，从换月日美东 09:00 开始检查。只有券商及本地状态均空仓、无工作或待确认订单，并且新约完成预热与报价检查，才将同一 journal 的活跃合约切换到新约。原因写入日志，切换后重启继续使用新约。新约最后可开仓日为 2027-03-11。
- `run` 按名义杠杆 3.5×、初始保证金及开仓佣金占权益 50% 和券商购买力取最大整手。模拟开仓佣金预留 $1.25/手。输入缺失、行情过期或一手超出预算时跳过。`--contracts` 用于离线 `protection-plan`。
- 下单前将手数和预算写入持久化状态。部分成交按已确认手数保护和退出。未知回执先查当日及历史订单，等待对账期间阻断重复发单。`entry_risk_fill` 记录成交价折算的杠杆和保证金占比。
- 平仓或冻结自动复跑前，先查看 status。服务的管理命令为下方两条，bootout 停止进程及本地保护。

```sh
launchctl print "gui/$(id -u)/local.trades.mnq-v11-paper"
launchctl bootout "gui/$(id -u)/local.trades.mnq-v11-paper"
```

## 构建与验证

```sh
go test -race ./...
go vet ./...
go build -trimpath -o bin/mnq-v11 .
```

Go 运行无第三方模块。sessions.csv 嵌入 2025 年第四季度至 2027 年 XNYS 交易日，含用于历史预热核对的 2025 年数据。指标保留已观察到的 CME 短时段 K 线，开仓仍受完整 NYSE 日历门禁。指标至少需要 200 根有效窗口 K 线及所用历史的连续性检查。设计与验收见 [DESIGN.md](DESIGN.md)、[REVIEW.md](REVIEW.md) 和 [口径复核](PARITY_REVIEW.md)。

2026-12-08 执行修复、换月与部署验收见 [项目快照](SNAPSHOT.md)。

**组合回撤熔断已按所有者决定移除**（理由与数据见 [风控复核](RISK_REVIEW.md)）。风险控制依赖：结构止损、手数选择，以及 §9 淘汰标准的只读监控（见 [§9 监控](MONITORING.md)：滑点、滚动 6 月 Sharpe、年笔数、单笔亏损、SPY 对比，写入 runtime/watch.json 与 health.json）。`protection-plan` 只生成带指定持仓 ID 的富途 Web REST 候选请求预览，供后续核对。

[LaunchAgent 模板](deploy/local.trades.mnq-v11-paper.plist) 使用动态入场，保留原合约与换月日期。迁移时将 `__MNQ_V11_DIR__` 替换为程序目录的绝对路径，启用前先核对合约日期、券商仓位及本地状态。

## 默认标准（v1.3，2026-12-17 生效：v1.2 + HALF_FAIL）

- **默认方案**：v1.3 = v1.2（v1.1 多头 + d200 趋势闸门）+ **ORB HALF_FAIL**；`run --paper` 默认同时开启 `--trend-gate=true` 与 `--half-fail=true`。DOWN 时常驻空仓不退出（2026-12-12 起移除隔夜漂移监控）。
- 默认开启：`run --paper` 会先算 MNQ 主连日线 SMA200（换月复权，PIT），**向下则不开新仓**，已有持仓的止损/次日 09:30 出场不变。可用 `--trend-gate=false` 显式关闭（仅用于对照/回滚）。
- HALF_FAIL：仅 ORB 仓位；同一入场日连续两根相邻完整 RTH 15 分钟 bar 收盘严格低于冻结的 ORB 区间下沿 `L - 1e-6` 时，下一根 bar 开盘减 `floor(原手数/2)`，只减一次、1 手不减；余仓保留原止损和次日 09:30 出场；B 不变；止损优先。`--half-fail=false` 可回退到旧 v1.2 对照（不是当前标准）。
- 附加文件：`runtime/trend_gate.json`（每日闸门状态）；`health.json.trend_gate` 包含 `up/close/sma200/bars/as_of/error`。
- `doctor` 会同时检查闸门可计算性（日线拉取 + SMA200 + 状态）；不可计算时按 DOWN 处理且预检失败。
- 规格：[docs/trend_lab/RULES_V1_3.md](../docs/trend_lab/RULES_V1_3.md)。v1.2 历史规格与预登记：`docs/trend_lab/RULES_TREND_GATE.md`、`research/trend_direction_20261211/FORWARD_PROTOCOL.md`。
