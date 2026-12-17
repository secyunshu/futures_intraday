"""Native Backtrader engine R1.1.

Fixes required by REVIEW.md §3 / NEXT.md R1.1:
* full session bars enter the feed (handled in feeds.py); scheduled exits are
  resolved by **label time** inside the engine, never by a pre-filled flag;
* no future availability: the trigger is armed on its signal bar and fills on the
  next real bar; a missing bar while holding is flagged, never backfilled;
* one scenario config drives broker costs AND new-leg sizing (commission, slippage,
  margin), so ex-ante planned risk stays <= 0.5% under stress;
* full order lifecycle ledger (submit/accept/fill/cancel/reject, parent, physical
  open time, planned vs actual slippage);
* per-timestamp risk marks (cash, positions, pending, notional, stop risk, margin,
  available budget) including overnight.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import backtrader as bt
import functools
import json
import common
import math
import numpy as np
import pandas as pd

from common import (
    CASH,
    COMMISSION,
    mnq_qty,
    new_leg_qty,
    planned_risk_pct,
    session_close_naive,
    spec,
)

LAB_LINES = (
    "lsig", "lstop", "bn", "sess", "regime", "rawclose", "orbh1", "orbl1",
    "trig", "stoppx", "exitflag", "dayfirst", "dataok",
)
OHLCV = ("open", "high", "low", "close", "volume")
_EXEC_NAMES = {0: "MARKET", 1: "CLOSE", 2: "LIMIT", 3: "STOP", 4: "STOPLIMIT", 5: "STOPTRAIL", 6: "STOPTRAILLIMIT"}


def _prep(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in LAB_LINES:
        if col not in out.columns:
            out[col] = 0.0
        else:
            out[col] = out[col].fillna(0.0).astype(float)
    for c in OHLCV:
        out[c] = out[c].astype(float)
    return out[["open", "high", "low", "close", "volume", *LAB_LINES]]


class LabFeed(bt.feed.DataBase):  # type: ignore[misc]
    lines = LAB_LINES

    def start(self) -> None:
        super().start()
        self._iter = iter(self.p.dataname.itertuples(index=True, name=None))

    def _load(self) -> bool:
        try:
            row = next(self._iter)
        except StopIteration:
            return False
        lines = self.lines  # type: ignore[assignment]
        lines.datetime[0] = bt.date2num(row[0].to_pydatetime())
        vals = row[1:]
        for i, name in enumerate((*OHLCV, *LAB_LINES)):
            getattr(lines, name)[0] = float(vals[i])
        return True


def new_cerebro(slip_ticks: float = 1.0) -> bt.Cerebro:
    core = bt.Cerebro(stdstats=False, cheat_on_open=True)  # type: ignore[call-arg]
    core.broker.setcash(CASH)
    core.broker.set_slippage_fixed(slip_ticks)
    return core


def add_data(core: bt.Cerebro, df: pd.DataFrame, name: str, commission_mult: float = 1.0,
             margin_mult: float = 1.0) -> None:
    s = spec(name)
    cinfo = bt.CommInfoBase(
        commission=COMMISSION * commission_mult,
        mult=s["mult_tick"],
        margin=s["margin"] * margin_mult,
        commtype=bt.CommInfoBase.COMM_FIXED,
    )
    core.adddata(LabFeed(dataname=_prep(df)), name=name)
    core.broker.addcommissioninfo(cinfo, name=name)


# --------------------------------------------------------------------------- #
# configuration / recorder
# --------------------------------------------------------------------------- #
@dataclass
class RunCfg:
    mode: str                       # b0 | shared | legonly
    arm: str
    instrument: str
    group: str                      # A | B | C
    leg_exit_label: str
    down_days: frozenset = frozenset()
    up_days: frozenset = frozenset()
    b0_state: dict | None = None
    b0_first_stop: dict | None = None
    missed: frozenset = frozenset()
    mnq_margin: float = 5540.0
    margin_mult: float = 1.0
    commission_mult: float = 1.0
    slip_mult: float = 1.0
    allow_b0: bool = True
    allow_leg: bool = True
    b0_scenario_sizing: bool = False
    # R2 variants (None keeps the frozen v1.2 behaviour byte-identical)
    b0_exit_label: str | None = None      # intraday-flat ablation: same-day exit at label
    b0_risk_cap_pct: float | None = None  # cap B0 qty by planned stop risk (e.g. 0.01)
    b0_qty_lock: dict | None = None       # day -> B0 standalone qty (no future info)
    # shared-account idle overnight leg (item 4a)
    idle_overnight: bool = False
    idle_days: frozenset = frozenset()    # complete UP days with no original long signal
    idle_qty: int = 1
    # R3 interventions: sleeve -> {"exit": F/W/T, "risk_pct": 0.02, "halve": True}
    sleeve_cfg: dict | None = None
    trade_start: object | None = None
    # R5 state filters: halve on decision days (V/D/VD) or at exact signal (I)
    halve_days: frozenset = frozenset()
    halve_signals: dict | None = None
    halve_modules: frozenset = frozenset({"B", "ORB"})
    # R6 breakout-failure exit (L frozen at signal) / time control
    breakout_levels: dict | None = None
    exit_fail_modules: frozenset = frozenset()
    time_control: bool = False
    # R7 partial exit at first failure: reduce floor(orig/2), remainder runs original rule
    partial_modules: frozenset = frozenset()
    time_control_modules: frozenset = frozenset({"B", "ORB"})
    max_qty: int | None = None
    partial_delay_bars: int = 0


@dataclass
class Recorder:
    trades: list = field(default_factory=list)
    open_positions: list = field(default_factory=list)
    marks: list = field(default_factory=list)
    signals: list = field(default_factory=list)
    orders: list = field(default_factory=list)
    funnel: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)
    data_issues: list = field(default_factory=list)
    data_blocked: bool = False


@functools.lru_cache(maxsize=1)
def _xnys_sessions() -> frozenset:
    cal = xtra_cal()
    sess = cal.sessions_in_range("2020-01-01", "2026-12-15")
    return frozenset(pd.DatetimeIndex(sess).normalize())


def xtra_cal():
    return common.xnys()


def _next_session(day) -> pd.Timestamp | None:
    d = pd.Timestamp(day).normalize()
    cal = xtra_cal()
    later = cal.sessions_in_range(d + pd.Timedelta(days=1), "2026-12-15")
    if len(later) == 0:
        return None
    return pd.Timestamp(later[0]).normalize()


def json_dumps(obj) -> str:
    try:
        return json.dumps(obj, sort_keys=True)
    except Exception:
        return "{}"


def _lab_min(label: str) -> int:
    h, m = (int(x) for x in label.split(":"))
    return h * 60 + m


def _open_time(label: str) -> str:
    t = pd.Timestamp(f"2000-01-01 {label}") - pd.Timedelta(minutes=15)
    return t.strftime("%H:%M")


class LabStrategy(bt.Strategy):  # type: ignore[misc]
    params = (("cfg", None),)

    def __init__(self) -> None:
        cfg: RunCfg = self.p.cfg
        self.cfg = cfg
        self.mnq = self.datas[0]
        self.leg = self.datas[1] if len(self.datas) > 1 else self.datas[0]
        self.rec = Recorder()
        self.mq = dict(live=None, prot=None, lastday=None, signal=None, dirn=1, st=0.0,
                       sleeve="", exiting=False, armed=None, entry_ref=None,
                       protect_ref=None, signal_price=np.nan, signal_price_raw=np.nan,
                       entry_bar_open=np.nan, planned_risk_pct=np.nan)
        self.lg = dict(live=None, prot=None, signal=None, st=0.0, exit_day=None,
                       exiting=False, armed=None, attempted_day=None, b1_armed_day=None,
                       last_label=None, entry_label=None, exit_label=None, delay_min=0,
                       blocked=False, related_b0_ref=None, signal_equity=float("nan"),
                       planned_risk=float("nan"), planned_qty=0, entry_ref=None,
                       protect_ref=None, exit_ref=None, signal_price=np.nan,
                       signal_price_raw=np.nan, entry_bar_open=np.nan)
        self.idle = dict(live=None, armed=False, entry_ref=None, entry_dt=None, exit_day=None,
                         signal_dt=None, signal_day=None, target_day=None, blocked=False)
        self._seq = 0
        self._order_submit: dict[int, dict] = {}
        self._refs: dict[int, str] = {}

    # ---------------------------------------------------------------- helpers
    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:07d}"

    def _master(self) -> float:
        return max(d.datetime[0] for d in self.datas if len(d) > 0)

    def _master_dt(self) -> pd.Timestamp:
        return pd.Timestamp(bt.num2date(self._master()))

    def _fresh(self, data) -> bool:
        return len(data) > 0 and data.datetime[0] == self._master()

    def _pos(self, data) -> int:
        return int(self.getposition(data).size) if len(data) > 0 else 0

    def _label(self, data) -> str:
        return bt.num2date(data.datetime[0]).strftime("%H:%M")

    def _open_orders(self) -> int:
        return len([o for o in self.broker.get_orders_open() if o.alive()])

    def _account_flat(self) -> bool:
        if self._pos(self.mnq) != 0:
            return False
        if self.leg is not self.mnq and self._pos(self.leg) != 0:
            return False
        if self.mq["armed"] is not None or self.lg["armed"] is not None:
            return False
        return self._open_orders() == 0

    def _bump(self, key: str) -> None:
        self.rec.funnel[key] = self.rec.funnel.get(key, 0) + 1

    def _log_signal(self, **kw: Any) -> None:
        kw.setdefault("event_id", self._next_id("sig"))
        self.rec.signals.append(kw)

    # -------------------------------------------------------- order lifecycle
    def _register(self, order: bt.Order, kind: str, purpose: str, parent_ref: int | None,
                  trigger_price: float, ref_price: float, qty: int, label: str) -> None:
        """Register an order.  ALL prices in this ledger are ORIGINAL POINTS.

        `trigger_price` is the expected executable reference (bar open for market
        orders, stop price for protection).  `ref_price` is the comparison anchor
        (signal price for entries, stop price for protection, bar open for exits)
        and is used to decompose gap vs simulated slippage at fill time.
        """
        if order is None:
            return
        ref = int(order.ref)
        self._refs[ref] = purpose
        self._order_submit[ref] = dict(kind=kind, purpose=purpose, parent_ref=parent_ref,
                                       trigger_price=trigger_price, ref_price=ref_price,
                                       qty=qty, label=label,
                                       created_price_tick=float(order.created.price)
                                       if np.isfinite(order.created.price) else np.nan,
                                       is_stop=bool(order.exectype == bt.Order.Stop))
        self.rec.orders.append(dict(
            event_id=self._next_id("ord"), ref=ref, parent_ref=parent_ref, kind=kind,
            purpose=purpose, status="SUBMITTED", dt=self._master_dt(), label=label,
            physical_open_time=_open_time(label), side="BUY" if order.isbuy() else "SELL",
            direction="BUY" if order.isbuy() else "SELL",
            type=_EXEC_NAMES.get(int(order.exectype), str(order.exectype)),
            price_unit="POINTS", planned_price=trigger_price, fill_price=np.nan,
            planned_price_tick=np.nan, fill_price_tick=np.nan,
            qty=qty, exec_size=0, slippage_points=np.nan, slippage_ticks=np.nan,
            gap_points=np.nan, commission=np.nan,
        ))

    #: how each filled order's trigger is resolved from the execution bar
    def _resolve_trigger(self, order: bt.Order, info: dict) -> tuple[float, float]:
        tick = spec(order.data._name)["tick"]
        bar_open = float(order.data.open[0]) * tick
        created = info.get("created_price_tick", np.nan)
        if info.get("is_stop") and np.isfinite(created):
            stop_px = float(created) * tick
            # long protection is a SELL stop: gap-through executes at the open
            trigger = min(bar_open, stop_px) if not order.isbuy() else max(bar_open, stop_px)
        else:
            trigger = bar_open
        return trigger, bar_open

    def _append_order_event(self, order: bt.Order, info: dict, status: str,
                            dt=None) -> dict:
        tick = spec(order.data._name)["tick"]
        label = self._label(order.data) if len(order.data) else info.get("label", "")
        rec = dict(event_id=self._next_id("ord"), ref=int(order.ref),
                   parent_ref=info.get("parent_ref"), kind=info.get("kind", ""),
                   purpose=info.get("purpose", ""), status=status,
                   dt=dt if dt is not None else self._master_dt(),
                   label=label, physical_open_time=_open_time(label) if label else "",
                   side="BUY" if order.isbuy() else "SELL",
                   direction="BUY" if order.isbuy() else "SELL",
                   type=_EXEC_NAMES.get(int(order.exectype), str(order.exectype)),
                   price_unit="POINTS", planned_price=info.get("trigger_price", np.nan),
                   fill_price=np.nan, planned_price_tick=np.nan, fill_price_tick=np.nan,
                   qty=int(info.get("qty", 0)), exec_size=0,
                   slippage_points=np.nan, slippage_ticks=np.nan, gap_points=np.nan,
                   commission=np.nan)
        self.rec.orders.append(rec)
        return rec

    def notify_order(self, order: bt.Order) -> None:
        ref = int(order.ref)
        info = self._order_submit.get(ref, {})
        if order.status == order.Submitted:
            return  # already recorded at submission registration
        if order.status == order.Accepted:
            self._append_order_event(order, info, "ACCEPTED")
            return
        if order.status == order.Canceled:
            self._append_order_event(order, info, "CANCELED")
            return
        if order.status in (order.Margin, order.Rejected, order.Expired):
            self._append_order_event(order, info, order.getstatusname().upper())
            self.rec.errors.append({"ref": ref, "status": order.getstatusname(),
                                    "data": order.data._name, "kind": info.get("kind", ""),
                                    "dt": str(self._master_dt())})
            self._bump("REJECTED")
            self._cancel_prot(info.get("kind", ""))
            return
        if order.status != order.Completed:
            return
        dt = bt.num2date(order.executed.dt)
        tick = spec(order.data._name)["tick"]
        fill_tick = float(order.executed.price)
        exec_size = int(order.executed.size)
        qty = abs(exec_size)
        trigger, bar_open = self._resolve_trigger(order, info)
        ref_price = float(info.get("ref_price", np.nan))
        rec = self._append_order_event(order, info, "FILLED", dt=dt)
        rec.update(
            fill_price=fill_tick * tick, fill_price_tick=fill_tick,
            planned_price=trigger, planned_price_tick=trigger / tick,
            qty=qty, exec_size=exec_size,
            slippage_points=fill_tick * tick - trigger,
            slippage_ticks=fill_tick - trigger / tick,
            gap_points=trigger - ref_price if np.isfinite(ref_price) else np.nan,
            commission=float(order.executed.comm),
        )
        kind = info.get("kind", "")
        if info.get("purpose", "").startswith("IDLE"):
            self._on_idle_fill(order, dt)
        elif kind == "MNQ":
            self._on_b0_fill(order, dt)
        elif kind == "LEG":
            self._on_leg_fill(order, dt)
        else:
            self.rec.errors.append({"error": "untagged fill", "ref": ref})

    def _cancel_prot(self, kind: str) -> None:
        box = self.mq if kind == "MNQ" else self.lg if kind == "LEG" else None
        if box is not None and box["prot"] is not None:
            self.cancel(box["prot"])
            box["prot"] = None

    # Backtrader routes the first delivered bar to prenext/nextstart.
    def prenext_open(self) -> None:
        self.next_open()

    def prenext(self) -> None:
        self.next()

    def nextstart_open(self) -> None:
        self.next_open()

    def nextstart(self) -> None:
        self.next()

    # ------------------------------------------------------------- next_open
    def next_open(self) -> None:
        if len(self.mnq) == 0:
            return
        master = self._master_dt()
        if self.cfg.trade_start is not None and master.normalize() < pd.Timestamp(self.cfg.trade_start).normalize():
            return
        mnq_fresh = self._fresh(self.mnq)
        leg_fresh = self._fresh(self.leg) if self.leg is not self.mnq else mnq_fresh

        if self.cfg.mode in ("b0", "shared") and mnq_fresh and self.cfg.allow_b0:
            self._b0_next_open(master)
        if self.cfg.mode in ("shared", "legonly") and self.cfg.allow_leg and leg_fresh and self._leg_has_live():
            self._leg_exit_check(master)
        if self.cfg.mode in ("shared", "legonly") and self.cfg.allow_leg and leg_fresh and self.cfg.group == "B":
            self._b1_record_eligibility(master)
        if self.cfg.mode in ("b0", "shared") and mnq_fresh and self.cfg.allow_b0:
            self._b0_submit_armed(master)
        if self.cfg.mode in ("b0", "shared") and mnq_fresh and self.cfg.allow_b0:
            self._b0_intervention_open(master)
        if self.cfg.mode in ("b0", "shared") and mnq_fresh and self.cfg.allow_b0:
            self._b0_breakout_open(master)
        if self.cfg.idle_overnight and mnq_fresh:
            self._idle_next_open(master)
        if self.cfg.mode in ("shared", "legonly") and self.cfg.allow_leg and leg_fresh:
            self._leg_submit_armed(master)

    def _leg_has_live(self) -> bool:
        return self.lg["live"] is not None or self._pos(self.leg) > 0

    def _b0_next_open(self, master: pd.Timestamp) -> None:
        mq = self.mq
        if self._pos(self.mnq) <= 0 or mq["live"] is None or mq["lastday"] is None:
            return
        if self.cfg.b0_exit_label is not None:
            lab_now = self._label(self.mnq)
            entry_day = pd.Timestamp(mq["live"][0]).date()
            if self.mnq.datetime.date(0) == entry_day and _lab_min(lab_now) >= _lab_min(self.cfg.b0_exit_label):
                if mq["prot"] is not None:
                    self.cancel(mq["prot"]); mq["prot"] = None
                if mq.get("prot_half") is not None:
                    self.cancel(mq["prot_half"]); mq["prot_half"] = None
                if not mq["exiting"]:
                    mq["exiting"] = True
                    tick = spec("MNQ")["tick"]
                    bar_open = float(self.mnq.open[0]) * tick
                    o = self.close(data=self.mnq, kind="MNQ")
                    mq["exit_ref"] = int(o.ref) if o is not None else None
                    self._register(o, "MNQ", "ABLATION_EXIT", mq["entry_ref"], bar_open, bar_open,
                                   abs(int(mq["live"][3])), self._label(self.mnq))
                return
        if (
            int(self.mnq.bn[0]) == 0
            and float(self.mnq.sess[0]) > 0
            and self.mnq.datetime.date(0) > mq["lastday"]
            and float(self.mnq.open[0]) > mq["st"]
        ):
            if mq["prot"] is not None:
                self.cancel(mq["prot"])
                mq["prot"] = None
            if mq.get("prot_half") is not None:
                self.cancel(mq["prot_half"])
                mq["prot_half"] = None
            mq["exiting"] = True
            lab = self._label(self.mnq)
            tick = spec("MNQ")["tick"]
            bar_open = float(self.mnq.open[0]) * tick
            exit_qty = abs(int(mq["live"][3]))
            o = self.close(data=self.mnq, kind="MNQ")
            self._register(o, "MNQ", "NEXT_0930_EXIT", mq["entry_ref"], bar_open, bar_open,
                           exit_qty, lab)

    def _b0_submit_armed(self, master: pd.Timestamp) -> None:
        mq = self.mq
        armed = mq["armed"]
        if armed is None:
            return
        mq["armed"] = None
        qty = int(armed["qty"])
        if qty < 1:
            return
        lab = self._label(self.mnq)
        mq["dirn"] = 1
        mq["st"] = armed["stop_orig"]
        mq["signal"] = armed["signal_dt"]
        mq["sleeve"] = armed["sleeve"]
        mq["sleeve_cfg"] = armed.get("sleeve_cfg") or {}
        mq["orig_qty"] = int(armed.get("orig_qty", qty))
        mq["qty_adj"] = armed.get("qty_adj", {})
        mq["state_halved"] = bool(armed.get("state_halved", False))
        mq["breakout_L"] = armed.get("breakout_L")
        mq["fail_eligible"] = bool(armed.get("fail_eligible", False))
        mq["time_eligible"] = bool(armed.get("time_eligible", True))
        mq["partial_eligible"] = bool(armed.get("partial_eligible", False))
        mq["partial_done"] = False
        mq["delay_wait"] = False
        mq["delay_pending"] = False
        mq["delay_decision_ts"] = None
        mq["prot_half"] = None
        mq["last_half_protect_ref"] = None
        mq["entry_fee_total"] = 0.0
        mq["entry_qty_total"] = int(qty)
        mq["fail_count"] = 0
        mq["hold_bars"] = 0
        mq["fail_exit"] = False
        mq["exit_rule"] = None
        mq["last_count_bar"] = None
        mq["fail_bar1"] = None
        mq["fail_bar2"] = None
        mq["fail_decision"] = None
        mq["fail_decision_ts"] = None
        mq["fail_decision_ts"] = None
        mq["exit_rule"] = None
        mq["w_exit"] = False
        mq["t_exit"] = False
        mq["peak_close"] = None
        mq["entry_risk_R"] = None
        mq["exiting"] = False
        tick = spec("MNQ")["tick"]
        bar_open = float(self.mnq.open[0]) * tick
        if self.cfg.b0_exit_label is not None:
            lab_now = self._label(self.mnq)
            if _lab_min(lab_now) >= _lab_min(self.cfg.b0_exit_label):
                # entry bar cannot also be the ablation exit bar
                mq["armed"] = None
                self._log_signal(arm="B0", instrument="MNQ", session=str(self.mnq.datetime.date(0)),
                                 signal_dt=master, eligibility="ABLATION_NO_ROOM",
                                 outcome="SKIP_ENTRY_EQ_EXIT", qty=0)
                self._bump("ABLATION_NO_ROOM")
                return
        mq["signal_price"] = float(armed.get("signal_price", np.nan))       # adjusted
        mq["signal_price_raw"] = float(armed.get("signal_price_raw", np.nan))  # unadjusted
        mq["planned_risk_pct"] = float(armed.get("planned_risk_pct", np.nan))
        mq["signal_equity"] = float(armed.get("signal_equity", np.nan))
        mq["entry_bar_open"] = bar_open
        o = self.buy(data=self.mnq, size=qty, kind="MNQ")
        mq["entry_ref"] = int(o.ref) if o is not None else None
        self._register(o, "MNQ", "ENTRY", None, bar_open, mq["signal_price"], qty, lab)
        if mq.get("partial_eligible") and qty >= 2:
            half = int(qty // 2); rest = qty - half
            ph = self.sell(data=self.mnq, size=half, price=float(armed["stop"]),
                           exectype=bt.Order.Stop, kind="MNQ")
            self._register(ph, "MNQ", "PROTECT", mq["entry_ref"], armed["stop_orig"],
                           armed["stop_orig"], half, lab)
            pr = self.sell(data=self.mnq, size=rest, price=float(armed["stop"]),
                           exectype=bt.Order.Stop, kind="MNQ")
            self._register(pr, "MNQ", "PROTECT", mq["entry_ref"], armed["stop_orig"],
                           armed["stop_orig"], rest, lab)
            mq["prot_half"] = ph
            mq["prot"] = pr
            mq["protect_ref"] = int(pr.ref) if pr is not None else None
        else:
            prot = self.sell(data=self.mnq, size=qty, price=float(armed["stop"]),
                             exectype=bt.Order.Stop, kind="MNQ")
            self._register(prot, "MNQ", "PROTECT", mq["entry_ref"], armed["stop_orig"],
                           armed["stop_orig"], qty, lab)
            mq["protect_ref"] = int(prot.ref) if prot is not None else None
            mq["prot"] = prot

    def _b1_record_eligibility(self, master: pd.Timestamp) -> None:
        if len(self.leg) == 0 or float(self.leg.dayfirst[0]) <= 0:
            return
        day = self.leg.datetime.date(0)
        if self.cfg.mode == "shared":
            ok = self._pos(self.mnq) == 0 and self.mq["armed"] is None
        else:
            key = master - pd.Timedelta(minutes=15)
            pos, pending = self._b0_state_at(key)
            ok = pos == 0 and pending == 0
        self.lg["b1_armed_day"] = day if ok else None

    def _leg_exit_check(self, master: pd.Timestamp) -> None:
        lg = self.lg
        if lg["live"] is None:
            return
        day = self.leg.datetime.date(0)
        lab = self._label(self.leg)
        exit_day = lg["exit_day"]
        if exit_day is None:
            return
        # cross-session: the scheduled exit bar never arrived in the exit session
        if day > exit_day:
            self._flag_data_issue(day, exit_day, f"EXIT_BAR_MISSING_ON_{exit_day}", blocked=True)
            lg["delay_min"] = int((pd.Timestamp(day) - pd.Timestamp(exit_day)).total_seconds() // 60)
            self._force_leg_exit(master, lab, "SCHED_EXIT_DELAYED")
            return
        if day < exit_day:
            # exit before the scheduled day would be a logic error
            self.rec.errors.append({"error": "leg live before exit day", "day": str(day)})
            return
        # gap while holding (missing protection/valuation bar)
        last = lg["last_label"]
        if last is not None and _lab_min(lab) - _lab_min(last) > 15:
            self._flag_data_issue(day, day, f"BAR_GAP_{last}_TO_{lab}", blocked=True)
            lg["blocked"] = True
        lg["last_label"] = lab
        if _lab_min(lab) >= _lab_min(self.cfg.leg_exit_label):
            self._force_leg_exit(master, lab, "SCHED_EXIT")

    def _flag_data_issue(self, day, exit_day, reason: str, blocked: bool) -> None:
        rec = {"arm": self.cfg.arm, "day": str(day), "exit_day": str(exit_day),
               "reason": reason, "kind": "LEG", "blocked": bool(blocked)}
        self.rec.data_issues.append(rec)
        self._bump("DATA_INCOMPLETE")
        if blocked:
            self.rec.data_blocked = True
            self.lg["blocked"] = True

    def _force_leg_exit(self, master: pd.Timestamp, lab: str, purpose: str) -> None:
        lg = self.lg
        prot_ref = int(lg["prot"].ref) if lg["prot"] is not None else None
        if lg["prot"] is not None:
            self.cancel(lg["prot"])
            lg["prot"] = None
        lg["exiting"] = True
        tick = spec(self.cfg.instrument)["tick"]
        bar_open = float(self.leg.open[0]) * tick
        exit_qty = abs(int(lg["live"][3])) if lg["live"] is not None else 0
        o = self.close(data=self.leg, kind="LEG")
        lg["exit_ref"] = int(o.ref) if o is not None else None
        self._register(o, "LEG", purpose, prot_ref, bar_open, bar_open, exit_qty, lab)

    def _leg_submit_armed(self, master: pd.Timestamp) -> None:
        lg = self.lg
        armed = lg["armed"]
        if armed is None:
            return
        lg["armed"] = None
        qty = int(armed["qty"])
        if qty < 1:
            return
        lab = self._label(self.leg)
        day = self.leg.datetime.date(0)
        if day != armed["exit_day"]:
            # the entry bar never arrived in the signal session: do not backfill
            self._flag_data_issue(day, armed["exit_day"], "ENTRY_BAR_MISSING", blocked=True)
            self._log_signal(arm=self.cfg.arm, instrument=self.cfg.instrument,
                             session=str(armed["exit_day"]), signal_dt=armed["signal_dt"],
                             eligibility="DATA_GAP_ENTRY", outcome="NO_FILL", qty=0)
            return
        if lab != armed["entry_label"]:
            lg["delay_min"] = _lab_min(lab) - _lab_min(armed["entry_label"])
            self._flag_data_issue(day, day, f"ENTRY_DELAY_{armed['entry_label']}_TO_{lab}", blocked=True)
        lg["st"] = float(armed["stop_orig"])
        lg["signal"] = armed["signal_dt"]
        lg["exit_day"] = armed["exit_day"]
        lg["signal_equity"] = float(armed.get("equity", float("nan")))
        lg["planned_risk"] = float(armed.get("planned_risk", float("nan")))
        lg["planned_qty"] = qty
        lg["entry_label"] = lab
        lg["last_label"] = lab
        lg["exiting"] = False
        lg["related_b0_ref"] = armed.get("related_b0_ref")
        tick = spec(self.cfg.instrument)["tick"]
        bar_open = float(self.leg.open[0]) * tick
        lg["signal_price"] = float(armed.get("signal_price", np.nan))       # adjusted
        lg["signal_price_raw"] = float(armed.get("signal_price_raw", np.nan))  # raw
        lg["entry_bar_open"] = bar_open
        o = self.buy(data=self.leg, size=qty, kind="LEG")
        lg["entry_ref"] = int(o.ref) if o is not None else None
        self._register(o, "LEG", "ENTRY", None, bar_open, lg["signal_price"], qty, lab)
        prot = self.sell(data=self.leg, size=qty, price=float(armed["stop_tick"]),
                         exectype=bt.Order.Stop, kind="LEG")
        self._register(prot, "LEG", "PROTECT", int(o.ref) if o is not None else None,
                       armed["stop_orig"], armed["stop_orig"], qty, lab)
        lg["protect_ref"] = int(prot.ref) if prot is not None else None
        lg["prot"] = prot

    # ------------------------------------------------------------------ next
    def _pending_entry_budget(self) -> dict:
        """Reserve budget for entries armed by THIS bar's decision (next bar fill).

        Margin + commission are reserved against cash; notional is reserved against
        the 3.5x gross cap.  Protection orders are NOT charged again: their risk
        already sits on the open position.
        """
        qty = 0; notional = 0.0; margin = 0.0; commission = 0.0
        for box, name in ((self.mq, "MNQ"), (self.lg, self.cfg.instrument)):
            armed = box.get("armed")
            if not armed:
                continue
            q = int(armed["qty"])
            qty += q
            if name == "MNQ":
                px_raw = float(armed.get("signal_price_raw", np.nan))
            else:
                px_raw = float(armed.get("signal_price_raw", np.nan))
            if not np.isfinite(px_raw):
                px_raw = float(armed.get("signal_price", np.nan))
            notional += q * px_raw * spec(name)["point_value"]
            margin += q * spec(name)["margin"] * self.cfg.margin_mult
            commission += q * spec(name)["commission"] * self.cfg.commission_mult
        return dict(pending_entry_qty=qty, pending_entry_notional=notional,
                    pending_entry_margin=margin, pending_entry_commission=commission)

    def _exposure_snapshot(self) -> dict:
        """Per-timestamp exposure; called AFTER this bar's decisions.

        Record cutoff: the snapshot is taken at the end of next(), after the broker
        has processed the bar's fills/cancels AND after this bar has armed next-bar
        entries, so pending reservations are visible.  Bar timestamps are bar ends;
        the true second-level trigger instant is unknown and never fabricated.
        """
        mnq_tick = spec("MNQ")["tick"]
        mnq_adj = float(self.mnq.close[0]) * mnq_tick if len(self.mnq) else np.nan
        mnq_raw = float(self.mnq.rawclose[0]) if len(self.mnq) else np.nan
        broker_mnq = self._pos(self.mnq)
        if self.leg is self.mnq:
            # C1 shares the MNQ instrument; attribute to LEG and use the UNADJUSTED
            # price for notional (stop distance keeps adjusted coordinates).
            leg_pos = abs(int(self.lg["live"][3])) if self.lg["live"] is not None else 0
            mnq_pos = max(0, broker_mnq - leg_pos)
            leg_price_adj = mnq_adj
            leg_price_raw = mnq_raw
        else:
            mnq_pos = broker_mnq
            leg_pos = self._pos(self.leg)
            leg_price_adj = (float(self.leg.close[0]) * spec(self.cfg.instrument)["tick"]
                             if len(self.leg) else np.nan)
            leg_price_raw = (float(self.leg.rawclose[0]) if len(self.leg) else np.nan)
        inst = self.cfg.instrument
        V = spec(inst)["point_value"]
        mnq_notional = 0.0 if not mnq_pos else abs(mnq_pos) * mnq_raw * spec("MNQ")["point_value"]
        leg_notional = 0.0 if not leg_pos else abs(leg_pos) * leg_price_raw * V
        mnq_margin = abs(mnq_pos) * spec("MNQ")["margin"] * self.cfg.margin_mult
        leg_margin = abs(leg_pos) * spec(inst)["margin"] * self.cfg.margin_mult
        mnq_stop_risk = (abs(mnq_pos) * max(0.0, mnq_adj - float(self.mq["st"]))
                         * spec("MNQ")["point_value"]
                         if mnq_pos and np.isfinite(self.mq["st"]) else 0.0)
        leg_stop_risk = (abs(leg_pos) * max(0.0, leg_price_adj - float(self.lg["st"])) * V
                         if leg_pos and np.isfinite(self.lg["st"]) else 0.0)
        pend = self._pending_entry_budget()
        pending_new = int(self.mq["armed"] is not None) + int(self.lg["armed"] is not None)
        pending_prot = int(self.mq["prot"] is not None) + int(self.lg["prot"] is not None)
        value = float(self.broker.getvalue())
        cash = float(self.broker.getcash())
        avail_notional = max(0.0, 3.5 * value - mnq_notional - leg_notional
                             - pend["pending_entry_notional"])
        avail_cash = cash - pend["pending_entry_margin"] - pend["pending_entry_commission"]
        return dict(value=value, cash=cash, mnq_pos=mnq_pos, leg_pos=leg_pos,
                    mnq_price_raw=float(mnq_raw), leg_price_raw=float(leg_price_raw),
                    mnq_notional=float(mnq_notional), leg_notional=float(leg_notional),
                    mnq_margin=float(mnq_margin), leg_margin=float(leg_margin),
                    mnq_stop_risk=float(mnq_stop_risk), leg_stop_risk=float(leg_stop_risk),
                    pending_new_entries=pending_new, pending_protection=pending_prot,
                    pending_total=pending_new + pending_prot,
                    pending_entry_qty=pend["pending_entry_qty"],
                    pending_entry_notional=float(pend["pending_entry_notional"]),
                    pending_entry_margin=float(pend["pending_entry_margin"]),
                    pending_entry_commission=float(pend["pending_entry_commission"]),
                    entry_reserved_margin=float(pend["pending_entry_margin"]
                                                + pend["pending_entry_commission"]),
                    available_cash=float(avail_cash), available_notional=float(avail_notional),
                    strategy_allowed=1.0 if self._account_flat() else 0.0,
                    gate=float(self.mnq.regime[0]) if len(self.mnq) else float("nan"),
                    record_note="bar_close_after_fills_and_decisions; pending=armed+alive_protection; "
                                "notional=UNADJUSTED(MNQ/C1); bar_end_timestamp; seconds_unknown")

    def next(self) -> None:
        if len(self.mnq) == 0:
            return
        master = self._master_dt()
        if self.cfg.trade_start is not None and master.normalize() < pd.Timestamp(self.cfg.trade_start).normalize():
            snap = self._exposure_snapshot()
            self.rec.marks.append((master, snap["value"], snap["cash"], snap["mnq_pos"], snap["leg_pos"],
                                   snap["mnq_price_raw"], snap["leg_price_raw"],
                                   snap["mnq_notional"], snap["leg_notional"], snap["mnq_margin"],
                                   snap["leg_margin"], snap["mnq_stop_risk"], snap["leg_stop_risk"],
                                   snap["pending_new_entries"], snap["pending_protection"],
                                   snap["pending_total"], snap["pending_entry_qty"],
                                   snap["pending_entry_notional"], snap["pending_entry_margin"],
                                   snap["pending_entry_commission"], snap["entry_reserved_margin"],
                                   snap["available_cash"], snap["available_notional"],
                                   snap["strategy_allowed"], snap["gate"], snap["record_note"]))
            return
        mnq_fresh = self._fresh(self.mnq)
        leg_fresh = self._fresh(self.leg) if self.leg is not self.mnq else mnq_fresh
        # decisions run BEFORE the snapshot so pending reservations are visible
        if self.cfg.mode in ("b0", "shared") and mnq_fresh and self.cfg.allow_b0:
            self._b0_next(master)
        if self.cfg.mode in ("shared", "legonly") and self.cfg.allow_leg:
            if self.cfg.group in ("A", "B"):
                if leg_fresh:
                    self._leg_next(master)
            elif mnq_fresh:
                self._c1_next(master)
        self._b0_intervention_next(master)
        self._b0_breakout_next(master)
        if self.cfg.idle_overnight and mnq_fresh:
            self._idle_next(master)
        snap = self._exposure_snapshot()
        self.rec.marks.append((master, snap["value"], snap["cash"], snap["mnq_pos"], snap["leg_pos"],
                               snap["mnq_price_raw"], snap["leg_price_raw"],
                               snap["mnq_notional"], snap["leg_notional"], snap["mnq_margin"],
                               snap["leg_margin"], snap["mnq_stop_risk"], snap["leg_stop_risk"],
                               snap["pending_new_entries"], snap["pending_protection"],
                               snap["pending_total"], snap["pending_entry_qty"],
                               snap["pending_entry_notional"], snap["pending_entry_margin"],
                               snap["pending_entry_commission"], snap["entry_reserved_margin"],
                               snap["available_cash"], snap["available_notional"],
                               snap["strategy_allowed"], snap["gate"], snap["record_note"]))

    # --------------------------------------------------------------- B0 logic
    def _b0_next(self, master: pd.Timestamp) -> None:
        mq = self.mq
        dt = self.mnq.datetime.datetime(0)
        if self._pos(self.mnq) > 0 or dt.date() == mq["lastday"]:
            return
        if not 0 <= int(self.mnq.bn[0]) <= 24:
            return
        if not (float(self.mnq.regime[0]) > 0 and float(self.mnq.lsig[0])):
            return
        lsig = int(self.mnq.lsig[0])
        sleeve = "ORB" if lsig == 1 else "B"
        sc = dict((self.cfg.sleeve_cfg or {}).get(sleeve, {}))
        tick = spec("MNQ")["tick"]
        close_tick = float(self.mnq.close[0])
        stop_tick = min(float(self.mnq.lstop[0]), close_tick - 0.5 / tick)
        if not (np.isfinite(stop_tick) and stop_tick > 0):
            return
        raw = float(self.mnq.rawclose[0])
        if not self._account_flat():
            self._log_signal(arm="B0", instrument="MNQ", session=str(dt.date()), signal_dt=master,
                             eligibility="ACCOUNT_BUSY", outcome="CROWDED_B0", price_orig=raw,
                             stop_orig=stop_tick * tick, qty=0)
            self._bump("CROWDED_B0")
            return
        # Main ledger keeps the R1 stress definition for the frozen MNQ leg:
        # margin scales with the scenario, commission stays at the frozen 1.25.
        # The alternate "scenario-sized" B0 ledger additionally scales commission
        # (stress_alt_b0.csv) and is reported as a separate column, per NEXT R1.1.
        equity_now = float(self.broker.getvalue())
        if self.cfg.b0_scenario_sizing:
            qty = mnq_qty(equity_now, raw,
                          self.cfg.mnq_margin * self.cfg.margin_mult,
                          commission=COMMISSION * self.cfg.commission_mult)
        else:
            qty = mnq_qty(equity_now, raw,
                          self.cfg.mnq_margin * self.cfg.margin_mult,
                          commission=COMMISSION * self.cfg.commission_mult)
        lock = None
        if self.cfg.b0_qty_lock is not None:
            lock = (self.cfg.b0_qty_lock.get(master)
                    or self.cfg.b0_qty_lock.get(pd.Timestamp(master))
                    or self.cfg.b0_qty_lock.get(dt.date())
                    or self.cfg.b0_qty_lock.get(str(dt.date())))
            if lock is None:
                self._log_signal(arm="B0", instrument="MNQ", session=str(dt.date()),
                                 signal_dt=master, eligibility="LOCKED_NO_B0_SIGNAL",
                                 outcome="SKIP", price_orig=raw, stop_orig=stop_tick * tick, qty=0)
                self._bump("LOCKED_NO_B0_SIGNAL")
                return
            qty = min(qty, int(lock))   # own margin/leverage cap still applies
        if self.cfg.b0_risk_cap_pct is not None:
            raw_stop = raw - (close_tick * tick - stop_tick * tick)
            risk_lot = ((raw - raw_stop + 2 * tick * self.cfg.slip_mult) * spec("MNQ")["point_value"]
                        + 2 * COMMISSION * self.cfg.commission_mult)
            cap = int(math.floor(self.cfg.b0_risk_cap_pct * equity_now / risk_lot)) \
                if risk_lot > 0 else 0
            qty = min(qty, cap)
            if qty < 1:
                self._log_signal(arm="B0", instrument="MNQ", session=str(dt.date()),
                                 signal_dt=master, eligibility="RISK_CAP_ZERO",
                                 outcome="SKIP", price_orig=raw, stop_orig=stop_tick * tick, qty=0,
                                 risk_cap_pct=self.cfg.b0_risk_cap_pct)
                self._bump("RISK_CAP_ZERO")
                return
        mq["lastday"] = dt.date()   # any signal consumes the day, even if skipped
        orig_qty = qty
        qty_adj = {"orig": int(orig_qty)}
        if sc.get("risk_pct"):
            budget = (((close_tick * tick - stop_tick * tick) + 2 * tick * self.cfg.slip_mult)
                      * spec("MNQ")["point_value"] + 2 * COMMISSION * self.cfg.commission_mult)
            cap = int(math.floor(float(sc["risk_pct"]) * equity_now / budget)) if budget > 0 else 0
            qty = min(qty, cap)
            qty_adj["risk_cap"] = int(cap)
            if qty < orig_qty:
                self._log_signal(arm="B0", instrument="MNQ", session=str(dt.date()),
                                 signal_dt=master, eligibility="R3_C_RISK_CAP", outcome="ADJUSTED",
                                 price_orig=raw, stop_orig=stop_tick * tick, qty=qty,
                                 orig_qty=int(orig_qty), risk_pct=float(sc["risk_pct"]))
        if sc.get("halve"):
            qty = int(math.floor(qty * 0.5))
            qty_adj["halve"] = qty
        state_halved = False
        if self.cfg.max_qty is not None and qty > int(self.cfg.max_qty):
            qty = int(self.cfg.max_qty); qty_adj["max_qty"] = qty
        if sleeve in self.cfg.halve_modules and (
                dt.date() in self.cfg.halve_days or
                (self.cfg.halve_signals and (master in self.cfg.halve_signals))):
            qty = int(math.floor(qty * 0.5))
            qty_adj["state_halve"] = qty
            state_halved = True
        entry_lab = (pd.Timestamp(master) + pd.Timedelta(minutes=15)).strftime("%H:%M")
        if sc.get("exit") == "F" and entry_lab >= "16:00":
            self._log_signal(arm="B0", instrument="MNQ", session=str(dt.date()), signal_dt=master,
                             eligibility="R3_F_LAST_BAR", outcome="SKIP", price_orig=raw,
                             stop_orig=stop_tick * tick, qty=0, orig_qty=int(orig_qty))
            self._bump("R3_SKIP_LAST_BAR")
            return
        if qty < 1:
            self._log_signal(arm="B0", instrument="MNQ", session=str(dt.date()), signal_dt=master,
                             eligibility="R3_ZERO_QTY", outcome="SKIP_ZERO", price_orig=raw,
                             stop_orig=stop_tick * tick, qty=0, orig_qty=int(orig_qty),
                             risk_pct=sc.get("risk_pct"), halve=bool(sc.get("halve")))
            self._bump("R3_SKIP_ZERO")
            return
        signal_price_adj = close_tick * tick   # same adjusted coordinate as fills/stops
        planned_risk_pct = ((((signal_price_adj - stop_tick * tick)
                             + 2 * tick * self.cfg.slip_mult) * spec("MNQ")["point_value"]
                            + 2 * COMMISSION * self.cfg.commission_mult) * qty / equity_now) \
            if equity_now else np.nan
        mq["armed"] = dict(qty=qty, stop=stop_tick, stop_orig=stop_tick * tick,
                           signal_dt=master, sleeve="ORB" if lsig == 1 else "B",
                           signal_price=signal_price_adj, signal_price_raw=raw,
                           planned_risk_pct=planned_risk_pct, signal_equity=equity_now,
                           sleeve_cfg=sc, orig_qty=int(orig_qty),
                           qty_adj=qty_adj, state_halved=state_halved,
                           breakout_L=(self.cfg.breakout_levels or {}).get(master),
                           fail_eligible=bool(sleeve in self.cfg.exit_fail_modules),
                           time_eligible=bool(sleeve in self.cfg.time_control_modules),
                           partial_eligible=bool(sleeve in self.cfg.partial_modules))
        self._log_signal(arm="B0", instrument="MNQ", session=str(dt.date()), signal_dt=master,
                         eligibility="UP_LONG", outcome="ARMED", price_orig=raw,
                         price_adj=signal_price_adj, stop_orig=stop_tick * tick, qty=qty,
                         equity=float(self.broker.getvalue()))

    # ------------------------------------------------------- A / B leg logic
    def _leg_next(self, master: pd.Timestamp) -> None:
        cfg, lg = self.cfg, self.lg
        day = self.leg.datetime.date(0)
        if lg["attempted_day"] == day or float(self.leg.trig[0]) <= 0:
            return
        lg["attempted_day"] = day
        signal_lab = self._label(self.leg)
        record = dict(arm=cfg.arm, instrument=cfg.instrument, session=str(day),
                      signal_dt=master, signal_label=signal_lab,
                      signal_open_time=_open_time(signal_lab),
                      price_orig=float(self.leg.rawclose[0]),
                      stop_orig=float(self.leg.stoppx[0]))
        if day in cfg.missed:
            self._log_signal(**record, eligibility="MISSED_MASK", outcome="SKIP")
            self._bump("MISSED_MASK")
            return
        if cfg.group == "B" and lg["b1_armed_day"] != day:
            self._log_signal(**record, eligibility="MNQ_NOT_FLAT_0700", outcome="SKIP")
            self._bump("B1_MNQ_NOT_FLAT")
            return
        if cfg.group == "A" and day not in cfg.down_days:
            self._log_signal(**record, eligibility="GATE_BLOCKED", outcome="SKIP")
            self._bump("GATE_BLOCKED")
            return
        if not self._account_flat():
            self._log_signal(**record, eligibility="ACCOUNT_BUSY", outcome="SKIP")
            self._bump("ACCOUNT_BUSY")
            return
        equity = float(self.broker.getvalue())
        qty, detail = new_leg_qty(equity, float(self.broker.getcash()),
                                  record["price_orig"], record["stop_orig"], cfg.instrument,
                                  cfg.margin_mult, cfg.commission_mult, cfg.slip_mult)
        if qty < 1:
            self._log_signal(**record, eligibility="SIZED", outcome="SIZE_ZERO", qty=0, detail=detail)
            self._bump("SIZE_ZERO")
            return
        risk = planned_risk_pct(record["price_orig"], record["stop_orig"], qty, equity,
                                cfg.instrument, cfg.commission_mult, cfg.slip_mult)
        if not (np.isfinite(risk) and risk <= 0.005 + 1e-12):
            self._log_signal(**record, eligibility="RISK_BUDGET", outcome="REJECTED_PLANNED_RISK",
                             qty=qty, detail=detail, planned_risk_pct=risk)
            self._bump("PLANNED_RISK_REJECT")
            self.rec.errors.append({"error": "planned risk > 0.5%", "arm": cfg.arm,
                                    "date": str(day), "planned_risk_pct": risk})
            return
        tick = spec(cfg.instrument)["tick"]
        entry_lab = (pd.Timestamp(f"2000-01-01 {signal_lab}") + pd.Timedelta(minutes=15)).strftime("%H:%M")
        lg["armed"] = dict(qty=qty, stop_tick=record["stop_orig"] / tick,
                           stop_orig=record["stop_orig"], signal_dt=master, exit_day=day,
                           equity=equity, entry_label=entry_lab, planned_risk=risk,
                           related_b0_ref=None,
                           signal_price=float(self.leg.close[0]) * spec(cfg.instrument)["tick"],
                           signal_price_raw=record["price_orig"])
        self._log_signal(**record, eligibility="SIZED", outcome="ARMED", qty=qty, detail=detail,
                         equity=equity, planned_risk_pct=risk, entry_label=entry_lab,
                         price_adj=float(self.leg.close[0]) * spec(cfg.instrument)["tick"])
        self._bump("ARMED")

    def _b0_state_at(self, key: pd.Timestamp) -> tuple[int, int]:
        if not self.cfg.b0_state:
            return (0, 0)
        rec = self.cfg.b0_state.get(key)
        return (int(rec[0]), int(rec[1])) if rec else (0, 0)

    # ------------------------------------------------------------- C1 logic
    def _c1_next(self, master: pd.Timestamp) -> None:
        cfg, lg = self.cfg, self.lg
        day = self.mnq.datetime.date(0)
        if self._pos(self.mnq) > 0 or lg["attempted_day"] == day:
            return
        if cfg.mode == "shared":
            if day not in cfg.up_days:
                return
            first = self._today_first_stop_shared(day)
            stop_lab = first["stop_label"] if first else None
            related_ref = first["entry_ref"] if first else None
        else:
            if not cfg.b0_first_stop or day not in cfg.b0_first_stop:
                return
            val = cfg.b0_first_stop[day]
            stop_lab = val["stop_label"] if isinstance(val, dict) else val
            related_ref = val.get("entry_ref") if isinstance(val, dict) else None
        if stop_lab is None:
            return
        h1 = float(self.mnq.orbh1[0])
        l1 = float(self.mnq.orbl1[0])
        tick = spec("MNQ")["tick"]
        lab = self._label(self.mnq)
        if not (np.isfinite(h1) and np.isfinite(l1) and h1 > l1 > 0):
            return
        earliest = max((pd.Timestamp(f"2000-01-01 {stop_lab}") + pd.Timedelta(minutes=30)).strftime("%H:%M"),
                       "10:45")
        if lab < earliest or lab > "15:15":
            return
        if len(self.mnq) < 2:
            return
        prev_close = float(self.mnq.close[-1]) * tick
        close = float(self.mnq.close[0]) * tick
        if not (prev_close <= h1 and close > h1):
            return
        lg["attempted_day"] = day
        record = dict(arm="C1", instrument="MNQ", session=str(day), signal_dt=master,
                      signal_label=lab, signal_open_time=_open_time(lab),
                      price_orig=float(self.mnq.rawclose[0]), stop_orig=l1)
        if day in cfg.missed:
            self._log_signal(**record, eligibility="MISSED_MASK", outcome="SKIP")
            self._bump("MISSED_MASK")
            return
        if not self._account_flat():
            self._log_signal(**record, eligibility="ACCOUNT_BUSY", outcome="SKIP")
            self._bump("ACCOUNT_BUSY")
            return
        p_adj = close
        s_raw = record["price_orig"] - (p_adj - l1)
        equity = float(self.broker.getvalue())
        qty, detail = new_leg_qty(equity, float(self.broker.getcash()), record["price_orig"], s_raw,
                                  "MNQ", cfg.margin_mult, cfg.commission_mult, cfg.slip_mult)
        if qty < 1:
            self._log_signal(**record, eligibility="SIZED", outcome="SIZE_ZERO", qty=0, detail=detail)
            self._bump("SIZE_ZERO")
            return
        risk = planned_risk_pct(record["price_orig"], s_raw, qty, equity, "MNQ",
                                cfg.commission_mult, cfg.slip_mult)
        if not (np.isfinite(risk) and risk <= 0.005 + 1e-12):
            self._log_signal(**record, eligibility="RISK_BUDGET", outcome="REJECTED_PLANNED_RISK",
                             qty=qty, detail=detail, planned_risk_pct=risk)
            self._bump("PLANNED_RISK_REJECT")
            self.rec.errors.append({"error": "C1 planned risk > 0.5%", "date": str(day)})
            return
        entry_lab = (pd.Timestamp(f"2000-01-01 {lab}") + pd.Timedelta(minutes=15)).strftime("%H:%M")
        lg["armed"] = dict(qty=qty, stop_tick=l1 / tick, stop_orig=l1, signal_dt=master,
                           exit_day=day, equity=equity, entry_label=entry_lab,
                           planned_risk=risk, related_b0_ref=related_ref,
                           signal_price=p_adj, signal_price_raw=record["price_orig"])
        self._log_signal(**record, eligibility="SIZED", outcome="ARMED", qty=qty, detail=detail,
                         equity=equity, planned_risk_pct=risk, entry_label=entry_lab,
                         related_b0_ref=related_ref, price_adj=p_adj)
        self._bump("ARMED")

    def _today_first_stop_shared(self, day) -> dict | None:
        for t in self.rec.trades:
            if t["kind"] != "MNQ" or t["entry_dt"].date() != day:
                continue
            if t["reason"] == "STOP" and t["exit_dt"].date() == day:
                return {"stop_label": t["exit_dt"].strftime("%H:%M"),
                        "entry_ref": t.get("entry_ref")}
            return None
        return None

    # --------------------------------------------------------------- fills
    # ---------------------------------------------------- idle overnight leg
    def _idle_next(self, master: pd.Timestamp) -> None:
        if self.idle["live"] is not None or self.idle["armed"]:
            return
        day = self.mnq.datetime.date(0)
        if pd.Timestamp(day).normalize() not in _xnys_sessions():
            return
        if day not in self.cfg.idle_days:
            return
        if self._label(self.mnq) != "15:45":
            return
        if not self._account_flat():
            self._log_signal(arm="IDLE", instrument="MNQ", session=str(day), signal_dt=master,
                             eligibility="ORIGINAL_BUSY", outcome="SKIP", qty=0)
            return
        target = _next_session(day)
        if target is None:
            return
        self.idle["armed"] = True
        self.idle["signal_dt"] = master
        self.idle["signal_day"] = day
        self.idle["target_day"] = target
        self._log_signal(arm="IDLE", instrument="MNQ", session=str(day), signal_dt=master,
                         eligibility="IDLE_UP_NO_SIGNAL", outcome="ARMED", qty=self.cfg.idle_qty)

    def _idle_next_open(self, master: pd.Timestamp) -> None:
        lab = self._label(self.mnq)
        idle = self.idle
        day = self.mnq.datetime.date(0)
        if pd.Timestamp(day).normalize() not in _xnys_sessions():
            return
        if idle["armed"] and idle["signal_day"] is not None and (
                day > idle["signal_day"]
                or (day == idle["signal_day"] and lab > "16:00")):
            idle["armed"] = False
            self.rec.data_issues.append({"arm": "IDLE", "day": str(idle["signal_day"]),
                                         "reason": "IDLE_ENTRY_BAR_MISSING", "blocked": True})
            self.rec.data_blocked = True
            return
        if idle["armed"] and lab == "16:00" and self._pos(self.mnq) == 0:
            tick = spec("MNQ")["tick"]
            price = float(self.mnq.open[0]) * tick
            value = float(self.broker.getvalue())
            cash = float(self.broker.getcash())
            notional = price * spec("MNQ")["point_value"] * self.cfg.idle_qty
            margin = spec("MNQ")["margin"] * self.cfg.idle_qty * self.cfg.margin_mult
            if notional > 3.5 * value or margin > 0.5 * value or margin > cash:
                idle["armed"] = False
                self.rec.data_issues.append({"arm": "IDLE", "day": str(idle["signal_day"]),
                                             "reason": "IDLE_MARGIN_NOTIONAL_REJECT",
                                             "notional": notional, "margin": margin, "blocked": True})
                self._bump("IDLE_MARGIN_REJECT")
                return
            idle["armed"] = False
            o = self.buy(data=self.mnq, size=self.cfg.idle_qty, kind="MNQ")
            idle["entry_ref"] = int(o.ref) if o is not None else None
            idle["exit_day"] = day
            idle["blocked"] = False
            bar_open = price
            self._register(o, "MNQ", "IDLE_ENTRY", None, bar_open, bar_open,
                           self.cfg.idle_qty, lab)
            return
        if idle["live"] is not None:
            target = idle["target_day"]
            if target is None or pd.Timestamp(day).normalize() < target:
                return
            if pd.Timestamp(day).normalize() == target and lab == "09:45":
                tick = spec("MNQ")["tick"]
                bar_open = float(self.mnq.open[0]) * tick
                o = self.close(data=self.mnq, kind="MNQ")
                self._register(o, "MNQ", "IDLE_EXIT", idle["entry_ref"], bar_open, bar_open,
                               abs(int(idle["live"][3])), lab)
            elif pd.Timestamp(day).normalize() == target and lab > "09:45":
                idle["blocked"] = True
                self.rec.data_issues.append({"arm": "IDLE", "day": str(day), "target": str(target),
                                             "reason": "IDLE_EXIT_BAR_MISSING", "blocked": True})
                self.rec.data_blocked = True
                tick = spec("MNQ")["tick"]
                bar_open = float(self.mnq.open[0]) * tick
                o = self.close(data=self.mnq, kind="MNQ")
                self._register(o, "MNQ", "IDLE_EXIT", idle["entry_ref"], bar_open, bar_open,
                               abs(int(idle["live"][3])), lab)
            elif pd.Timestamp(day).normalize() > target:
                idle["blocked"] = True
                self.rec.data_issues.append({"arm": "IDLE", "day": str(day), "target": str(target),
                                             "reason": "IDLE_TARGET_SESSION_MISSING", "blocked": True})
                self.rec.data_blocked = True
                tick = spec("MNQ")["tick"]
                bar_open = float(self.mnq.open[0]) * tick
                o = self.close(data=self.mnq, kind="MNQ")
                self._register(o, "MNQ", "IDLE_EXIT", idle["entry_ref"], bar_open, bar_open,
                               abs(int(idle["live"][3])), lab)

    def _on_idle_fill(self, order: bt.Order, dt) -> None:
        idle = self.idle
        info = self._order_submit.get(int(order.ref), {})
        if order.isbuy():
            idle["live"] = (dt, float(order.executed.price), abs(int(order.executed.size)),
                            float(order.executed.comm))
            return
        if idle["live"] is None:
            self.rec.errors.append({"error": "idle exit without entry", "dt": str(dt)})
            return
        entry_dt, entry_tick, qty, entry_fee = idle["live"]
        exit_tick = float(order.executed.price)
        tick = spec("MNQ")["tick"]
        mult = spec("MNQ")["mult_tick"]
        net = (exit_tick - entry_tick) * mult * qty - entry_fee - float(order.executed.comm)
        self.rec.trades.append(dict(
            kind="IDLE", arm="IDLE", instrument="MNQ", signal_dt=idle.get("signal_dt"),
            signal_physical_dt=idle.get("signal_dt"),
            entry_dt=entry_dt, entry_physical_dt=entry_dt - pd.Timedelta(minutes=15),
            exit_dt=dt, exit_physical_dt=dt - pd.Timedelta(minutes=15),
            side="LONG", direction="BUY", sleeve="IDLE", size=qty,
            entry_qty=qty, exit_qty=qty, entry=entry_tick * tick, exit=exit_tick * tick,
            stop=np.nan, reason="IDLE_NEXT_OPEN", net=float(net), entry_fee=entry_fee,
            exit_fee=float(order.executed.comm), entry_ref=idle["entry_ref"],
            exit_ref=int(order.ref), protect_ref=None, signal_price=np.nan,
            signal_price_raw=np.nan, entry_bar_open=np.nan, entry_gap_points=0.0,
            entry_slip_points=0.0, exit_trigger_price=exit_tick * tick,
            exit_gap_points=0.0, exit_slip_points=0.0, entry_label="16:00",
            exit_label=dt.strftime("%H:%M"), data_incomplete=bool(idle.get("blocked")),
            blocked=bool(idle.get("blocked")),
            planned_risk_pct=np.nan, post_entry_risk_pct=np.nan, actual_risk_pct=np.nan,
            realized_loss_pct=np.nan, related_b0_ref=None))
        idle["live"] = None
        idle["entry_ref"] = None
        idle["blocked"] = False

    def _fill_trigger(self, order: bt.Order) -> tuple[float, float]:
        info = self._order_submit.get(int(order.ref), {})
        return self._resolve_trigger(order, info)

    # ------------------------------------------------- R3 interventions
    def _b0_intervention_next(self, master: pd.Timestamp) -> None:
        mq = self.mq
        if mq["live"] is None:
            return
        sc = mq.get("sleeve_cfg") or {}
        mode = sc.get("exit")
        if mode not in ("W", "T"):
            return
        tick = spec("MNQ")["tick"]
        entry_dt, _dirn, entry_tick, qty, entry_fee = mq["live"]
        entry_px = entry_tick * tick
        close_px = float(self.mnq.close[0]) * tick
        lab = self._label(self.mnq)
        entry_lab = entry_dt.strftime("%H:%M")
        if mode == "W" and lab == "15:45" and entry_lab <= "15:45":
            exit_fee = COMMISSION * self.cfg.commission_mult * qty
            slip = tick * self.cfg.slip_mult * spec("MNQ")["point_value"] * qty
            profit = ((close_px - entry_px) * spec("MNQ")["point_value"] * qty
                      - entry_fee - exit_fee - slip)
            mq["w_profit_est"] = float(profit)
            if profit <= 0:
                mq["w_exit"] = True
        if mode == "T":
            R = mq.get("entry_risk_R")
            if R is None or not np.isfinite(R) or R <= 0:
                return
            if lab > "15:45" or entry_lab >= lab:
                return
            if self.mnq.datetime.date(0) != entry_dt.date():
                return
            peak = mq.get("peak_close")
            peak = close_px if peak is None else max(float(peak), close_px)
            mq["peak_close"] = peak
            if peak >= entry_px + R and close_px <= peak - R:
                mq["t_exit"] = True

    def _b0_intervention_open(self, master: pd.Timestamp) -> None:
        mq = self.mq
        if mq["live"] is None:
            mq["w_exit"] = False; mq["t_exit"] = False
            return
        sc = mq.get("sleeve_cfg") or {}
        mode = sc.get("exit")
        if mode not in ("F", "W", "T"):
            return
        lab = self._label(self.mnq)
        entry_dt = mq["live"][0]
        tick = spec("MNQ")["tick"]
        bar_open = float(self.mnq.open[0]) * tick
        trigger = False
        reason = None
        if mode == "F" and self.mnq.datetime.date(0) == entry_dt.date() and lab == "16:00":
            trigger, reason = True, "F_EXIT"
        elif mode == "W" and mq.get("w_exit") and self.mnq.datetime.date(0) == entry_dt.date() and lab == "16:00":
            trigger, reason = True, "W_EXIT"
        elif mode == "T" and mq.get("t_exit"):
            trigger, reason = True, "T_EXIT"
        if not trigger:
            return
        # hard stop priority: never reverse a position if the bar gapped through the stop
        if bar_open <= float(mq["st"]):
            return
        if mq["prot"] is not None:
            self.cancel(mq["prot"]); mq["prot"] = None
        if not mq["exiting"]:
            mq["exiting"] = True
            qty = abs(int(mq["live"][3]))
            o = self.close(data=self.mnq, kind="MNQ")
            mq["exit_rule"] = reason
            self._register(o, "MNQ", reason, mq["entry_ref"], bar_open, bar_open, qty, lab)
        mq["w_exit"] = False; mq["t_exit"] = False

    def _b0_breakout_next(self, master: pd.Timestamp) -> None:
        mq = self.mq
        if mq["live"] is None or mq.get("partial_done") or mq.get("delay_wait") or not (self.cfg.exit_fail_modules or self.cfg.time_control):
            return
        en = mq["live"][0]
        if pd.Timestamp(master).normalize() != pd.Timestamp(en).normalize():
            return
        lab = self._label(self.mnq)
        if not ("09:45" <= lab <= "15:45"):
            return
        if mq.get("last_count_bar") == master:
            return
        prev = mq.get("last_count_bar")
        # missing adjacent RTH bar: reset and block this decision path (explicit, no silent fill)
        if prev is not None and (pd.Timestamp(master) - pd.Timestamp(prev)) != pd.Timedelta(minutes=15):
            mq["fail_count"] = 0; mq["fail_bar1"] = None; mq["fail_bar2"] = None
            mq["fail_exit"] = False; mq["fail_decision_ts"] = None; mq["exit_rule"] = None
            mq["last_count_bar"] = master
            self.rec.data_issues.append({"arm": "R6", "reason": "MISSING_ADJACENT_BAR",
                                         "prev": str(prev), "now": str(master), "blocked": True})
            self.rec.data_blocked = True
            return
        mq["last_count_bar"] = master
        mq["hold_bars"] = int(mq.get("hold_bars", 0)) + 1
        if mq.get("fail_eligible"):
            L = mq.get("breakout_L")
            if L is not None and np.isfinite(float(L)):
                close = float(self.mnq.close[0]) * spec("MNQ")["tick"]
                # unified precision: L is full precision; close is tick-rounded. Equal/tiny diff resets.
                if close < float(L) - 1e-6:
                    mq["fail_count"] = int(mq.get("fail_count", 0)) + 1
                    if mq["fail_count"] == 1:
                        mq["fail_bar1"] = (lab, close)
                    else:
                        mq["fail_bar2"] = (lab, close)
                else:
                    mq["fail_count"] = 0; mq["fail_bar1"] = None; mq["fail_bar2"] = None
                if mq["fail_count"] >= 2:
                    mq["fail_exit"] = True
                    mq["exit_rule"] = "LFAIL"
                    mq["fail_decision"] = lab
                    mq["fail_decision_ts"] = pd.Timestamp(master)
        if self.cfg.time_control and mq.get("time_eligible", True) and mq["hold_bars"] >= 2 and not mq.get("partial_done"):
            mq["fail_exit"] = True
            mq["exit_rule"] = mq.get("exit_rule") or "TIMECTRL"
            mq["fail_decision"] = lab
            mq["fail_decision_ts"] = pd.Timestamp(master)

    def _b0_breakout_open(self, master: pd.Timestamp) -> None:
        mq = self.mq
        if mq["live"] is None or not (mq.get("fail_exit") or mq.get("delay_pending")):
            return
        lab = self._label(self.mnq)
        tick = spec("MNQ")["tick"]
        bar_open = float(self.mnq.open[0]) * tick
        dts = mq.get("fail_decision_ts")
        _d = (pd.Timestamp(master) - pd.Timestamp(dts)) if dts is not None else None
        if dts is None or not (_d == pd.Timedelta(minutes=15) or (mq.get("delay_pending") and _d == pd.Timedelta(minutes=30))):
            self.rec.data_issues.append({"arm": "R7", "reason": "MISSING_NEXT_BAR",
                                         "decision": str(dts), "now": str(master), "blocked": True})
            self.rec.data_blocked = True
            mq["fail_exit"] = False
            return
        # hard stop priority: gap through stop -> original protection closes all, no partial
        if bar_open <= float(mq["st"]):
            return
        qty = abs(int(mq["live"][3]))
        if mq.get("partial_eligible") and not mq.get("partial_done") and self.cfg.partial_delay_bars > 0:
            if not mq.get("delay_wait"):
                mq["delay_wait"] = True
                mq["delay_pending"] = True
                mq["delay_decision_ts"] = pd.Timestamp(master)
                mq["fail_exit"] = False
                return
            # one extra bar: only same day, at/before 16:00 label, still no stop gap
            if (pd.Timestamp(master).normalize() != pd.Timestamp(mq["delay_decision_ts"]).normalize()
                    or self._label(self.mnq) > "16:00" or pd.Timestamp(master) - pd.Timestamp(mq["delay_decision_ts"]) != pd.Timedelta(minutes=15)):
                mq["delay_wait"] = False
                mq["delay_pending"] = False
                mq["fail_exit"] = False
                return
        if mq.get("partial_eligible") and not mq.get("partial_done"):
            mq["delay_wait"] = False
            mq["delay_pending"] = False
            half = int(qty // 2)
            mq["partial_done"] = True
            mq["fail_exit"] = False
            if half < 1:
                # single lot: no reduction; original protection/exit unchanged
                return
            # half stop was submitted at entry; cancel only the half, remainder stop already active
            if mq.get("prot_half") is not None:
                mq["last_half_protect_ref"] = int(mq["prot_half"].ref)
                self.cancel(mq["prot_half"]); mq["prot_half"] = None
            part_purpose = "HALF_TIME_PARTIAL" if mq.get("exit_rule") == "TIMECTRL" else "HALF_FAIL_PARTIAL"
            o = self.sell(data=self.mnq, size=half, kind="MNQ")
            self._register(o, "MNQ", part_purpose, mq["entry_ref"], bar_open, bar_open, half, lab)
            return
        if mq["prot"] is not None:
            self.cancel(mq["prot"]); mq["prot"] = None
        if mq.get("prot_half") is not None:
            self.cancel(mq["prot_half"]); mq["prot_half"] = None
        if not mq["exiting"]:
            mq["exiting"] = True
            o = self.close(data=self.mnq, kind="MNQ")
            self._register(o, "MNQ", mq.get("exit_rule") or "LFAIL", mq["entry_ref"], bar_open, bar_open, qty, lab)
        mq["fail_exit"] = False

    def _on_b0_fill(self, order: bt.Order, dt) -> None:
        mq = self.mq
        if order.isbuy():
            mq["live"] = (dt, 1, float(order.executed.price), abs(int(order.executed.size)),
                          float(order.executed.comm))
            tick = spec("MNQ")["tick"]
            entry_px = float(order.executed.price) * tick
            mq["entry_risk_R"] = entry_px - float(mq["st"])
            mq["peak_close"] = entry_px
            mq["entry_fill_price"] = entry_px
            mq["hold_bars"] = 0
            mq["fail_count"] = 0
            mq["last_count_bar"] = None
            mq["entry_fee_total"] = float(order.executed.comm)
            mq["entry_qty_total"] = abs(int(order.executed.size))
            return
        if mq["live"] is None:
            self.rec.errors.append({"error": "mnq exit without entry", "dt": str(dt)})
            return
        entry_dt, dirn, entry_px_tick, qty, entry_fee = mq["live"]
        exit_px_tick = float(order.executed.price)
        tick = spec("MNQ")["tick"]
        entry_price, exit_price = entry_px_tick * tick, exit_px_tick * tick
        mult = spec("MNQ")["mult_tick"]
        sold = abs(int(order.executed.size))
        _info = self._order_submit.get(int(order.ref), {})
        _purpose = _info.get("purpose", "")
        is_partial = _purpose in ("HALF_FAIL_PARTIAL", "HALF_TIME_PARTIAL")
        is_split_fill = sold < int(qty)
        if not is_partial:
            sold = abs(int(order.executed.size))
            is_split_fill = sold < int(qty)
        # entry fee allocation proportional to sold quantity
        total_q = int(mq.get("entry_qty_total", 0)) or int(qty)
        # always allocate entry fee pro-rata to the sold leg; independent of TP fill order
        alloc_fee = float(mq.get("entry_fee_total", entry_fee)) * sold / total_q
        net = dirn * (exit_px_tick - entry_px_tick) * mult * sold - alloc_fee - float(order.executed.comm)
        prot_hit = bool((mq["prot"] is not None and order.ref == mq["prot"].ref) or
                        (mq.get("prot_half") is not None and order.ref == mq["prot_half"].ref))
        if is_partial:
            reason = _purpose
        elif prot_hit:
            reason = "STOP"
        elif _purpose in ("F_EXIT", "W_EXIT", "T_EXIT", "LFAIL", "TIMECTRL"):
            reason = _purpose
        elif _purpose == "ABLATION_EXIT":
            reason = "ABLATION_EXIT"
        else:
            reason = "NEXT_0930"
        trigger, bar_open = self._fill_trigger(order)
        exit_label = dt.strftime("%H:%M")
        is_half_stop = bool(prot_hit and mq.get("prot_half") is not None and order.ref == mq["prot_half"].ref)
        is_rest_stop = bool(prot_hit and mq["prot"] is not None and order.ref == mq["prot"].ref)
        if is_partial:
            leg_part = "PARTIAL"
        elif reason == "STOP":
            leg_part = "STOP_HALF" if is_half_stop else ("REMAINDER" if (is_rest_stop and mq.get("partial_done")) else ("STOP_REST" if is_rest_stop else "STOP"))
        elif mq.get("partial_done"):
            leg_part = "REMAINDER"
        else:
            leg_part = "FULL"
        self.rec.trades.append(dict(
            kind="MNQ", arm="B0", instrument="MNQ", signal_dt=mq["signal"],
            signal_physical_dt=mq["signal"],
            entry_dt=entry_dt, entry_physical_dt=entry_dt - pd.Timedelta(minutes=15),
            exit_dt=dt, exit_physical_dt=dt - pd.Timedelta(minutes=15),
            side="LONG", direction="BUY", sleeve=mq["sleeve"], size=sold,
            entry_qty=sold, exit_qty=sold, entry=entry_price, exit=exit_price, stop=mq["st"],
            reason=reason, net=float(net), entry_fee=alloc_fee,
            exit_fee=float(order.executed.comm),
            entry_ref=mq["entry_ref"], exit_ref=int(order.ref),
            protect_ref=(mq.get("last_half_protect_ref") if is_partial else (int(order.ref) if prot_hit else (None if (mq.get("partial_eligible") and not is_split_fill and not mq.get("partial_done")) else mq["protect_ref"]))),
            signal_price=float(mq["signal_price"]),
            signal_price_raw=float(mq["signal_price_raw"]),
            entry_bar_open=float(mq["entry_bar_open"]),
            entry_slip_points=entry_price - float(mq["entry_bar_open"]),
            entry_gap_points=float(mq["entry_bar_open"]) - float(mq["signal_price"]),
            exit_trigger_price=trigger, exit_bar_open=bar_open,
            exit_slip_points=exit_price - trigger,
            exit_gap_ref_price=(float(mq["st"]) if reason == "STOP" else bar_open),
            exit_gap_points=trigger - (float(mq["st"]) if reason == "STOP" else bar_open),
            signal_equity=float(mq.get("signal_equity", np.nan)),
            entry_label=entry_dt.strftime("%H:%M"), entry_open_time=_open_time(entry_dt.strftime("%H:%M")),
            exit_label=exit_label, exit_open_time=_open_time(exit_label),
            exit_trigger_label=exit_label, trigger_seconds_known=False,
            data_incomplete=False, blocked=False, planned_risk_pct=float(mq["planned_risk_pct"]),
            module=mq["sleeve"], orig_qty=int(mq.get("orig_qty", qty)),
            qty_adj=json_dumps(mq.get("qty_adj", {})), state_halved=bool(mq.get("state_halved", False)),
            breakout_L=float(mq["breakout_L"]) if mq.get("breakout_L") is not None and np.isfinite(float(mq["breakout_L"])) else np.nan,
            fail_count=int(mq.get("fail_count", 0)), exit_rule=mq.get("exit_rule"),
            fail_bar1_label=(mq.get("fail_bar1")[0] if mq.get("fail_bar1") else None),
            fail_bar1_close=(float(mq["fail_bar1"][1]) if mq.get("fail_bar1") else np.nan),
            fail_bar2_label=(mq.get("fail_bar2")[0] if mq.get("fail_bar2") else None),
            fail_bar2_close=(float(mq["fail_bar2"][1]) if mq.get("fail_bar2") else np.nan),
            fail_decision=mq.get("fail_decision"),
            leg_part=leg_part,
            entry_risk_R=float(mq["entry_risk_R"]) if mq.get("entry_risk_R") is not None else np.nan,
            init_stop=float(mq["st"]),
            post_entry_risk_pct=np.nan, actual_risk_pct=np.nan, realized_loss_pct=np.nan,
            related_b0_ref=None))
        if is_partial or is_split_fill:
            remaining = int(qty) - sold
            mq["live"] = (entry_dt, 1, entry_px_tick, remaining, float(entry_fee) - alloc_fee)
            mq["entry_fee_total"] = float(mq.get("entry_fee_total", 0.0)) - alloc_fee
            mq["entry_qty_total"] = remaining
            mq["exiting"] = False
            if prot_hit and mq.get("prot_half") is not None and order.ref == mq["prot_half"].ref:
                mq["prot_half"] = None
            # remainder stop (mq["prot"]) stays active
        else:
            mq["live"] = None
            mq["prot"] = None
            mq["prot_half"] = None
            mq["exiting"] = False
            mq["entry_ref"] = mq["protect_ref"] = None

    def _on_leg_fill(self, order: bt.Order, dt) -> None:
        lg = self.lg
        if order.isbuy():
            lg["live"] = (dt, 1, float(order.executed.price), abs(int(order.executed.size)),
                          float(order.executed.comm))
            return
        if lg["live"] is None:
            self.rec.errors.append({"error": "leg exit without entry", "dt": str(dt)})
            return
        entry_dt, dirn, entry_px_tick, qty, entry_fee = lg["live"]
        exit_px_tick = float(order.executed.price)
        s = spec(self.cfg.instrument)
        entry_price, exit_price = entry_px_tick * s["tick"], exit_px_tick * s["tick"]
        net = (exit_px_tick - entry_px_tick) * s["mult_tick"] * qty - entry_fee - float(order.executed.comm)
        reason = "STOP" if (lg["prot"] is not None and order.ref == lg["prot"].ref) else "SCHED_EXIT"
        # REVIEW R1.1a item 1: the entry fill already contains the entry-side
        # slippage, so the post-fill loss estimate adds only the EXIT-side slippage.
        slip_points = s["tick"] * self.cfg.slip_mult
        fee_per_side = s["commission"] * self.cfg.commission_mult
        fees_total = float(entry_fee) + float(order.executed.comm)
        post_risk = (((entry_price - float(lg["st"]) + slip_points) * s["point_value"]) * qty
                     + fees_total) / lg["signal_equity"] \
            if lg["signal_equity"] and np.isfinite(lg["signal_equity"]) else np.nan
        realized_loss = max(0.0, -float(net)) / lg["signal_equity"] \
            if lg["signal_equity"] and np.isfinite(lg["signal_equity"]) else np.nan
        trigger, bar_open = self._fill_trigger(order)
        exit_label = dt.strftime("%H:%M")
        self.rec.trades.append(dict(
            kind="LEG", arm=self.cfg.arm, instrument=self.cfg.instrument, signal_dt=lg["signal"],
            entry_dt=entry_dt, exit_dt=dt, side="LONG", direction="BUY", sleeve=self.cfg.group,
            size=qty, entry_qty=qty, exit_qty=qty, entry=entry_price, exit=exit_price,
            stop=lg["st"], reason=reason, net=float(net), entry_fee=entry_fee,
            exit_fee=float(order.executed.comm),
            signal_equity=float(lg["signal_equity"] or np.nan),
            planned_risk_pct=lg["planned_risk"],
            post_entry_risk_pct=float(post_risk), actual_risk_pct=float(post_risk),
            realized_loss_pct=float(realized_loss), planned_qty=int(lg["planned_qty"]),
            entry_ref=lg["entry_ref"], exit_ref=int(order.ref), protect_ref=lg["protect_ref"],
            signal_price=float(lg["signal_price"]),
            signal_price_raw=float(lg["signal_price_raw"]),
            entry_bar_open=float(lg["entry_bar_open"]),
            entry_slip_points=entry_price - float(lg["entry_bar_open"]),
            entry_gap_points=float(lg["entry_bar_open"]) - float(lg["signal_price"]),
            exit_trigger_price=trigger, exit_bar_open=bar_open,
            exit_slip_points=exit_price - trigger,
            exit_gap_ref_price=(float(lg["st"]) if reason == "STOP" else bar_open),
            exit_gap_points=trigger - (float(lg["st"]) if reason == "STOP" else bar_open),
            entry_label=lg["entry_label"],
            entry_open_time=_open_time(lg["entry_label"]) if lg["entry_label"] else "",
            exit_label=exit_label, exit_open_time=_open_time(exit_label),
            exit_trigger_label=exit_label, trigger_seconds_known=False,
            entry_delay_min=int(lg["delay_min"] or 0),
            data_incomplete=bool(lg["blocked"]), blocked=bool(lg["blocked"]),
            related_b0_ref=lg["related_b0_ref"], exit_day=str(lg["exit_day"])))
        lg["live"] = None
        lg["prot"] = None
        lg["exiting"] = False
        lg["entry_ref"] = lg["protect_ref"] = None

    def _leg_last_bar(self) -> tuple[object, str]:
        if len(self.leg) == 0:
            return None, ""
        return self.leg.datetime.date(0), self._label(self.leg)

    def _terminal_truncated(self, exit_day) -> bool:
        """True when the feed ends before the scheduled intraday exit bar."""
        last_day, last_label = self._leg_last_bar()
        if last_day is None or exit_day is None:
            return True
        if last_day < exit_day:
            return True
        if last_day > exit_day:
            return False
        return _lab_min(last_label) < _lab_min(self.cfg.leg_exit_label)

    def _flag_terminal(self, reason: str, exit_day) -> None:
        last_day, last_label = self._leg_last_bar()
        self.rec.data_issues.append({
            "arm": self.cfg.arm, "day": str(last_day), "exit_day": str(exit_day),
            "reason": reason, "kind": "LEG", "blocked": True,
            "last_bar": f"{last_day} {last_label}"})
        self.rec.data_blocked = True
        self._bump("DATA_INCOMPLETE")

    def stop(self) -> None:
        self.rec.funnel["open_at_end"] = int(self._pos(self.mnq)
                                             + (self._pos(self.leg) if self.leg is not self.mnq else 0))
        self.rec.funnel["armed_unsubmitted"] = int(self.mq["armed"] is not None) + int(self.lg["armed"] is not None)
        # R1.1a item 4: a new-leg position still open when the feed ends before its
        # scheduled exit bar is a DATA_BLOCKED terminal condition (no fabricated fill).
        if self.lg["live"] is not None and self._terminal_truncated(self.lg["exit_day"]):
            self._flag_terminal("TERMINAL_EXIT_MISSING", self.lg["exit_day"])
        if self.lg["armed"] is not None:
            armed = self.lg["armed"]
            if self._terminal_truncated(armed.get("exit_day")):
                self._flag_terminal("TERMINAL_ENTRY_ARMED", armed.get("exit_day"))
        for kind, box, data, iname in (("MNQ", self.mq, self.mnq, "MNQ"),
                                       ("LEG", self.lg, self.leg, self.cfg.instrument)):
            if box["live"] is None:
                continue
            entry_dt, _dirn, entry_tick, qty, fee = box["live"]
            s = spec(iname)
            self.rec.open_positions.append(dict(
                kind=kind, instrument=iname, qty=int(qty), entry_dt=entry_dt,
                entry=float(entry_tick) * s["tick"], entry_tick=float(entry_tick),
                entry_fee=float(fee), last_close_tick=float(data.close[0]),
                last_close=float(data.close[0]) * s["tick"], tick=s["tick"],
                mult_tick=s["mult_tick"], stop=float(box["st"])))


# --------------------------------------------------------------------------- #
# runners
# --------------------------------------------------------------------------- #
def daily_equity(marks: pd.DataFrame) -> pd.Series:
    closes = session_close_naive()
    sel = closes[(closes >= marks.index[0]) & (closes <= marks.index[-1])]
    daily = marks["value"].reindex(pd.DatetimeIndex(sel.to_numpy()))
    if daily.isna().any():
        missing = daily[daily.isna()].index[:5]
        raise RuntimeError(f"missing daily close mark at {list(missing)}")
    daily.index = pd.DatetimeIndex(sel.index)
    anchor = pd.DatetimeIndex(session_close_naive().index)
    anchor = anchor[anchor < daily.index[0]][-1]
    return pd.concat([pd.Series(CASH, index=[anchor]), daily])


MARK_COLUMNS = ["dt", "value", "cash", "mnq_pos", "leg_pos", "mnq_price_raw", "leg_price_raw",
                "mnq_notional", "leg_notional", "mnq_margin", "leg_margin",
                "mnq_stop_risk", "leg_stop_risk", "pending_new_entries", "pending_protection",
                "pending_total", "pending_entry_qty", "pending_entry_notional",
                "pending_entry_margin", "pending_entry_commission", "entry_reserved_margin",
                "available_cash", "available_notional", "strategy_allowed", "gate",
                "record_note"]


def run_case(
    mnq_df: pd.DataFrame,
    leg_df: pd.DataFrame | None,
    cfg: RunCfg,
    *,
    arm: str,
    commission_mult: float = 1.0,
    slip_ticks: float = 1.0,
    margin_mult: float = 1.0,
    name: str = "",
    with_leg: bool = True,
) -> dict[str, Any]:
    cfg.commission_mult = float(commission_mult)
    cfg.slip_mult = float(slip_ticks)
    cfg.margin_mult = float(margin_mult)
    core = new_cerebro(slip_ticks)
    add_data(core, mnq_df, "MNQ", commission_mult, margin_mult)
    if with_leg and leg_df is not None and cfg.instrument != "MNQ":
        add_data(core, leg_df, cfg.instrument, commission_mult, margin_mult)
    core.addstrategy(LabStrategy, cfg=cfg)
    strat: LabStrategy = core.run()[0]  # type: ignore[assignment]
    marks = pd.DataFrame(strat.rec.marks, columns=MARK_COLUMNS).set_index("dt")
    trades = pd.DataFrame(strat.rec.trades)
    for col in ("entry_dt", "exit_dt", "signal_dt"):
        if col in trades.columns:
            trades[col] = pd.to_datetime(trades[col])
    daily = daily_equity(marks)
    return {
        "name": name, "arm": arm, "marks": marks, "trades": trades, "daily": daily,
        "signals": pd.DataFrame(strat.rec.signals), "orders": pd.DataFrame(strat.rec.orders),
        "funnel": strat.rec.funnel, "errors": strat.rec.errors, "cfg": cfg,
        "data_issues": strat.rec.data_issues, "data_blocked": bool(strat.rec.data_blocked),
        "ending_equity": float(daily.iloc[-1]),
        "open_positions": strat.rec.open_positions,
    }
