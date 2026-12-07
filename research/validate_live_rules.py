#!/usr/bin/env python3
"""信号频率验证（**非收益结论**）：用真实历史数据喂 live/monitor.py 的 evaluate()。

按项目约定（AGENTS.md）：自写/向量化代码只能用于数据门禁与信号研究，
本脚本只统计「信号出现频率、方向分布、各检查放行率」，不产生任何 R / 收益 / 回撤结论。
任何收益类结论必须由 Backtrader 原生账户复现。

滚动窗口逐根重算，统计信号频率与方向分布，确认实盘规则在历史上"既不哑火也不狂发"。
"""
import sys
from collections import Counter
from datetime import datetime, timedelta

import futu_app
import monitor

DAYS = int(sys.argv[1]) if len(sys.argv) > 1 else 30


def main():
    end = datetime.now()
    begin = (end - timedelta(days=DAYS)).strftime("%Y-%m-%d")
    r = futu_app.history("US.MNQmain", "15m", begin=begin,
                         end=end.strftime("%Y-%m-%d"), page=1000, max_pages=8)
    bars = monitor._parse(r.get("bars", []))
    print(f"拉取 {len(bars)} 根 15 分 bar：{bars[0]['t']} → {bars[-1]['t']}")

    signals, per_day, checks_hit = [], Counter(), Counter()
    WARM = 60
    for i in range(WARM, len(bars)):
        ev = monitor.evaluate(bars[:i + 1])
        if ev.get("verdict") == "ENTRY":
            t = bars[i]["t"]
            signals.append((t, ev["side"], ev["entry"], ev["risk"]))
            per_day[t.strftime("%Y-%m-%d")] += 1
        for k, v in (ev.get("checks") or {}).items():
            if v:
                checks_hit[k] += 1

    n = len(bars) - WARM
    print(f"\n可判定 bar {n} 根，产生 ENTRY {len(signals)} 个"
          f"（{len(signals)/max(n,1)*100:.2f}%），日均 "
          f"{len(signals)/max(len(per_day),1):.1f} 个")
    print("方向分布：", Counter(s[1] for s in signals))
    print("每项检查通过率：", {k: f"{v/max(n,1)*100:.0f}%" for k, v in checks_hit.items()})
    print("\n最近 10 个信号：")
    for t, side, e, risk in signals[-10:]:
        print(f"  {t:%m/%d %H:%M} ET  {side:5s} entry {e:9.2f} risk {risk:5.1f}")
    if per_day:
        print("\n按日分布（最近 7 天）：")
        for d in sorted(per_day)[-7:]:
            print(f"  {d}: {per_day[d]}")


if __name__ == "__main__":
    main()
