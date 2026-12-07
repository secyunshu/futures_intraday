#!/usr/bin/env python3
"""全量回补 MNQ 15 分历史（2020-04 起），按季度窗口分页，遵守 60次/30秒 的频率限制。"""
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
            b = datetime(y + (q == 4), 3 * (q % 4) + 1, 1) if q < 4 else datetime(y + 1, 1, 1)
            yield a.strftime("%Y-%m-%d"), b.strftime("%Y-%m-%d")


def main():
    allbars = {}
    for begin, end in quarters():
        if begin > "2026-12-03":
            break
        for attempt in range(3):
            r = f.history("US.MNQmain", "15m", begin=begin, end=end, page=1000, max_pages=12)
            err = r.get("error") or ""
            if "1007" in err:                 # 频率限制，等 30 秒重试
                time.sleep(31)
                continue
            break
        bars = r.get("bars", [])
        for b in bars:
            if b.get("is_blank") or "close_price" not in b:
                continue
            allbars[b["time"]] = b
        print(f"{begin}~{end}: +{len(bars)}  累计 {len(allbars)}", flush=True)
        time.sleep(1.2)

    rows = []
    for k in sorted(allbars):
        b = allbars[k]
        rows.append(dict(dt=b["time"], open=float(b["open_price"]), high=float(b["high_price"]),
                         low=float(b["low_price"]), close=float(b["close_price"]),
                         volume=float(b["volume"])))
    df = pd.DataFrame(rows)
    df["dt"] = pd.to_datetime(df["dt"])
    df = df.drop_duplicates("dt").sort_values("dt")
    df = df[(df.high >= df.low)]
    df.to_csv("data/mnq_15m_full.csv", index=False)
    print(f"\n写入 data/mnq_15m_full.csv: {len(df)} 根")
    print(f"范围 {df.dt.min()} → {df.dt.max()}")


if __name__ == "__main__":
    main()
