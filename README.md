# futures_intraday — 期货日内趋势跟踪研究

MNQ（微型纳斯达克100）15 分钟趋势跟踪的**数据 / 回测 / 模拟盘**一体化项目。

> **准备复核？先读 [复核指南](REVIEW_GUIDE.md)** —— 它给出阅读顺序、结论与证据对照、以及"当前判定是 WEAK_EVIDENCE / PAPER_ONLY"的原因。

**当前标准是 v1.1**。标准入场规则为最高 3.5× 名义杠杆、最多 50% 入场保证金预算、策略无固定手数上限。现有 Go 模拟程序按固定手数开仓。 [策略规则](docs/trend_lab/RULES_COMBO.md#6-标准入场风控) · [Go 模拟盘](mnq-v11/README.md) · [部署快照](mnq-v11/SNAPSHOT.md)
`docs/playbook.md`（v3.1）与 `live/`（Python 监控）都是**历史版本**，已被 v1.1 + Go 程序取代，`live/` 不在本仓库内。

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

## 运行（Go 固定手数模拟盘）

```bash
cd mnq-v11
go build -trimpath -o bin/mnq-v11 .
go test -race ./...                                  # 45 项测试
./bin/mnq-v11 status --dir runtime                   # 状态 + §9 指标
./bin/mnq-v11 run --paper --dir runtime \
    --contract US.MNQ2612 --entry-until 2026-12-10 --contracts 3 \
    --roll-to US.MNQ2703 --roll-on 2026-12-14
```

运行部署口径：**$50k / 3 手 ≈ 3.29×**；前向观察 2 周，观察指标与判定见 [FORWARD_PROTOCOL.md](mnq-v11/FORWARD_PROTOCOL.md)。

状态与监控输出（均不入库，在 `mnq-v11/runtime/`）：

```
state.json     持仓 / 挂单 / 最后处理 K 线（重启恢复用）
health.json    心跳 + §9 监控快照
watch.json     滑点 / 滚动 6 月 Sharpe / 年笔数 / 单笔亏损 / SPY 对比
equity.csv     每分钟净值采样
fills.jsonl    成交与滑点记录（有成交后生成）
service.ndjson 事件流
```

研究侧重跑方式见 `data/DATA.md`。

## 依赖

- 富途 App 已登录并开启「外部接口 → 允许外部程序访问」（提供行情，端口 11111）
- OpenD 运行中（提供模拟盘下单，端口 11112）
- `caffeinate -i -s` 防止系统休眠
