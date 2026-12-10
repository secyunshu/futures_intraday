# 复现 MNQ v1.1 与 QQQ

这是 2026-12-10 保存的标准回测。先看 [逐年结果](RESULTS.md) 和 [正式规则](../../docs/trend_lab/RULES_COMBO.md)。这套 Python 回放只读取历史行情并写本地输出。Go 模拟盘是另一个入口，见 [动态定仓验收](../../mnq-v11/DYNAMIC_ENTRY_REVIEW.md)。

## 1. 无行情试跑

用 Python 3.14 建立独立环境。以下命令从仓库根目录运行：

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r research/v11_replay/requirements.txt
python research/v11_replay/replay.py --demo
python -m unittest discover -s research/v11_replay -v
```

Windows PowerShell 用 `.venv\\Scripts\\Activate.ps1` 激活环境，其余命令一致。试跑使用程序生成的价格，预期打印 10 个交易日、9 笔 MNQ 开仓、峰值 3 手，并生成同日期的 QQQ 对照。输出默认在 `research/v11_replay/work/demo/`。

## 2. 准备历史输入

本次新增行情由读者用获授权的来源取得。仓库已有较早的行情档案，其使用范围以原来源授权为准。完整回放需要两份归一化 CSV。列为 `dt,open,high,low,close,volume`，价格单位为美元或指数点，日期按纽约时间，CSV 内省略时区。MNQ 时间戳为 15 分钟 bar 的**结束时间**，保留 Globex 夜盘。QQQ 是未复权日线。现金分配金额和除息日已随包提供。

| 文件 | 共同日期范围 | 参考行数 |
|---|---|---:|
| `mnq_raw.csv` | 2020-04-26 夜盘预热至 2026-12-09 16:00 ET | 156,246 |
| `qqq_raw.csv` | 2020-04-24 至 2026-12-09，首行用作初始权益锚点 | 1,666 |

在 macOS 的富途牛牛桌面端登录、开启本机外部接口并确认行情权限后，可以导出到 Git 忽略的默认目录：

```sh
python research/v11_replay/export_futu.py
```

若已持有合法本机存档，可以通过 `--mnq-base /path/to/licensed-mnq.csv` 只补尾段。也可直接从自己的数据源导入两份 CSV。导出脚本使用已安装的富途桌面端本机接口，无下单或账号配置路径。行情授权和访问权益见 [富途行情权限](https://openapi.futunn.com/futu-api-doc/intro/authority.html) 与 [CME 行情授权](https://www.cmegroup.com/market-data/license-data.html)。

## 3. 完整复算与核对

```sh
python research/v11_replay/replay.py
```

默认读取 `research/v11_replay/work/inputs/`，写入 `research/v11_replay/work/results/`。可通过 `--input-dir` 和 `--output-dir` 配置自己的路径。程序验收 OHLCV、日期、数据指纹、原生账户对账，并自动比较仓内的 [参考结果](reference/)。归一化 SHA-256 为：

```text
b2e8ed5c24f4423fdb125bc17609a48b27bf1050813fbef8815c62495151c368  mnq_raw.csv
3c28d565332b99bb948e4c066eb942a990e5e4f66e22a56581f9bdedd547a05e  qqq_raw.csv
```

指纹计算先按规定列序读入、将数字统一成九位小数，再输出 LF 换行的标准 CSV。若数据商只修订正成交量，回放会核对时间、OHLC 与成交量是否为零的标记，匹配时仍验证参考结果。价格、时间或零量标记变化须用 `--allow-input-drift` 明确选择，结果用于对照。

| 文件 | 内容 |
|---|---|
| `yearly_comparison.csv` | 年度收益、最大日末回撤、Sharpe，以及全期 CAGR |
| `mnq_sensitivity.csv` | 保证金、滑点、10 手上限和原始主连撮合情景 |
| `contracts_by_year.csv` | 每年开仓笔数、手数中位数及峰值 |
| `equity_comparison.csv` | 同交易日的两条日末权益曲线 |
| `*_trades.csv` 和 `*_daily.csv` | 供本机核对的逐笔成交与日权益 |

逐笔和行情数据留在本机。研究限制见 [结果与审查](RESULTS.md)。
