# 验证日志（2026-12-12T10:32:04Z）

## 仓库状态
```
HEAD: 5bbc93c32eda6e8048311e4a0753df2c2f92d8c7
branch: fix/mnq-v12-prelive-readiness
main: ecf6689f166cd9745801185b6e70a3df62fdd42e
origin branch: 5bbc93c32eda6e8048311e4a0753df2c2f92d8c7
?? MNQ_v1.2_PreLive_Improvement_Plan.md
?? docs/live_readiness/VERIFICATION_LOG.md
```

## 分支差异（vs main）
```
 docs/live_readiness/WP2_PARITY.md                  |   43 +
 docs/trend_lab/RULES_TREND_GATE.md                 |   20 +-
 mnq-v11/FORWARD_PROTOCOL.md                        |    5 +-
 mnq-v11/engine_test.go                             |   13 +-
 mnq-v11/execution_regression_test.go               |   43 +
 mnq-v11/gate.go                                    |  555 ++++-
 mnq-v11/gate_fixture_test.go                       |   98 +
 mnq-v11/gate_test.go                               |  361 ++-
 mnq-v11/main.go                                    |   80 +-
 mnq-v11/ops_check.sh                               |    9 +
 mnq-v11/quote.go                                   |    4 +-
 mnq-v11/roll_gaps.csv                              |   34 +-
 mnq-v11/safety.go                                  |  106 +
 mnq-v11/safety_test.go                             |   63 +
 mnq-v11/sessions_full.csv                          | 2478 ++++++++++++++++++++
 mnq-v11/testdata/gate_daily_fixture.csv            |  335 +++
 mnq-v11/testdata/gate_expected.csv                 |  135 ++
 mnq-v11/watchdog.sh                                |   12 +
 research/live_readiness_20261212/RESULTS.md        |   55 +
 .../live_readiness_20261212/baseline_daily.csv     | 1668 +++++++++++++
 .../live_readiness_20261212/baseline_trades.csv    |  601 +++++
 .../live_readiness_20261212/build_gate_fixture.py  |   92 +
 .../live_readiness_20261212/diff_vs_original.csv   |    6 +
 .../live_readiness_20261212/gate_diff_dates.json   |   11 +
 research/live_readiness_20261212/manifest.json     |   23 +
 .../live_readiness_20261212/run_v12_unified.py     |  154 ++
 research/live_readiness_20261212/summary.csv       |   14 +
 .../trend_direction_20261211/FORWARD_PROTOCOL.md   |    5 +-
 .../trend_direction_20261211/prepare_trend_data.py |   27 +-
 38 files changed, 7161 insertions(+), 216 deletions(-)
```

## Go 依赖与测试
```
go: go version go1.26.1 darwin/arm64
vet: exit 0
ok  	mnqv11	2.374s
tests_run: 96
binary_sha256_16: be925e26ad82f5a2
```

## Shell 语法
```
ops_check.sh, watchdog.sh: syntax ok
```

## 敏感/体积检查（分支新增数据文件）
```
mnq-v11/roll_gaps.csv
mnq-v11/sessions_full.csv
mnq-v11/testdata/gate_daily_fixture.csv
mnq-v11/testdata/gate_expected.csv
research/live_readiness_20261212/baseline_daily.csv
research/live_readiness_20261212/baseline_trades.csv
research/live_readiness_20261212/diff_vs_original.csv
research/live_readiness_20261212/gate_diff_dates.json
research/live_readiness_20261212/manifest.json
research/live_readiness_20261212/summary.csv
--- 新增文件大小前 8:
88 KB	research/live_readiness_20261212/baseline_trades.csv
48 KB	research/live_readiness_20261212/baseline_daily.csv
44 KB	mnq-v11/sessions_full.csv
20 KB	mnq-v11/testdata/gate_expected.csv
16 KB	mnq-v11/testdata/gate_daily_fixture.csv
16 KB	docs/live_readiness/PRELIVE_REMEDIATION_REPORT.md
12 KB	research/live_readiness_20261212/run_v12_unified.py
4 KB	research/live_readiness_20261212/summary.csv
```

## 冻结代码校验

- `git diff --name-only main...HEAD` 中无 `engine.go`、`strategy.go`、`research/v11_replay/`、`RULES_COMBO.md`：
  **冻结规则/信号/回放实现未改动**。
- `docs/live_readiness/GO_TEST_LIST.txt`：96 个通过的 Go 测试清单。

## 未跟踪文件说明

- `MNQ_v1.2_PreLive_Improvement_Plan.md`（仓库根）：owner 提供的计划原件，未提交（不属于代码交付物）。
