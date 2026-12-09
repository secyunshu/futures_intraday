> ⚠️ **已归档（v3.1，2026-12-03）**：本文档描述的是 BOLL/MACD/量能六条件旧口径，已被 v1.1 取代。
> **当前标准见 [RULES_COMBO.md](trend_lab/RULES_COMBO.md)**；本文仅保留作历史对照。

# MNQ 日内趋势跟踪 · 规则 v3.1（2026-12-03 固化）

> 时间口径：**全部使用美东时间 ET**（America/New_York）。
> 标的：`US.MNQmain` 微型纳斯达克100期货（1 点 = $2/手，tick 0.25 = $0.5）。
> 周期：15 分钟 K 线，指标 BOLL(20,2) / ATR(14) / MACD(12,26,9) / 量能。

## 1. 入场（做多，做空镜像）

| # | 条件 | 定义 |
|---|---|---|
| 1 | 体制 | `MID − MID[2根前] ≥ +2` 且 `close ≥ MID − 0.5×ATR` |
| 2 | 突破 | `close ≥ max(前3根 high) + 0.1×ATR` |
| 3 | 延伸 | `|close − MID| ≤ 2.5×ATR` |
| 4 | 振幅 | `(high − low) ≤ 2.0×ATR`（挡脉冲棒） |
| 5 | 动能 | `MACD柱 > 0` 且 `柱 ≥ 前一根` 且 `DIF > DEA` |
| 6 | 量能 | `本根量 ≥ 1.1 × 前 8 根成交量中位数` |

六条全过才入场。**逐笔（tape）已从门槛中移除**（v3.1），仅记录不否决。

## 2. 出场

- 初始止损 = `entry ∓ risk`，其中 `risk = clamp(max(0.7×ATR, 距前3根摆动极值), 0.6×ATR, 1.2×ATR)`
- `+1.0R` → 止损移到入场价（保本）
- `+1.5R` → TP1 平一半；此后移动止损 = `最高价 − 1.5×ATR`（空头镜像）
- `+3.0R` → TP2 全平
- 时间止损：60 分钟未达 +0.5R → 平仓
- 结构止损：仍 <1R 时，连续 2 根 15 分收盘跌破 `MID − 0.5×ATR`（空头镜像）→ 平仓

## 3. 执行约束

- 单笔 1 手（模拟盘）
- 信号 bar 收盘后价格若已跑超 **0.3R** → 视为过期信号，不追（`ENTRY_STALE`）
- 风控：连续 3 次止损 或 当日 −3R → 停手

## 4. 数据源

富途桌面端 OpenAPIHost（`127.0.0.1:11112`，经 `futuapp-cli`）——走 App 自身行情权限：
- `get-kline`：实时 15 分 K（需先 subscribe `kl_15min`）
- `request-history-kl`：历史 K 线，分页
- 已回补：**2025-06-01 → 2026-12-03，共 35,729 根 15 分 bar**（`data/mnq_15m.csv`）

## 5. 变更历史

| 版本 | 变更 | 依据 |
|---|---|---|
| v2 | 15 分主 + 1 分盯盘；留空间 = `close ≤ UPPER − 0.5ATR` | — |
| v3 | 删留空间，改 `|close−MID| ≤ 2.5ATR`；新增振幅 ≤2.0ATR | 12/01 该规则连挡 5 次合格突破 |
| **v3.1** | 取消逐笔门槛；新增 ENTRY_STALE；bar 过期 4→16 分钟 | 7/7 信号被逐笔反向否决，机制缺陷 |

## 6. 未决假设

见 `docs/hypotheses.md`。

---

## 7. 系统实现（API 版，2026-12-03）

### 数据/交易分工（实测确认）

| 用途 | 通道 | 端口 | 说明 |
|---|---|---|---|
| 行情 | 富途 App 的 OpenAPIHost（`futuapp-cli`） | 11111 | 走 App 自身行情权限，不需要行情卡 |
| 模拟盘下单 | OpenD | 11112 | App 不暴露模拟账户，且 CLI 无下单接口 |

证据：
- `futuapp-cli --help` 全量命令无 place/modify/cancel
- 直连 App 通道 `place_order(acc_id=<paper-id>)` → `Nonexisting acc_id`
- App `get-acc-list` 只返回 2 个 REAL 账户；OpenD 返回 4 个 FUTURES 模拟账户

OpenD 端口原本也是 11111，被 App 占用后改为 11112（`~/.com.futunn.FutuOpenD/UI/OpenD.xml`，原文件备份 `.bak`）。

### 运行组件

```
live/monitor.py   每分钟一轮：取 15 分 K → 算指标 → v3.1 判定 → 下单/管理持仓
live/exec.py      执行层：硬编码 acc_id=<paper-id> + SIMULATE，仅限价单
live/state.json   持仓与日内风控状态
live/trades.csv   每笔开平仓流水（含 R、美元、原因、日内累计）
live/heartbeat.json 心跳（最近一轮的判定结果）
```

### 以券商为准的对账

每轮开始先查模拟盘持仓，三种情形：
- 券商有仓、本地无 → **接管**（按 1×ATR 重建风险与止损）
- 券商与本地方向/数量不一致 → **以券商为准**
- 券商空仓、本地有 → **清空本地**

### 风控闸门（日内）

- 当日累计 ≤ **−3R** → 停手
- 连续 **3 次止损** → 停手
- 跨日自动重置（按 ET 日期）

### 运行环境

- `caffeinate -i -s` 防止系统休眠（**允许显示器休眠**，因为不再依赖截图）
- 依赖 App 保持登录运行 + OpenD 保持运行
