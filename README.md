# futures_intraday — 期货日内趋势跟踪研究

MNQ（微型纳斯达克100）15 分钟趋势跟踪的**数据 / 回测 / 实盘监控**一体化项目。

当前 v1.1 的运行说明、规则及保存状态见 [Go 模拟盘](mnq-v11/README.md)、[v1.1 规则](docs/trend_lab/RULES_COMBO.md) 和 [项目快照](mnq-v11/SNAPSHOT.md)。下面的 Python 监控说明属于本地历史版本。

## 数据源
富途桌面端 OpenAPIHost（走 App 行情权限，不依赖截图）：
```bash
python data/futu_app.py test        # 冒烟测试
```
- 历史：`data/mnq_15m.csv`（2025-06-01 → 2026-12-03，35,729 根 15 分 bar）
- 实时：`get-kline`（订阅 `kl_15min`）、`get-ticker`、`get-order-book`

## 目录
```
data/       数据抓取与清洗
research/   Backtrader 回测（策略口径以 docs/playbook.md 为准）
live/       实时监控（API 版，替代早期截图+OCR 方案）
docs/       playbook（规则）、hypotheses（未决假设）
```

## 约定
- 所有时间用美东 ET
- 回测一律用 Backtrader 原生 broker / 订单 / 分析器（见项目根 AGENTS.md）
- 自写向量化代码只用于数据门禁与参数预筛，**不得作为最终收益结论**

## 运行

```bash
# 单轮（定时任务实际调用的就是这个）
source /Users/yunshu/project/venv/bin/activate
python live/monitor.py

# 只读不交易
python live/monitor.py --status
```

状态与流水：
```
live/state.json      持仓 + 日内风控计数
live/trades.csv      成交记录（ts/event/side/entry/exit/risk/R/usd/reason/day_R）
live/heartbeat.json  最近一轮判定（含价格、指标、verdict）
```

## 依赖

- 富途 App 已登录并开启「外部接口 → 允许外部程序访问」（提供行情，端口 11111）
- OpenD 运行中（提供模拟盘下单，端口 11112）
- `caffeinate -i -s` 防止系统休眠
