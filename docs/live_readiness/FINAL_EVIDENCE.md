# 最终测试结果（2026-12-12T11:18:06Z）

- 分支: fix/mnq-v12-prelive-readiness
- HEAD: ��本文件提交前）
- main 基线: ecf6689f
- 提交数: ��差异:  64 files changed, 9527 insertions(+), 219 deletions(-)
- 运行模式: PAPER_ONLY

## 测试
```
cd mnq-v11 && go vet ./...                          # exit 0
cd mnq-v11 && go test -race -count=1 ./...          # PASS（92 个测试函数）
python research/live_readiness_20261212/f01_parity.py    # 1653/1653 state，close/SMA equal
python research/live_readiness_20261212/f01_cases.py     # abnormal cases PASS
python research/live_readiness_20261212/f02_trade_reconcile.py # added 3/removed 1/matched 597, bridges OK
```

## 复审后新增（A/B/F03）
- A：季度应有记录（含 2027Q1 未登记）、历史记录删除、孤立 gap → UNKNOWN（Python/Go 同步，测试 PASS）
- B：状态/close/SMA 任一不一致即失败；评价日完整性；全精度输入；评价日 bar 存在/缺失 PIT；重复输入幂等/冲突失败
- F03：退出侧 4 + 入场侧 4 全链场景 PASS

## 复算（PROVISIONAL）
```
case,entries,ret_pct,cagr,max_dd,sharpe,net_sum,fees,gross
baseline,600,842.1988414883843,40.27050678012194,-22.09381413597792,1.767898771889785,421099.420744192,25837.5,446936.920744192
```

## 启动检查
见 [START_CHECKLIST.md](START_CHECKLIST.md)；12-14 后按 ROLL_GAP_REVIEW_TEMPLATE 复核 gap 并取得授权。

## 风险/未运行
- 延迟/tick 级压力、券商真实费用/保证金、G07 拼接锚点独立验证 → NOT_RUN/PARTIAL
- 券商原生保护/外部告警 → BLOCKED_EXTERNAL/NOT_RUN
- 策略仍为 WEAK_EVIDENCE；回测为样本内历史，不构成未来承诺
