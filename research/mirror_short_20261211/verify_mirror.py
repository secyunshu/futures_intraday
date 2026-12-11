#!/usr/bin/env python3
"""Independent verification of the vertical-mirror short study.

1. Rule-form audit: a hand-written SHORT rule set (breakdown ORB + support
   breakdown with >=2 independent tests) must produce exactly the same signal
   bars and mirrored stop prices as running the frozen LONG rules on the
   vertically mirrored bars.
2. Invariance audit: EMA50' = K - EMA50 and ATR14' = ATR14 on the RTH series.
3. Trade audit (window short leg): short stops must sit above entry, STOP exits
   must be crossed, NEXT_0930 exits must be the next session's first bar, and
   trade P&L must reconcile with (entry-exit)*2*qty - fees.

Writes a PASS/FAIL report next to the study results.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CACHE = REPO.parent / ".research_cache/mnq_mirror_short_20261211"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "research/v11_replay"))

from engine import AUD, COMMISSION, MULT, X  # noqa: E402
from study import K, load_bars, mirror, roll_adjust, signals_ext  # noqa: E402

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + (f" :: {detail}" if detail else ""))


def short_rules(d: pd.DataFrame, extra_days: tuple[str, ...]) -> pd.DataFrame:
    """Hand-written short mirror of the frozen rules, computed on ORIGINAL prices."""
    r = d.between_time("09:45", "16:00").copy()
    day = pd.DatetimeIndex(r.index).normalize()
    g = r.groupby(day)
    flags = pd.read_csv(AUD / "trading_day_flags.csv")
    rolls = pd.read_csv(AUD / "roll_dates.csv")
    elig = set(pd.to_datetime(flags.loc[flags.is_nyse_session & flags.full_26_bars, "day"]))
    elig -= set(pd.to_datetime(rolls.roll_session))
    elig.update(pd.to_datetime(["2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09"]))
    elig.update(pd.to_datetime(list(extra_days)))
    hh, ll, cc = (r[c].to_numpy(float) for c in ("high", "low", "close"))
    bn = g.cumcount().to_numpy()
    prev = np.r_[cc[0], cc[:-1]]
    tr = np.maximum(hh, prev) - np.minimum(ll, prev)
    atr = np.full(len(r), np.nan)
    atr[14] = tr[1:15].mean()
    for j in range(15, len(r)):
        atr[j] = (atr[j - 1] * 13 + tr[j]) / 14
    ema = pd.Series(cc).ewm(span=50, adjust=False).mean().to_numpy()
    seen = False
    top, bottom = hh[0], ll[0]
    sig = np.zeros(len(r), int)
    stop = np.zeros(len(r))
    for i in range(len(r)):
        if bn[i] == 0:
            seen = False
            top, bottom = hh[i], ll[i]
        if bn[i] < 4:
            top = max(top, hh[i])
            bottom = min(bottom, ll[i])
            orb = False
        else:
            orb = not seen and cc[i] < bottom and cc[i] < ema[i]
            seen |= bool(cc[i] > top or cc[i] < bottom)
        if day[i] not in elig or not np.isfinite(atr[i]):
            continue
        bstop = None
        if i >= 79 and cc[i] < min(ll[i - 78 : i]):
            highs = hh[i - 78 : i]
            lows = ll[i - 78 : i]
            level = lows.min()
            troughs = [
                k
                for k in range(78)
                if (
                    k == lows.argmin()
                    or (0 < k < 77 and lows[k] <= min(lows[k - 1], lows[k + 1]))
                )
                and lows[k] <= level + 0.4 * atr[i]
            ]
            kept: list[int] = []
            for k in troughs:
                if not kept:
                    kept.append(k)
                    continue
                last = kept[-1]
                if (
                    k - last >= 3
                    and highs[last + 1 : k].max()
                    >= max(lows[last], lows[k]) + 0.3 * atr[i]
                ):
                    kept.append(k)
                elif lows[k] < lows[last]:
                    kept[-1] = k
            if len(kept) >= 2:
                bstop = highs[kept[-2] + 1 : kept[-1]].max()
        if orb or bstop is not None:
            sig[i] = 1 if orb else 2
            stop[i] = top if orb else bstop
    out = r[["open", "high", "low", "close", "volume"]].copy()
    out["sleeve"] = sig
    out["stop"] = stop
    out["bn"] = bn
    return out


def main() -> None:
    raw = load_bars(CACHE / "inputs/mnq_ext.csv")
    adj = roll_adjust(raw)
    extra = ("2026-12-10",)

    # 1. rule-form audit on every RTH bar of the whole dataset
    hand = short_rules(adj, extra)
    m = signals_ext(mirror(adj), extra)
    mr = m.between_time("09:45", "16:00")
    check("row alignment", len(hand) == len(mr) and hand.index.equals(mr.index))
    sleeve_ok = np.array_equal(hand.sleeve.to_numpy(), mr.sleeve.to_numpy())
    check(
        "short hand-rules == frozen long rules on mirrored bars (sleeve)",
        sleeve_ok,
        f"signal bars {int((hand.sleeve != 0).sum())}",
    )
    nz = hand.sleeve.to_numpy() != 0
    stop_ok = np.allclose(
        hand.stop.to_numpy()[nz], K - mr.stop.to_numpy()[nz], atol=1e-9, rtol=0
    )
    check("mirrored stop price == hand-written short stop", stop_ok,
          f"max diff {np.abs(hand.stop.to_numpy()[nz] - (K - mr.stop.to_numpy()[nz])).max():.3e}")

    # 2. EMA / ATR invariance
    def rth_series(bars: pd.DataFrame):
        r = bars.between_time("09:45", "16:00")
        cc = r.close.to_numpy(float)
        hh = r.high.to_numpy(float)
        ll = r.low.to_numpy(float)
        prev = np.r_[cc[0], cc[:-1]]
        tr = np.maximum(hh, prev) - np.minimum(ll, prev)
        atr = np.full(len(r), np.nan)
        atr[14] = tr[1:15].mean()
        for j in range(15, len(r)):
            atr[j] = (atr[j - 1] * 13 + tr[j]) / 14
        ema = pd.Series(cc).ewm(span=50, adjust=False).mean().to_numpy()
        return ema, atr

    ema_o, atr_o = rth_series(adj)
    ema_m, atr_m = rth_series(mirror(adj))
    check("EMA50(mirror) == K - EMA50(orig)", np.allclose(ema_m, K - ema_o, atol=1e-9, rtol=0))
    finite = np.isfinite(atr_o) & np.isfinite(atr_m)
    check(
        "ATR14 invariant under mirror",
        np.allclose(atr_m[finite], atr_o[finite], atol=1e-9, rtol=0),
        f"max diff {np.abs(atr_m[finite] - atr_o[finite]).max():.3e}",
    )

    # 3. window short trade audit
    trades = pd.read_csv(CACHE / "results/window_short_trades.csv", parse_dates=["signal_dt", "entry_dt", "exit_dt"])
    trades["entry_orig"] = K - trades.entry
    trades["exit_orig"] = K - trades["exit"]
    closed = trades[trades.exit_dt.notna()]
    check("all short stops above entry", bool((K - trades.stop > trades.entry_orig).all()),
          f"min buffer {float((K - trades.stop - trades.entry_orig).min()):.2f} pts")
    bad = []
    for _, t in closed.iterrows():
        qty = int(t["size"])
        net_calc = (t.entry_orig - t.exit_orig) * MULT * qty - 2 * COMMISSION * qty
        if abs(net_calc - t.net) > 1e-6:
            bad.append((str(t.entry_dt), net_calc, t.net))
    check("trade P&L reconciles with (entry-exit)*2*qty - fees", not bad, f"{len(bad)} mismatches")
    next_ok, stop_ok2 = True, True
    for _, t in closed.iterrows():
        t0 = pd.Timestamp(t.entry_dt)
        t1 = pd.Timestamp(t.exit_dt)
        if t.reason == "NEXT_0930":
            same = (t1.normalize() > t0.normalize()) and (t1.strftime("%H:%M") == "09:45")
            next_ok &= bool(same)
        elif t.reason == "STOP":
            window = adj.loc[t0:t1]
            stop_orig = float(K - t.stop)
            # a short stop fills when the high reaches the stop level
            stop_ok2 &= bool(window.high.max() >= stop_orig - 1e-9)
    check("NEXT_0930 exits are the next session's first bar", next_ok)
    check("STOP exits have price crossed (high >= short stop)", stop_ok2)

    report = CACHE / "results" / "verification.txt"
    lines = ["MNQ v1.1 short-mirror verification", ""]
    lines += [f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  :: {detail}" if detail else "") for name, ok, detail in CHECKS]
    lines += ["", "ALL PASS" if all(ok for _, ok, _ in CHECKS) else "FAILURES PRESENT"]
    report.write_text("\n".join(lines) + "\n")
    print(f"\nreport -> {report}")
    if not all(ok for _, ok, _ in CHECKS):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
