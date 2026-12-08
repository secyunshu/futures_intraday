#!/bin/bash
# 夜间看护：每 2 分钟检查；状态异常/持仓变化/错误增长时写 [重要]，其余每 10 分钟写一条巡检
cd "$(dirname "$0")"
LOG=runtime/ops.log
last_status=""; last_qty=""; last_err=$(grep -c '"level":"error"' runtime/service.ndjson 2>/dev/null || echo 0)
for i in $(seq 1 240); do
  out=$(python3 - <<'PY'
import json,subprocess,datetime
h=json.load(open('runtime/health.json')); w=h.get('watch') or {}
alive=subprocess.run(['ps','-p',str(h['pid'])],capture_output=True).returncode==0
print(f"{h['status']}|{h['managed_quantity']}|{h['pending_order']}|{h['ticker_feed']}|{w.get('equity_usd')}|{w.get('status')}|{h['last_processed_bar'][11:16]}|{1 if alive else 0}")
PY
)
  status=$(echo "$out" | cut -d'|' -f1); qty=$(echo "$out" | cut -d'|' -f2); alive=$(echo "$out" | cut -d'|' -f8)
  err=$(grep -c '"level":"error"' runtime/service.ndjson 2>/dev/null || echo 0)
  ts=$(date '+%F %T')
  if [ "$alive" != "1" ]; then echo "$ts [重要] 服务进程不存在" >> $LOG
  elif [ "$err" -gt "$last_err" ]; then echo "$ts [重要] 错误日志新增 $((err-last_err)) 条 | $out" >> $LOG; last_err=$err
  elif [ "$qty" != "0" ]; then echo "$ts [重要] 有持仓 qty=$qty | $out" >> $LOG
  elif [ "$status" != "$last_status" ]; then echo "$ts [状态变化] $last_status -> $out" >> $LOG
  elif [ $((i % 5)) -eq 0 ]; then echo "$ts [巡检] $out" >> $LOG
  fi
  last_status=$status; last_qty=$qty
  sleep 120
done
