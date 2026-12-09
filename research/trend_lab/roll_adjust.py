"""主连换月复权（RTH 口径，实证检测）。

为什么不用 roll_dates.csv 的 roll_session：那份审计表按「17:00 收盘 → 18:15 开盘」
的维护边界跳变定位换月，定位出的 session 有时是周五、有时是周一，与回测真正吃到的
「前一日 16:00 收盘 → 次日 09:30 开盘」缺口不对齐。

本脚本直接检测回测实际吃到的那个缺口：

  1. 以季度到期日（第三个周五）为锚，取到期前 2–6 个交易日为候选；
  2. 对候选日 d：实际缺口 = RTH 开盘(d) − RTH 收盘(前一交易日)；
  3. 基准缺口 = RTH 收盘(前一交易日) × QQQ 同日缺口；
  4. 超额 = 实际 − 基准，取候选里超额最大的一天作为该季度换月日；
  5. 对换月日之前的所有 bar 加回随后各次换月的累计超额，使跨换月缺口等于基准缺口。

同时输出 results/audit/out/roll_dates_rth.csv 作为完整换月名单。
"""
from __future__ import annotations
import os
import pandas as pd
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "..", "data")
AUDIT = os.path.join(HERE, "results", "audit", "out")


def load():
    d = pd.read_csv(os.path.join(DATA, "mnq_15m_full.csv"), parse_dates=["dt"])
    d = d[d.volume > 0].sort_values("dt").reset_index(drop=True)
    q = pd.read_csv(os.path.join(DATA, "qqq_daily_ohlc.csv"), parse_dates=["dt"])
    q["day"] = q.dt.dt.date
    return d, q.set_index("day")


def rth(d):
    x = d.copy()
    x["day"] = x.dt.dt.date
    x["hm"] = x.dt.dt.strftime("%H:%M")
    return x[x.hm == "09:45"].groupby("day").first(), x[x.hm == "16:00"].groupby("day").last()


def third_friday(y, m):
    t = pd.Timestamp(year=y, month=m, day=1)
    return t + pd.Timedelta(days=(4 - t.day_of_week) % 7) + pd.Timedelta(days=14)


def detect(first, last, q):
    days = sorted(set(first.index) & set(last.index))
    pos = {d: i for i, d in enumerate(days)}
    rows = []
    for y in range(2020, 2027):
        for m in (3, 6, 9, 12):
            exp = third_friday(y, m).date()
            # 到期日可能是休市（如 2026-06-19 Juneteenth），取 <= 到期日的最后交易日
            prior = [d for d in days if d <= exp]
            if not prior:
                continue
            exp = prior[-1]
            i = pos[exp]
            best = None
            for j in range(max(1, i - 6), i):          # 到期前 2–6 个交易日
                d, p = days[j], days[j - 1]
                if d not in q.index or p not in q.index:
                    continue
                base = float(last.loc[p, "close"])
                actual = float(first.loc[d, "open"]) - base
                expected = base * float(q.loc[d, "open"] / q.loc[p, "close"] - 1)
                excess = actual - expected
                if best is None or excess > best["excess_gap"]:
                    best = {"expiry": exp, "roll_day": d, "prev_day": p, "base_close": base,
                            "actual_gap": actual, "expected_gap": expected,
                            "excess_gap": excess, "excess_pct": excess / base * 100}
            if best and best["excess_pct"] >= 0.3:      # 低于 0.3% 视为没有明显拼接跳变
                rows.append(best)
    return pd.DataFrame(rows)


def adjust(d, rolls):
    out = d.copy()
    first, _ = rth(d)
    bounds = [(pd.Timestamp(first.loc[r.roll_day, "dt"]), r.excess_gap) for r in rolls.itertuples()]
    cum = np.zeros(len(out))
    for bdt, gap in bounds:
        cum += np.where(out.dt.values < np.datetime64(bdt), gap, 0.0)
    for c in ("open", "high", "low", "close"):
        out[c] = out[c].astype(float) + cum
    return out


def main():
    d, q = load()
    first, last = rth(d)
    rolls = detect(first, last, q)
    if rolls.empty:
        raise SystemExit("未检测到换月")
    print(rolls[["expiry", "roll_day", "prev_day", "actual_gap", "expected_gap", "excess_gap", "excess_pct"]]
          .round(2).to_string(index=False))
    print(f"\n检测到 {len(rolls)} 次换月，超额缺口均值 {rolls.excess_gap.mean():+.1f} 点 "
          f"({rolls.excess_pct.mean():+.2f}%)，为正 {int((rolls.excess_gap > 0).sum())}/{len(rolls)}")
    adj = adjust(d, rolls)
    adj[["dt", "open", "high", "low", "close", "volume"]].to_csv(
        os.path.join(DATA, "mnq_15m_rolladj.csv"), index=False)

    # 复核：复权后换月缺口应等于 QQQ 基准缺口
    f1, l1 = rth(adj)
    res = []
    for r in rolls.itertuples():
        if r.roll_day in f1.index and r.prev_day in l1.index:
            got = f1.loc[r.roll_day, "open"] / l1.loc[r.prev_day, "close"] - 1
            want = float(q.loc[r.roll_day, "open"] / q.loc[r.prev_day, "close"] - 1)
            res.append((got - want) * 100)
    print(f"复权后 换月缺口 − QQQ 基准: 均值 {np.mean(res):+.3f}% (应接近 0)")
    rolls.to_csv(os.path.join(AUDIT, "roll_dates_rth.csv"), index=False)
    print(f"已写出 data/mnq_15m_rolladj.csv 与 results/audit/out/roll_dates_rth.csv")


if __name__ == "__main__":
    main()
