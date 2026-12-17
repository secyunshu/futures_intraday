# futures_intraday — 期货日内趋势跟踪研究

MNQ（微型纳斯达克100）15 分钟趋势跟踪的**数据 / 回测 / 模拟盘**一体化项目。

**MNQ v1.3（当前标准 / PAPER）** = v1.2（v1.1 多头 + 日线 SMA200 趋势闸门）+ **ORB HALF_FAIL**：ORB 入场后同一交易日，连续两根相邻完整 15 分钟 RTH bar 收盘严格低于冻结的区间下沿 L 时，下一根 bar 开盘减 `floor(原手数/2)`；只减一次、1 手不减，余仓保留原结构止损、隔夜持有和下一 NYSE 交易日 09:30 出场；B 不变、止损优先。研究状态仍为 `WEAK_EVIDENCE / PAPER_ONLY`；这是默认运行与展示方案，仅用于模拟盘/纸面。
R8 统一门禁口径复算（2026-12-14，2020-04-27–2026-12-10）：**B0 +842.2% / 最大回撤 −22.1% / Sharpe 1.77**；**HALF_FAIL（当前 v1.3 默认）+833.2% / −16.5% / 1.97**。旧日线口径的 +948.5%/−17.3%/1.84 保留为历史报告。

**底层规则（v1.1）**：15 分钟 ORB60 与结构突破信号，每天至多开一次多仓；结构止损，未触发止损时于下一 NYSE 交易日美东 09:30 退出；按最高 3.5× 名义杠杆及 50% 初始保证金和佣金预算动态定仓，无固定手数上限。v1.1 是 v1.3 的规则内核，证据状态不变。

> 2026-12-12 起：隔夜漂移监控已移除（回测无效）；Go 模拟盘 `--trend-gate` 默认开启，DOWN 时常驻空仓、不退出。
> 2026-12-17 起：`--half-fail` 默认开启（v1.3）；所有者决定将 R8 HALF_FAIL 直接升级为默认，跳过前瞻观察；证据仍为 `WEAK_EVIDENCE / PAPER_ONLY`，无独立 OOS。

| 想做什么 | 入口 |
|---|---|
| 读当前标准（v1.3） | [v1.3 规则说明书](docs/trend_lab/RULES_V1_3.md) |
| 底层 v1.1 规则 | [RULES_COMBO.md](docs/trend_lab/RULES_COMBO.md) |
| v1.2 历史规格（SMA200 闸门） | [RULES_TREND_GATE.md](docs/trend_lab/RULES_TREND_GATE.md) |
| HALF_FAIL 的 R8 证据与升级记录 | [R8 REPORT](research/mnq_r8_20261214/REPORT.md) / [ADOPTION](research/mnq_r8_20261214/ADOPTION.md) |
| 看 2020–2026 对 QQQ 回测（v1.1 历史） | [逐年结果与压力测试](research/v11_replay/RESULTS.md) |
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
docs/       研究文档（当前规则 RULES_V1_3.md；v1.2/v1.1 历史规则保留；playbook.md 为已归档的 v3.1）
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
    --contract US.MNQ2703 --entry-until 2027-03-11 \
    --roll-to US.MNQ2706 --roll-on 2027-03-15 \
    --half-fail=true
```

v1.1 的历史前向观察协议见 [FORWARD_PROTOCOL.md](mnq-v11/FORWARD_PROTOCOL.md)；v1.3 由所有者直接升级、未启动前瞻观察，见 [ADOPTION.md](research/mnq_r8_20261214/ADOPTION.md)。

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
