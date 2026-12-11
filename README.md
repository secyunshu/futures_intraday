# futures_intraday — 期货日内趋势跟踪研究

MNQ（微型纳斯达克100）15 分钟趋势跟踪的**数据 / 回测 / 模拟盘**一体化项目。

**MNQ v1.1** 使用 15 分钟 ORB60 与结构突破信号，每天至多开一次多仓。采用结构止损，未触发止损时于下一 NYSE 交易日美东 09:30 退出。开仓按最高 3.5× 名义杠杆及 50% 初始保证金和佣金预算动态定仓，策略无固定手数上限。研究状态为 `WEAK_EVIDENCE / PAPER_ONLY`。

> **2026-12-11 标准升级（PAPER）：MNQ v1.2 = v1.1 多头规则 + 日线 SMA200 趋势闸门** ——
> MNQ 前一日收盘在 200 日简单均线上方才允许按 v1.1 开多，否则空仓；15 分钟信号、只做多、结构止损、
> 隔夜持有、次日 09:30 出场、≤3.5× 名义 / ≤50% 保证金预算全部不变。
> 规格 [docs/trend_lab/RULES_TREND_GATE.md](docs/trend_lab/RULES_TREND_GATE.md) ·
> 预登记 [research/trend_direction_20261211/FORWARD_PROTOCOL.md](research/trend_direction_20261211/FORWARD_PROTOCOL.md) ·
> 状态仍为 `WEAK_EVIDENCE / PAPER_ONLY`，仅用于模拟盘/纸面分享。

> **默认方案（2026-12-12 起）**：v1.2 即默认运行与展示方案——Go 模拟盘 `--trend-gate` 默认开启；
> 隔夜漂移监控已移除（回测无效），`run` 在 DOWN 时保持常驻空仓、不退出。

| 想做什么 | 入口 |
|---|---|
| 读策略和风控 | [规则说明书](docs/trend_lab/RULES_COMBO.md) |
| 当前 PAPER 标准 v1.2（趋势闸门） | [趋势闸门规格](docs/trend_lab/RULES_TREND_GATE.md) |
| 看 2020–2026 对 QQQ 回测 | [逐年结果与压力测试](research/v11_replay/RESULTS.md) |
| 在自己电脑复算 | [复现指南](research/v11_replay/README.md) |
| 查看模拟程序 | [Go 模拟盘与验收](mnq-v11/README.md) |

### 无账号快速体验

使用 Python 3.14。在仓库根目录运行：

```sh
python -m pip install -r research/v11_replay/requirements.txt
python research/v11_replay/replay.py --demo
```

示例使用合成价格，约 10 个交易日，写出成交和日净值。完整历史复跑使用自己获授权的 MNQ 和 QQQ 输入。 [复现步骤与输入指纹](research/v11_replay/README.md)

`docs/playbook.md`（v3.1）及早期日内策略报告为历史研究。 [历史审查导航](REVIEW_GUIDE.md)

## 数据源
富途桌面端 OpenAPIHost（走 App 行情权限，不依赖截图）：
```bash
python data/futu_app.py test        # 冒烟测试
```
- 历史：`data/mnq_15m.csv`（2025-06-01 → 2026-12-03，35,729 根 15 分 bar）
- 实时：`get-kline`（订阅 `kl_15min`）、`get-ticker`、`get-order-book`

## 目录
```
data/       行情抓取脚本与 CSV（口径见 data/DATA.md）
research/   Python 研究脚本 + Backtrader 回测（研究引擎在 research/trend_lab/）
docs/       研究文档（现行规则 RULES_COMBO.md；playbook.md 为已归档的 v3.1）
mnq-v11/    Go 模拟盘程序（当前标准实现）+ 设计/复核/风控文档
```

## 约定
- 所有时间用美东 ET
- 回测一律用 Backtrader 原生 broker / 订单 / 分析器（见项目根 AGENTS.md）
- 自写向量化代码只用于数据门禁与参数预筛，**不得作为最终收益结论**

## 运行（Go 动态定仓模拟盘）

```bash
cd mnq-v11
go build -trimpath -o bin/mnq-v11 .
go test -race ./...
./bin/mnq-v11 status --dir runtime                   # 状态 + §9 指标
./bin/mnq-v11 run --paper --dir runtime \
    --contract US.MNQ2612 --entry-until 2026-12-10 \
    --roll-to US.MNQ2703 --roll-on 2026-12-14
```

动态版的前向观察从有效启动开始计时，观察指标与判定见 [FORWARD_PROTOCOL.md](mnq-v11/FORWARD_PROTOCOL.md)。

状态与监控输出（均不入库，在 `mnq-v11/runtime/`）：

```
state.json     持仓 / 挂单 / 最后处理 K 线（重启恢复用）
health.json    心跳 + §9 监控快照
watch.json     滑点 / 滚动 6 月 Sharpe / 年笔数 / 单笔亏损 / SPY 对比
equity.csv     每分钟净值采样
fills.jsonl    成交与滑点记录（有成交后生成）
service.ndjson 事件流
```

研究侧最新重跑方式见 [复现指南](research/v11_replay/README.md)。

## 依赖

- 富途 App 已登录并开启「外部接口 → 允许外部程序访问」（提供行情，端口 11111）
- OpenD 运行中（提供模拟盘下单，端口 11112）
- `caffeinate -i -s` 防止系统休眠
