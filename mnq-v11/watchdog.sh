#!/bin/bash
# 常驻看护：心跳停滞、进程消失、错误日志增长时写 runtime/ops.log
cd "$(dirname "$0")"
LOG=runtime/ops.log
last_err=$(grep -c '"level":"error"' runtime/service.ndjson 2>/dev/null || echo 0)
last_safety=""
while true; do
  now=$(date +%s)
  if [ ! -f runtime/health.json ]; then echo "$(date '+%F %T') [看护] health.json 缺失" >> $LOG; sleep 60; continue; fi
  read -r ts pid <<< $(python3 -c "
import json,datetime
d=json.load(open('runtime/health.json'))
t=datetime.datetime.fromisoformat(d['at'])
print(int(t.timestamp()), d['pid'])")
  age=$(( now - ts ))
  if [ "$age" -gt 120 ]; then echo "$(date '+%F %T') [看护] 心跳停滞 ${age}s（pid $pid）" >> $LOG; fi
  if ! ps -p "$pid" > /dev/null 2>&1; then echo "$(date '+%F %T') [看护] 进程 $pid 不存在" >> $LOG; fi
  safety=$(python3 -c "
import json
d=json.load(open('runtime/health.json'))
s=d.get('safety') or {}
g=d.get('trend_gate') or {}
print('blocked' if s.get('blocked') else 'ok', 'gate', g.get('valid'), g.get('up'), g.get('session'))
" 2>/dev/null)
  if [ -n "$safety" ] && [ "$safety" != "$last_safety" ]; then
    echo "$(date '+%F %T') [看护] 安全状态变化: $safety" >> $LOG
    last_safety=$safety
  fi
  err=$(grep -c '"level":"error"' runtime/service.ndjson 2>/dev/null || echo 0)
  if [ "$err" -gt "$last_err" ]; then echo "$(date '+%F %T') [看护] 错误日志新增 $((err-last_err)) 条" >> $LOG; last_err=$err; fi
  sleep 60
done
