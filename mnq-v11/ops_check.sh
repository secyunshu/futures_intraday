#!/bin/bash
# 运维巡检：状态、最新信号、订单/错误事件、§9 指标
cd "$(dirname "$0")"
MARK=${1:-/tmp/mnq_ops_mark}
python3 - "$MARK" <<'PY'
import json,sys,os,subprocess,datetime
mark_file=sys.argv[1]
h=json.load(open('runtime/health.json'))
pid=h['pid']
alive=subprocess.run(['ps','-p',str(pid)],capture_output=True).returncode==0
print(f"[状态] {h['status']} | pid {pid} {'alive' if alive else 'DEAD'} | bar {h['last_processed_bar'][11:16]} | tick {h['last_tick']['price']} | qty {h['managed_quantity']} | tape {h['ticker_feed']}")
w=h.get('watch') or {}
print(f"[§9]   status={w.get('status')} slip={w.get('slip_median_points')}({w.get('slip_samples')}) sharpe6m={w.get('rolling_6m_sharpe')}({w.get('sharpe_samples')}) entries1y={w.get('entries_last_year')} maxloss={w.get('max_single_loss_pct_equity')}% equity={w.get('equity_usd')}")
saf=h.get('safety') or {}
gate=h.get('trend_gate') or {}
print(f"[安全] blocked={saf.get('blocked')} gate={gate.get('valid')}/{gate.get('up')}({gate.get('session')}) pending_age={saf.get('pending_age_seconds')} protection={saf.get('protection_qty')}/{saf.get('position_qty')} git={h.get('git_sha')} run={h.get('run_id')}")
if saf.get('blocked') and saf.get('reasons'):
    print("[安全原因] " + "; ".join(saf['reasons']))
if not alive:
    print("[告警] 进程不存活")
if saf.get('pending_age_seconds', 0) > 120:
    print("[告警] 未知挂单超过 120 秒")
last_sig=None
new=[]
for line in open('runtime/service.ndjson'):
    try: d=json.loads(line)
    except: continue
    ev=d['event']
    if ev=='signal_evaluated': last_sig=d
    if ev in ('order_intent','order_terminal','exit_trigger','order_not_sent','cancel_requested','stopped','started'):
        new.append(d)
if last_sig:
    x=last_sig['data']
    print(f"[信号] {last_sig['at'][11:16]} close={x['close']:.2f} ema={x['ema50']:.2f} atr={x['atr14']:.1f} orb={x['orb']} B={x['b']} tests={x['b_tests']} ref={x['b_reference']}")
if new:
    print("[订单事件] 最近 5 条:")
    for d in new[-5:]:
        print("   ", d['at'][11:19], d['event'], str(d.get('data'))[:150])
errs=[l for l in open('runtime/service.stderr') if l.strip()][-3:]
if errs: print("[stderr]", errs)
PY
