"""R2 scenario strategies with bar-END label semantics (rework).

Bars are labelled by their END (all source/L feeds are end-labelled):
  label 15:45 = bar 15:30-15:45; label 16:00 = bar 15:45-16:00.
Therefore:
  * decision at physical 15:45 = the 15:45 label close; entry = 16:00 label OPEN = 15:45 physical
  * next NYSE open physical 09:30 = the next session's 09:45 label OPEN
  * intraday exit at physical 15:45 = the 16:00 label OPEN (not 15:45 label)
Physical timestamps are stored explicitly next to the label timestamps.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import backtrader as bt

import common
import lab_engine
from common import spec

FIRST_HOUR = ["09:45", "10:00", "10:15", "10:30"]
_SESSIONS = set(pd.DatetimeIndex(common.xnys().sessions_in_range("2020-01-01", "2026-12-15")).normalize())
ENTRY_LABEL = "16:00"
SIGNAL_LABEL = "15:45"
EXIT_LABEL = "09:45"


def physical(dt) -> pd.Timestamp:
    """Physical timestamp of a bar-END label (open time)."""
    return pd.Timestamp(dt) - pd.Timedelta(minutes=15)


ANCHOR = "2020-04-24"
B0_START = "2020-04-27"
B0_END = "2026-12-10"


def _nyse_sessions(start=B0_START, end=B0_END) -> pd.DatetimeIndex:
    cal = common.xnys()
    return pd.DatetimeIndex(cal.sessions_in_range(pd.Timestamp(start), pd.Timestamp(end))).normalize()


def build_daily_marks(values: list[tuple], cash: float = common.CASH) -> pd.Series:
    """Unified B0 daily equity: anchor 2020-04-24 cash + every XNYS session
    (including half days) with the EXACT session-close mark; no forward fill."""
    s = pd.Series({pd.Timestamp(dt): float(v) for dt, v in values}, dtype=float).sort_index()
    sessions = _nyse_sessions(ANCHOR, B0_END)
    closes = common.session_close_naive()
    out = {}
    for sess in sessions:
        sess = pd.Timestamp(sess).normalize()
        if sess == pd.Timestamp(ANCHOR):
            out[sess] = float(cash); continue
        close_lab = pd.Timestamp(closes.get(sess, sess + pd.Timedelta(hours=16))).strftime("%H:%M")
        ts = sess + pd.Timedelta(hours=int(close_lab[:2]), minutes=int(close_lab[3:]))
        if ts not in s.index:
            # no silent forward fill: keep an explicit NaN so verification fails loudly
            out[sess] = float("nan")
            continue
        out[sess] = float(s.loc[ts])
    return pd.Series(out, name="equity").sort_index()


def run_scenario(df: pd.DataFrame, strategy, params: dict, *, commission_mult: float = 1.0,
                 slip_mult: float = 1.0, name: str = "") -> dict:
    core = lab_engine.new_cerebro(slip_ticks=slip_mult)
    lab_engine.add_data(core, df, "MNQ", commission_mult=commission_mult, margin_mult=1.0)
    core.addstrategy(strategy, **params)
    strat = core.run()[0]
    trades = pd.DataFrame(getattr(strat, "trade_rows", []))
    orders = pd.DataFrame(getattr(strat, "order_rows", []))
    daily = build_daily_marks(getattr(strat, "bar_values", []))
    return {"name": name, "trades": trades, "orders": orders, "daily": daily,
            "ending_equity": float(daily.iloc[-1]) if len(daily) else np.nan,
            "rejections": list(getattr(strat, "rejections", [])),
            "blocks": list(getattr(strat, "blocks", []))}


class _Recorder(bt.Strategy):  # type: ignore[misc]
    def __init__(self) -> None:
        self.trade_rows: list[dict] = []
        self.order_rows: list[dict] = []
        self.bar_values: list[tuple[pd.Timestamp, float]] = []
        self.rejections: list[dict] = []
        self.blocks: list[dict] = []
        self._entry = None

    def _dt(self) -> pd.Timestamp:
        return pd.Timestamp(bt.num2date(self.data.datetime[0]))

    def _lab(self) -> str:
        return self._dt().strftime("%H:%M")

    def _value(self) -> None:
        self.bar_values.append((self._dt(), float(self.broker.getvalue())))

    def _order(self, order, purpose: str) -> None:
        if order is None:
            return
        self.order_rows.append(dict(
            event_id=len(self.order_rows) + 1, ref=int(order.ref), purpose=purpose,
            status=order.getstatusname(), dt=self._dt(), label=self._lab(),
            side="BUY" if order.isbuy() else "SELL",
            fill_price=float(order.executed.price) if order.executed.price else np.nan,
            qty=abs(int(order.executed.size)), commission=float(order.executed.comm)))

    def _trade(self, entry: tuple, exit_tick: float, exit_comm: float, reason: str,
               entry_ref: int, exit_ref: int, *, short: bool, signal_dt, entry_label,
               exit_label: str, blocked: bool = False, exit_dt=None) -> None:
        entry_dt, entry_tick, qty, entry_fee = entry
        exit_dt = self._dt() if exit_dt is None else pd.Timestamp(exit_dt)
        tick = spec("MNQ")["tick"]
        mult = spec("MNQ")["mult_tick"]
        gross = ((entry_tick - exit_tick) if short else (exit_tick - entry_tick)) * mult * qty
        net = gross - entry_fee - exit_comm
        self.trade_rows.append(dict(
            kind="SCEN", instrument="MNQ", arm="SCEN", signal_dt=signal_dt,
            signal_physical_dt=pd.Timestamp(signal_dt),
            entry_dt=entry_dt, entry_physical_dt=physical(entry_dt),
            exit_dt=exit_dt, exit_physical_dt=physical(exit_dt),
            side="SHORT" if short else "LONG", direction="SELL" if short else "BUY",
            sleeve="SCEN", size=qty, entry_qty=qty, exit_qty=qty,
            entry=entry_tick * tick, exit=exit_tick * tick, stop=np.nan, reason=reason,
            net=float(net), entry_fee=entry_fee, exit_fee=float(exit_comm),
            entry_ref=entry_ref, exit_ref=exit_ref, protect_ref=None,
            entry_label=entry_label, exit_label=exit_label,
            data_incomplete=blocked, blocked=blocked))


class LateOvernight(_Recorder):
    params = (("entry_days", frozenset()), ("qty", 1), ("exit_label", EXIT_LABEL),
              ("entry_label", ENTRY_LABEL), ("signal_label", SIGNAL_LABEL))

    def __init__(self) -> None:
        super().__init__()
        self._armed = False
        self._signal_dt = None
        self._signal_day = None
        self._target_day = None
        self._entry_day = None
        self._entry_ref = None
        self._blocked_pending = False

    def next(self) -> None:
        self._value()
        day = self.data.datetime.date(0)
        if (day in self.p.entry_days and self._lab() == self.p.signal_label
                and self._entry is None and not self._armed and self._entry_day is None):
            self._armed = True
            self._signal_dt = self._dt()
            self._signal_day = day
            later = _nyse_sessions(str(pd.Timestamp(day).date()), B0_END)
            later = later[later > pd.Timestamp(day).normalize()]
            self._target_day = pd.Timestamp(later[0]) if len(later) else None

    def next_open(self) -> None:
        lab = self._lab()
        day = self.data.datetime.date(0)
        # ignore weekend/holiday sessions entirely (futures Sunday-evening bars)
        if pd.Timestamp(day).normalize() not in _SESSIONS:
            return
        if self._armed:
            if day == self._signal_day and lab == self.p.entry_label:
                self._armed = False
                o = self.buy(data=self.data, size=self.p.qty)
                self._entry_ref = int(o.ref) if o is not None else None
                self._entry_day = day
                self._order(o, "ENTRY")
            elif day > self._signal_day or (day == self._signal_day and lab > self.p.entry_label):
                self._armed = False
                self.blocks.append({"reason": "ENTRY_BAR_MISSING", "day": str(day),
                                    "label": lab, "signal_dt": str(self._signal_dt)})
                return
        if self._entry is not None:
            target = self._target_day
            if target is None or pd.Timestamp(day).normalize() < target:
                return
            if pd.Timestamp(day).normalize() == target and lab == self.p.exit_label:
                self._order(self.close(data=self.data), "EXIT")
            elif (pd.Timestamp(day).normalize() == target and lab > self.p.exit_label) or \
                    pd.Timestamp(day).normalize() > target:
                self.blocks.append({"reason": "EXIT_BAR_MISSING", "day": str(day),
                                    "label": lab, "entry_dt": str(self._entry[0]),
                                    "target": str(target)})
                self._blocked_pending = True
                self._order(self.close(data=self.data), "EXIT")

    def notify_order(self, order: bt.Order) -> None:
        if order.status == order.Completed:
            exec_dt = pd.Timestamp(bt.num2date(order.executed.dt))
            if order.isbuy() and self._entry is None:
                self._entry = (exec_dt, float(order.executed.price),
                               abs(int(order.executed.size)), float(order.executed.comm))
            elif order.issell() and self._entry is not None:
                entry = self._entry
                self._entry = None
                self._trade(entry, float(order.executed.price), float(order.executed.comm),
                            "LATE_NEXT_OPEN", self._entry_ref, int(order.ref), short=False,
                            signal_dt=self._signal_dt, entry_label=self.p.entry_label,
                            exit_label=self.p.exit_label, blocked=self._blocked_pending,
                            exit_dt=exec_dt)
                self._blocked_pending = False
                self._entry_day = None
                self._entry_ref = None
        elif order.status in (order.Canceled, order.Margin, order.Rejected):
            self._order(order, "FAILED")


def short_first_hour(df: pd.DataFrame, day: pd.Timestamp) -> tuple[float, float] | None:
    """High/low of exactly the four first-hour bars (labels 09:45..10:30)."""
    sub = df[(df.index.normalize() == pd.Timestamp(day).normalize())]
    have = set(sub.index.strftime("%H:%M"))
    if not set(FIRST_HOUR).issubset(have):
        return None
    rows = sub[sub.index.strftime("%H:%M").isin(FIRST_HOUR)]
    return float(rows["high"].max()), float(rows["low"].min())


def build_short_setup(df: pd.DataFrame, day: pd.Timestamp, orb_high: float, orb_low: float,
                      obs_start: str = "10:45", obs_end: str = "15:15"):
    """Down-break setup; an earlier up-break abandons the day."""
    sub = df[(df.index.normalize() == pd.Timestamp(day).normalize())
             & (df.index.strftime("%H:%M") >= obs_start)
             & (df.index.strftime("%H:%M") <= obs_end)]
    for ts, row in sub.iterrows():
        lab = ts.strftime("%H:%M")
        if float(row["close"]) > orb_high:
            return None
        if float(row["close"]) < orb_low:
            nxt = ts + pd.Timedelta(minutes=15)
            if nxt.strftime("%H:%M") > "15:30":
                return None
            return (orb_high, orb_low, lab, nxt.strftime("%H:%M"), ENTRY_LABEL)
    return None


class ShortOrb60(_Recorder):
    params = (("setup", None), ("qty", 1))

    def __init__(self) -> None:
        super().__init__()
        self._setup = self.p.setup or {}
        self._pending = False
        self._entry_day = None
        self._entry_ref = None
        self._stop_order = None

    def _precheck(self) -> tuple[bool, str]:
        tick = spec("MNQ")["tick"]
        price = float(self.data.open[0]) * tick
        value = float(self.broker.getvalue())
        cash = float(self.broker.getcash())
        notional = price * spec("MNQ")["point_value"] * self.p.qty
        margin = spec("MNQ")["margin"] * self.p.qty
        if notional > 3.5 * value:
            return False, f"notional {notional:.2f} > 3.5x {3.5 * value:.2f}"
        if margin > 0.5 * value or margin > cash:
            return False, f"margin {margin:.2f} > budget/cash"
        return True, ""

    def next(self) -> None:
        self._value()
        day = self.data.datetime.date(0)
        s = self._setup.get(day)
        if s is None or self._entry is not None or self._pending:
            return
        if self._lab() == s[2]:
            self._pending = True

    def next_open(self) -> None:
        day = self.data.datetime.date(0)
        lab = self._lab()
        s = self._setup.get(day)
        if self._pending and s is not None:
            if lab == s[3]:
                self._pending = False
                ok, why = self._precheck()
                if not ok:
                    self.rejections.append({"day": str(day), "label": lab, "reason": why})
                    return
                o = self.sell(data=self.data, size=self.p.qty)
                self._entry_ref = int(o.ref) if o is not None else None
                self._entry_day = day
                self._order(o, "ENTRY")
                # protection is submitted in the SAME batch, covering the entry bar
                self._stop_order = self.buy(data=self.data, size=self.p.qty,
                                            exectype=bt.Order.Stop, price=s[0])
                self._order(self._stop_order, "STOP")
            elif lab > s[3]:
                self._pending = False
                self.blocks.append({"reason": "SHORT_ENTRY_BAR_MISSING", "day": str(day),
                                    "label": lab})
        if self._entry is not None and day == self._entry_day:
            if lab == s[4]:
                if self._stop_order is not None:
                    self.cancel(self._stop_order); self._stop_order = None
                self._order(self.close(data=self.data), "EXIT")
            elif lab > s[4]:
                self.blocks.append({"reason": "SHORT_EXIT_BAR_MISSING", "day": str(day),
                                    "label": lab})
                if self._stop_order is not None:
                    self.cancel(self._stop_order); self._stop_order = None
                self._order(self.close(data=self.data), "EXIT")

    def notify_order(self, order: bt.Order) -> None:
        if order.status == order.Completed:
            if order.issell() and self._entry is None:
                self._entry = (self._dt(), float(order.executed.price),
                               abs(int(order.executed.size)), float(order.executed.comm))
            elif order.isbuy() and self._entry is not None:
                entry = self._entry
                self._entry = None
                self._stop_order = None
                reason = "STOP" if order.exectype == bt.Order.Stop else "SHORT_1600"
                self._trade(entry, float(order.executed.price), float(order.executed.comm),
                            reason, self._entry_ref, int(order.ref), short=True,
                            signal_dt=entry[0], entry_label="", exit_label=ENTRY_LABEL)
                self._entry_day = None
                self._entry_ref = None
        elif order.status in (order.Canceled, order.Margin, order.Rejected):
            self._order(order, "FAILED")


SAMPLE_END = "2026-12-09"   # ex-ante truncation: calendar-known final decision day


def build_late_days(df: pd.DataFrame, regime: pd.Series) -> dict:
    """Complete full-session days judged ONLY on information through 15:45.

    No future 16:00 / next-session bar existence check (that would use future data
    to filter days); missing execution bars are surfaced when they occur.
    Half days are excluded ex ante from the calendar; sample end is truncated ex ante.
    """
    labels_info = []
    t = pd.Timestamp("2000-01-01 09:45")
    while t <= pd.Timestamp("2000-01-01 15:45"):
        labels_info.append(t.strftime("%H:%M"))
        t += pd.Timedelta(minutes=15)
    idx = df.index
    sub = df[(idx.strftime("%H:%M") >= "09:45") & (idx.strftime("%H:%M") <= "15:45")]
    uniq = sub.assign(d=sub.index.normalize(), l=sub.index.strftime("%H:%M")).drop_duplicates(["d", "l"])
    have = uniq.groupby("d")["l"].apply(lambda s: len(set(s) & set(labels_info)))
    cal = common.xnys()
    start = pd.Timestamp(common.WINDOW["full_start"]).normalize()
    end = pd.Timestamp(SAMPLE_END).normalize()
    all_sessions = pd.DatetimeIndex(cal.sessions_in_range(start, end)).normalize()
    closes = common.session_close_naive()
    days, excluded = [], []
    for d in all_sessions:
        if pd.Timestamp(closes.get(d, d + pd.Timedelta(hours=16))).strftime("%H:%M") != "16:00":
            excluded.append((d, "half_day")); continue
        if int(have.get(d, 0)) < len(labels_info):
            excluded.append((d, "missing_info_bars")); continue
        days.append(d)
    days_idx = pd.DatetimeIndex(days)
    reg = regime.reindex(days_idx)
    up = set(days_idx[(reg > 0).to_numpy()])
    sig = set()
    for d in days_idx:
        labels_d = idx[(idx.normalize() == d) & (idx.strftime("%H:%M") <= "15:45")]
        if len(labels_d) and (df.loc[labels_d, "lsig"] > 0).any():
            sig.add(d)
    return {"days": days_idx, "excluded": excluded, "up_days": up,
            "signal_days": sig & up, "no_signal_days": up - sig}
