#!/bin/bash
# 长时看护：每 5 分钟把状态追加到 runtime/ops.log
cd "$(dirname "$0")"
for i in $(seq 1 24); do
  python3 - <<'PY' >> runtime/ops.log 2>&1
import json,datetime,subprocess
try:
    h=json.load(open('runtime/health.json'))
    w=h.get('watch') or {}
    alive=subprocess.run(['ps','-p',str(h['pid'])],capture_output=True).returncode==0
    print(f"{datetime.datetime.now():%F %T} [巡检] {h['status']} pid={h['pid']}{'' if alive else '(DEAD)'} bar={h['last_processed_bar'][11:16]} qty={h['managed_quantity']} tape={h['ticker_feed']} equity={w.get('equity_usd')} watch={w.get('status')}")
except Exception as e:
    print(f"{datetime.datetime.now():%F %T} [巡检] 读取 health 失败: {e}")
PY
  sleep 300
done
