#!/usr/bin/env python3
"""按标的全量回补 15 分历史（季度窗口分页，遵守频率限制）。用法: fetch_symbol.py US.CLmain"""
import sys
import time
from datetime import datetime

import pandas as pd

sys.path.insert(0, ".")
import futu_app as f


def quarters(y0=2020, y1=2026):
    for y in range(y0, y1 + 1):
        for q in range(1, 5):
            a = datetime(y, 3 * q - 2, 1)
            b = datetime(y + 1, 1, 1) if q == 4 else datetime(y, 3 * q + 1, 1)
            yield a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d")


def main(sym):
    allbars = {}
    for begin, end in quarters():
        if begin > "2026-12-03":
            break
        for _ in range(3):
            r = f.history(sym, "15m", begin=begin, end=end, page=1000, max_pages=12)
            if "1007" in (r.get("error") or ""):
                time.sleep(31); continue
            break
        for b in r.get("bars", []):
            if b.get("is_blank") or "close_price" not in b:
                continue
            allbars[b["time"]] = b
        time.sleep(1.2)
    rows = [dict(dt=b["time"], open=float(b["open_price"]), high=float(b["high_price"]),
                 low=float(b["low_price"]), close=float(b["close_price"]), volume=float(b["volume"]))
            for _, b in sorted(allbars.items())]
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["dt"])
    df = df.drop_duplicates("dt").sort_values("dt")
    df = df[df.high >= df.low]
    out = f"data/{sym.split('.')[1].replace('main','')}_15m.csv"
    df.to_csv(out, index=False)
    print(f"{sym}: {len(df)} 根  {df.dt.min()} → {df.dt.max()}  -> {out}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
