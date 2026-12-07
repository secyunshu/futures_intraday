#!/usr/bin/env python3
"""富途桌面端 OpenAPIHost（futuapp-cli）封装 —— 走 App 自身行情权限。

能力（已实测 2026-12-03）：
  - get-kline            订阅缓存里的实时 K 线（需先 subscribe 对应周期）
  - request-history-kl   历史 K 线，分页（next_req_key），无需订阅
  - get-basic-qot        快照（需订阅 basic）
  - get-ticker           逐笔（需订阅 ticker）
  - get-order-book       盘口（需订阅 order_book）

注意：CLI 的 kl_type 用 futu KLType 编号（1=1分,2=日,6=5分,7=15分,8=30分,9=60分），
而 subscribe 的 --sub-type-list 用 SubType 名字（basic/kl_15min/kl_5min/ticker...）。
"""
import json
import subprocess

CLI = ("/Applications/富途牛牛.app/Contents/Frameworks/"
       "futuapp-cli.app/Contents/MacOS/futuapp-cli")

KL_TYPE = {"1m": 1, "day": 2, "week": 3, "month": 4, "5m": 6, "15m": 7,
           "30m": 8, "60m": 9, "3m": 10}
SUB_FOR_KL = {"1m": "kl_1min", "5m": "kl_5min", "15m": "kl_15min",
              "30m": "kl_30min", "60m": "kl_60min"}


def call(*args, timeout=40):
    r = subprocess.run([CLI, *map(str, args)], capture_output=True, text=True, timeout=timeout)
    out = (r.stdout or "").strip()
    try:
        return json.loads(out.splitlines()[-1])
    except Exception:
        return {"error": (out + (r.stderr or "")).strip()[:400]}


def subscribe(symbols, subs=("basic", "kl_15min")):
    args = ["subscribe", "--sub-type-list", ",".join(subs), "--is-sub-or-un-sub", *symbols]
    return call(*args)


def _kl_list(r):
    """CLI 会把 s2c 拍平到顶层，两种形态都兼容。"""
    if not isinstance(r, dict):
        return []
    return r.get("kl_list") or (r.get("s2c") or {}).get("kl_list") or []


def klines(symbol, period="15m", n=100, rehab=0):
    return call("get-kline", "--rehab-type", rehab, "--kl-type", KL_TYPE[period],
                "--req-num", n, symbol)


def history(symbol, period="15m", begin="2026-11-01", end="2026-12-03",
            page=300, max_pages=50, rehab=0):
    """分页拉取历史 K 线，返回 bar list（按时间升序）。"""
    bars, key, pages = [], None, 0
    while pages < max_pages:
        args = ["request-history-kl", "--symbol", symbol, "--kl-type", KL_TYPE[period],
                "--rehab-type", rehab, "--begin-time", begin, "--end-time", end,
                "--max-ack-kl-num", page]
        if key:
            args += ["--next-req-key", key]
        r = call(*args, timeout=60)
        if r.get("error"):
            return {"error": r["error"], "bars": bars}
        kl = _kl_list(r)
        bars.extend(kl)
        key = r.get("next_req_key") or (r.get("s2c") or {}).get("next_req_key")
        pages += 1
        if not key:
            break
    bars.sort(key=lambda b: b.get("time", ""))
    return {"bars": bars, "pages": pages, "name": (kl[0].get("name") if kl else None)}


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        print(subscribe(["US.MNQmain"]))
        ks = klines("US.MNQmain", "15m", 3)
        for b in (ks.get("s2c") or {}).get("kl_list", []):
            print(b["time"], b["open_price"], b["high_price"], b["low_price"], b["close_price"])
