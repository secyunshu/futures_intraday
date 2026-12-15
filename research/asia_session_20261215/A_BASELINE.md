# A. 旧 R8 HALF_FAIL 原生基准复跑与逐笔/逐日对账

- **运行**：`python futures_intraday/research/asia_session_20261215/src/a_baseline.py`（新引擎，Backtrader 原生；旧窗 2020-04-27..2026-12-10；$50k；1 tick 滑点；MNQ 1.25/边；HALF_FAIL 原语义）。
- **对照**：`.research_cache/mnq_r8_20261214/round1_20261214_r4/HALF_FAIL_{trades,daily}.csv`。
- **结果**（权威 raw：`.research_cache/asia_session_20261215/baseline/audit.json`）：

| 项目 | 实测 | 目标 | 结论 |
|---|---:|---:|---|
| 入场信号 | 600 | 600 | PASS |
| 退出分笔 | 849 | 849 | PASS |
| R8 行数 | 849 | 849 | PASS |
| 期末权益 | 466,610.860419 | 466,610.86 | PASS（差 0.000419，≤0.01） |
| 逐日最大绝对误差 | 0.000000（n=1667） | ≤0.01 | PASS |
| 信号时点逐笔一致 | true（600/600） | true | PASS |
| 入场时点/价格/原始手数一致 | true（600/600） | true | PASS |
| 退出时点/手数/价格一致 | 849/849；误差 0.0 | 全部 | PASS |
| 出场构成 | NEXT_0930 429 + HALF_FAIL_PARTIAL 227 + STOP 193 | R8 同 | PASS |

**结论**：旧基准原生复跑通过；之后才启动 2022 起新账户。新引擎与旧 crossmarket 引擎的 MNQ 路径逐日差也是 0.00 美元（`A_BASELINE` 与旧 BASELINE_MNQ 对照）。
