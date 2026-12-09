# 数据说明（DATA）

## 来源

全部行情由富途桌面端 **OpenAPIHost**（`data/futu_app.py`，端口 11111）导出，
走 App 的行情权限，不依赖截图或第三方源。

时间口径：**美东时间 ET（America/New_York）**，15 分钟 bar 的时间戳为**该 bar 的结束时间**。
这与 Futu App 的约定一致，也是研究脚本与 Go 程序共同的解析约定。

## 文件清单

| 文件 | 行数 | 时间范围 | 用途 |
|---|---:|---|---|
| `mnq_15m_full.csv` | 155,979 | 2020-04-01 ~ 2026-12-02 | 主研究集（含夜盘） |
| `mnq_15m.csv` | 35,682 | 2025-06-01 ~ 2026-12-02 | 近期子集 |
| `nq_15m_2019_2020.csv` | 30,873 | 2019-01-01 ~ 2020-04-27 | **真样本外**区间 |
| `spy_daily_ohlc.csv` | 1,678 | 2020-04-01 ~ 2026-12-03 | 基准对照 |
| `qqq_daily_ohlc.csv` | — | 同上 | 辅助对照 |
| `spy_daily.csv` | — | — | 旧口径（仅 close） |
| `GC_15m.csv` / `MES_15m.csv` / `CL_15m.csv` | — | — | 跨品种相关性检验 |

字段：`dt,open,high,low,close,volume`（股票指数日线为 `dt,open,close`）。

## 复现方式

```bash
source /Users/yunshu/project/venv/bin/activate
python data/futu_app.py test            # 冒烟：确认 OpenAPIHost 可达
python research/trend_lab/run_combined.py   # 组合策略回测（Backtrader 原生账户）
```

回测一律使用 **Backtrader 原生 broker / 订单 / 分析器**，自写向量化代码只用于前置诊断，
不作为最终收益结论（见仓库根 `README.md` 与项目约定）。

## 数据门禁

- 剔除 13 个半日与 45 个假日 session（EOD 平仓会落在错误时点），有效交易日 1,631 天
- `is_valid_day` 标记换月日等异常 session
- 详见 `docs/trend_lab/DATA_AUDIT.md`

## 授权

以上行情数据由富途 OpenAPI 导出，**仅供本仓库复核使用，请勿再分发**。
需要重新获取时，用 `data/fetch_full.py` / `data/fetch_symbol.py` 配合已登录的富途 App。
