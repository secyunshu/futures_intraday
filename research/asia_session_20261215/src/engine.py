#!/usr/bin/env python3
"""Backtrader-native single-account multi-market engine for the cross-market study.

One Cerebro / one broker / one $50k USD account.  Data feeds are 15m bars in ET
end-label order, prices in TICKS (like R8); each market gets its own CommInfoBase
(fixed commission, USD-per-tick multiplier, USD initial margin).  Native market
and stop orders, native cash/position/margin/equity; global fixed slippage = 1 tick
(2 ticks in cost stress), clamped by Backtrader at bar extremes (same as R8).

Rules implemented (see PLAN.md):
  * MNQ v1.2 + HALF_FAIL frozen semantics (reproduced from R8; S_MNQ_ONLY check).
  * Asia: same ORB60 + situation-B + EMA50 + SMA200 gate + HALF_FAIL; long only.
  * Single position across all markets.  Asia entries only when flat (MNQ not held),
    at most one Asian trade per night (night_key = ET date of the session's first RTH bar),
    first signal wins; same-timestamp tie-break by pre-registered priority.
  * Primary exit: next NYSE 09:30 ET (09:45 ET label bar open).  A-arm: exit at the
    first bar after the Asian RTH close.
  * HALF_FAIL: ORB only, same session, consecutive RTH closes (bn 0..last_bn-1,
    includes the entry bar, excludes the last RTH bar) < L - 1e-6; at next RTH bar
    open sell floor(orig_qty/2) unless open <= stop (stop priority); 1 lot no reduce.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import backtrader as bt  # type: ignore[import-untyped]
import exchange_calendars as xc  # type: ignore[import-untyped]
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as C  # noqa: E402

ET = "America/New_York"
XNYS = xc.get_calendar("XNYS", start="2018-12-01", end="2027-12-31")
NY_SESSIONS = pd.DatetimeIndex(XNYS.sessions).normalize()
SESSION_CLOSES = pd.Series(
    XNYS.schedule["close"].dt.tz_convert(ET).dt.tz_localize(None).to_numpy(),
    index=pd.DatetimeIndex(XNYS.schedule.index).normalize(),
)

FEED_COLUMNS = ["open", "high", "low", "close", "volume", "lsig", "lstop", "regime", "bn",
                "brkL", "rawclose", "next_rth_ts", "exit_ts", "intraday_exit_ts", "sess_ts",
                "night_ts", "last_bn", "sess"]


def ns(ts) -> int:
    if ts is None or (isinstance(ts, float) and math.isnan(ts)):
        return 0
    try:
        if pd.isna(ts):
            return 0
    except Exception:
        pass
    return int(pd.Timestamp(ts).value)


class MultiFeed(bt.feed.DataBase):
    lines = ("lsig", "lstop", "regime", "bn", "brkL", "rawclose", "next_rth_ts", "exit_ts",
             "intraday_exit_ts", "sess_ts", "night_ts", "last_bn", "sess")
    params = (("dataname", None),)

    def start(self):
        super().start()
        df = self.p.dataname.reset_index()
        df = df.rename(columns={df.columns[0]: "dt"})
        self._it = iter(df[["dt"] + FEED_COLUMNS].itertuples(index=False, name=None))

    def _load(self):
        try:
            row = next(self._it)
        except StopIteration:
            return False
        dt = row[0]
        self.lines.datetime[0] = bt.date2num(pd.Timestamp(dt).to_pydatetime())
        vals = row[1:]
        for i, col in enumerate(FEED_COLUMNS):
            getattr(self.lines, col)[0] = float(vals[i])
        return True


@dataclass
class ArmSpec:
    name: str
    markets: list[str]                  # any of MNQ, MHI, NKD, CN
    asia_intraday: bool = False         # A-arm: Asia exits at first bar after RTH close
    asia_gate_off: bool = False
    mnq_gate_off: bool = False
    half_fail: bool = True              # MNQ/Asia HALF_FAIL enabled (ORB only)
    priority: list[str] = field(default_factory=lambda: list(C.ASIA_PRIORITY))
    commission_mult: float = 1.0
    slip_ticks: float = 1.0
    margin_mult: float = 1.0
    mnq_qty_lock: dict | None = None    # signal_dt -> int qty (frozen R8 sizes)
    hkd_usd: float = C.HKD_USD
    notes: str = ""
    # new study additions
    shock_mode: bool = False
    shock_markets: list[str] = field(default_factory=list)
    requires_mnq_flat: bool = True
    start_date: str | None = None
    end_date: str | None = None
    asia_leverage: float = 1.0
    asia_margin_budget: float = 0.20
    asia_commission_mult: float = 1.0
    asia_margin_mult: float = 1.0
    asia_extra_slip_ticks: float = 0.0
    asia_entry_delay_min: int = 0


class MultiStrategy(bt.Strategy):
    params = (("arm", None), ("close_map", None), ("start_ns", 0), ("end_ns", 0),
              ("shock_schedule", None), ("fx_map", None))

    def __init__(self):
        self.arm: ArmSpec = self.p.arm
        # --- new study: shock schedule / FX / shock state ---
        self.shock_by_signal = {}
        self.shock_by_entry = {}
        self.shock_cur = None
        self.shock_pending = None
        self.shock_date_used = set()
        self.shock_signals = []
        self.shock_notes = []
        self.fx_map = self.p.fx_map or {}
        self._fx_dates = sorted(self.fx_map.keys())
        self._fx_last = 150.0
        if self.arm.shock_mode and self.p.shock_schedule is not None:
            for rec in self.p.shock_schedule.to_dict('records'):
                if not bool(rec.get('signal_ok')): continue
                m = str(rec['market']); sig = pd.Timestamp(rec['signal_end_et']); ent = pd.Timestamp(rec['entry_end_et'])
                rec2 = dict(rec); rec2['signal_end_et'] = sig; rec2['entry_end_et'] = ent
                rec2['exit_end_et'] = pd.Timestamp(rec['exit_end_et']); rec2['wait_end_et'] = pd.Timestamp(rec['wait_end_et'])
                rec2['bj_date'] = str(pd.Timestamp(rec['bj_date']).date())
                self.shock_by_signal[(m, sig)] = rec2
                self.shock_by_entry[(m, ent)] = rec2
        self.comm = {}
        for d in self.datas:
            try: self.comm[d._name] = self.broker.getcommissioninfo(d)
            except Exception: pass
        self.tradable = set(self.arm.markets)
        self.data_by_name = {d._name: d for d in self.datas}
        self.cur: dict | None = None
        self.pending: dict | None = None
        self.pending_partial: dict | None = None
        self.last_trade_sess: dict[str, int] = {}
        self.night_used: set[int] = set()
        self.order_meta: dict[int, dict] = {}
        self.trade_id = 0
        self.cur_trade_id = 0
        self.fills: list[dict] = []
        self.trade_meta: dict[int, dict] = {}
        self.marks: list[tuple[pd.Timestamp, float, int, str]] = []
        self.daily: dict[pd.Timestamp, float] = {}
        self.signal_log: list[dict] = []
        self.notes: list[dict] = []
        self._last_open = None
        self._last_next = None
        self._total_equiv = 0.0
        self._close_ns = set(self.p.close_map.keys())
        self._close_dates = self.p.close_map
        self._pending_entry_blocked = 0
        self.start_ns = int(pd.Timestamp(self.arm.start_date).value) if self.arm.start_date else 0
        self.end_ns = int(pd.Timestamp(self.arm.end_date).value) if self.arm.end_date else 0
        self._fx_now = 150.0

    # ------------------------------------------------------------------ helpers
    def _master(self):
        vals = [(d.datetime.datetime(0), d) for d in self.datas if len(d)]
        cur = max(v[0] for v in vals)
        adv = [d._name for d in self.datas if len(d) and d.datetime.datetime(0) == cur]
        return cur, adv

    def _cur_ns(self, cur) -> int:
        return int(pd.Timestamp(cur).value)

    def _total_pos(self) -> int:
        return int(sum(abs(self.getposition(d).size) for d in self.datas))

    def _flat(self) -> bool:
        return self.cur is None and self._total_pos() == 0 and self.pending is None

    def _log_signal(self, **kw):
        self.signal_log.append(kw)

    def _note(self, **kw):
        self.notes.append(kw)

    def _size(self, market: str, equity: float, raw: float) -> int:
        m = C.MARKETS[market]
        if not all(math.isfinite(v) and v > 0 for v in (equity, raw)):
            return 0
        comm = m["commission"] * self.arm.commission_mult
        margin = m["margin"] * self.arm.margin_mult
        lots = min(math.floor(C.LEVERAGE * equity / (raw * m["point_value"])),
                   math.floor(C.MARGIN_BUDGET * equity / (margin + comm)))
        return max(0, int(lots))

    def _stop_tick(self, market: str, close_tick: float, lstop_tick: float) -> float:
        tick = C.MARKETS[market]["tick"]
        return float(min(lstop_tick, close_tick - 0.5 / tick))

    # ---------------------------------------------------------------- callbacks
    def prenext_open(self):
        self._on_open()

    def nextstart_open(self):
        self._on_open()

    def next_open(self):
        self._on_open()

    def prenext(self):
        self._on_next()

    def nextstart(self):
        self._on_next()

    def next(self):
        self._on_next()

    # ------------------------------------------------------------------ open
    def _on_open(self):
        self._old_on_open()
        self._shock_on_open()

    def _old_on_open(self):
        cur, adv = self._master()
        cur = pd.Timestamp(cur)
        if self._last_open == cur:
            return
        self._last_open = cur
        cur_ns = self._cur_ns(cur)
        cur_dt = cur

        # ---- pending entry (from a signal on a previous bar) ----
        if self.pending is not None:
            p = self.pending
            if cur_ns > p["entry_ts"]:
                self._log_signal(when=cur, market=p["market"], action="SKIP_MISSING_ENTRY_BAR",
                                 session=p.get("session"), sleeve=p.get("sleeve"))
                self.pending = None
            elif cur_ns == p["entry_ts"] and p["market"] in adv and self.cur is None and self._total_pos() == 0:
                self._submit_entry(p, cur)
                self.pending = None

        c = self.cur
        if c is None:
            return
        market = c["market"]
        data = c["data"]
        if market not in adv:
            return
        tick = C.MARKETS[market]["tick"]
        bar_open = float(data.open[0]) * tick
        stop_px = c["stop_tick"] * tick

        # ---- HALF_FAIL partial ----
        pp = self.pending_partial
        if pp is not None and not c.get("exiting") and pp["trade_id"] == c["trade_id"] and cur_ns >= pp["trigger_ts"]:
            self.pending_partial = None
            if cur_ns > pp["trigger_ts"]:
                self._note(when=cur, market=market, note="MISSING_PARTIAL_BAR", trigger_ts=pp["trigger_ts"])
            elif not c.get("partial_done") and c.get("entry_filled"):
                if bar_open <= stop_px:
                    self._note(when=cur, market=market, note="PARTIAL_SKIPPED_GAP_STOP", bar_open=bar_open, stop=stop_px)
                else:
                    half = int(c["orig_qty"] // 2)
                    if half < 1:
                        c["partial_done"] = True
                    else:
                        c["partial_done"] = True
                        hs = c["stops"].get("half")
                        if hs is not None:
                            self.cancel(hs)
                            c["stops"]["half"] = None
                        o = self.sell(data=data, size=half)
                        self.order_meta[o.ref] = {"market": market, "purpose": "HALF_FAIL_PARTIAL",
                                                  "trade_id": c["trade_id"]}
                        self._note(when=cur, market=market, note="HALF_FAIL_PARTIAL_SUBMIT", qty=half,
                                   bar_open=bar_open, stop=stop_px)

        # ---- scheduled / intraday exit ----
        if c.get("entry_filled") and not c.get("exiting"):
            due = False
            reason = None
            if market == "MNQ":
                entry_date = pd.Timestamp(c["entry_sess"]).normalize()
                if (int(data.bn[0]) == 0 and float(data.sess[0]) > 0
                        and cur_dt.normalize() > entry_date):
                    due = True
                    reason = "NEXT_0930"
            elif self.arm.asia_intraday:
                if cur_ns >= c["intraday_exit_ts"] > 0:
                    due = True
                    reason = "INTRADAY_CLOSE"
            else:
                if cur_ns >= c["exit_ts"] + 15 * 60 * 10**9 and c["exit_ts"] > 0:
                    due = True
                    reason = "NEXT_0930"
            if due:
                if bar_open <= stop_px:
                    self._note(when=cur, market=market, note="EXIT_SKIPPED_GAP_STOP", bar_open=bar_open,
                               stop=stop_px, reason=reason)
                else:
                    self._cancel_stops(c)
                    c["exiting"] = True
                    c["exit_reason_planned"] = reason
                    o = self.sell(data=data, size=int(c["open_qty"]))
                    self.order_meta[o.ref] = {"market": market, "purpose": reason,
                                              "trade_id": c["trade_id"]}
                    if reason == "NEXT_0930" and market != "MNQ":
                        exp = c["exit_ts"] + 15 * 60 * 10**9
                        delay = (cur_ns - exp) / 60e9
                        if delay > 0.01:
                            self._note(when=cur, market=market, note="DELAYED_EXIT", delay_min=float(delay),
                                       reason=reason, trade_id=c["trade_id"])

    # ------------------------------------------------------------------ next
    def _on_next(self):
        self._old_on_next()
        cur, adv = self._master()
        self._scan_shock(pd.Timestamp(cur), adv)

    def _old_on_next(self):
        cur, adv = self._master()
        cur = pd.Timestamp(cur)
        if self._last_next == cur:
            return
        self._last_next = cur
        cur_ns = self._cur_ns(cur)

        # ---- marks / daily equity (after broker notifications, at bar close) ----
        val = float(self.broker.getvalue())
        pos = self._total_pos()
        held = self.cur["market"] if self.cur else ""
        self.marks.append((cur, val, pos, held))
        if cur_ns in self._close_ns:
            self.daily[self._close_dates[cur_ns]] = val

        c = self.cur
        # ---- HALF_FAIL evaluation ----
        if c is not None and c.get("entry_filled") and not c.get("partial_done") and not c.get("exiting"):
            market = c["market"]
            if market in adv and c["sleeve"] == "ORB" and self.arm.half_fail:
                data = c["data"]
                bn = int(data.bn[0])
                tick = C.MARKETS[market]["tick"]
                same_sess = (int(data.sess_ts[0]) == c["sess_ts"])
                if same_sess and 0 <= bn <= int(c["last_bn"]) - 1:
                    if c.get("last_fail_bn") is not None and bn != c["last_fail_bn"] + 1:
                        c["fail_count"] = 0
                    c["last_fail_bn"] = bn
                    close_pts = float(data.close[0]) * tick
                    L = float(c["L"])
                    if math.isfinite(L) and L > 0 and close_pts < L - 1e-6:
                        c["fail_count"] = int(c.get("fail_count", 0)) + 1
                        if c["fail_count"] == 1:
                            c["fail_bar1"] = (cur, close_pts)
                        else:
                            c["fail_bar2"] = (cur, close_pts)
                        if c["fail_count"] >= 2:
                            c["fail_decision"] = cur
                            nxt = int(data.next_rth_ts[0])
                            if nxt > 0:
                                self.pending_partial = {"trade_id": c["trade_id"], "trigger_ts": nxt,
                                                        "decision": cur}
                            else:
                                self._note(when=cur, market=market, note="HALF_FAIL_NO_NEXT_BAR")
                    else:
                        c["fail_count"] = 0
                        c["fail_bar1"] = None
                        c["fail_bar2"] = None

        # ---- signal scan when flat; otherwise log blocked candidate signals ----
        if (self.cur is None and self.pending is None and self._total_pos() == 0
                and self.shock_cur is None and self.shock_pending is None):
            self._scan_signals(cur, adv)
        else:
            self._log_blocked_signals(cur, adv)

    def _log_blocked_signals(self, cur: pd.Timestamp, adv: list[str]):
        for name in adv:
            if name not in self.tradable:
                continue
            if self.arm.shock_mode and name != "MNQ":
                continue
            data = self.data_by_name[name]
            if len(data) == 0 or int(data.lsig[0]) <= 0:
                continue
            bn = int(data.bn[0])
            if bn < 0 or int(data.next_rth_ts[0]) <= 0 or float(data.sess[0]) <= 0:
                continue
            action = "SKIP_POSITION_BUSY" if (self.cur is not None or self._total_pos() != 0) else "SKIP_PENDING_ENTRY"
            self._log_signal(when=cur, market=name, sleeve="ORB" if int(data.lsig[0]) == 1 else "B",
                             session=int(data.sess_ts[0]), bn=bn, lsig=int(data.lsig[0]),
                             price_raw=float(data.rawclose[0]), regime=int(data.regime[0]),
                             action=action)

    def _scan_signals(self, cur: pd.Timestamp, adv: list[str]):
        if self.start_ns and self._cur_ns(cur) < self.start_ns:
            return
        cands = []
        for name in adv:
            if name not in self.tradable:
                continue
            if self.arm.shock_mode and name != "MNQ":
                continue
            data = self.data_by_name[name]
            if len(data) == 0:
                continue
            lsig = int(data.lsig[0])
            if lsig <= 0:
                continue
            bn = int(data.bn[0])
            if bn < 0:
                continue
            if float(data.sess[0]) <= 0:
                continue
            if int(data.next_rth_ts[0]) <= 0:
                continue
            regime = int(data.regime[0])
            gate_off = self.arm.asia_gate_off if name != "MNQ" else self.arm.mnq_gate_off
            sess = int(data.sess_ts[0])
            night = int(data.night_ts[0]) if name != "MNQ" else 0
            cands.append({"market": name, "data": data, "lsig": lsig, "bn": bn,
                          "sess": sess, "night": night, "regime": regime,
                          "gate_off": gate_off, "sleeve": "ORB" if lsig == 1 else "B"})
        if not cands:
            return
        if len(cands) > 1:
            pr = {m: i for i, m in enumerate(self.arm.priority)}
            cands.sort(key=lambda x: pr.get(x["market"], 99))
        for x in cands:
            market = x["market"]
            data = x["data"]
            base = dict(when=cur, market=market, sleeve=x["sleeve"], session=x["sess"],
                        bn=x["bn"], lsig=x["lsig"], price_raw=float(data.rawclose[0]),
                        regime=x["regime"])
            if not x["gate_off"] and x["regime"] <= 0:
                self._log_signal(**base, action="SKIP_GATE_DOWN")
                continue
            if self.last_trade_sess.get(market) == x["sess"]:
                self._log_signal(**base, action="SKIP_SESSION_USED")
                continue
            if market != "MNQ" and x["night"] in self.night_used:
                self._log_signal(**base, action="SKIP_NIGHT_USED")
                continue
            equity = float(self.broker.getvalue())
            raw = float(data.rawclose[0])
            qty = self._size(market, equity, raw)
            tick = C.MARKETS[market]["tick"]
            close_tick = float(data.close[0])
            stop_tick = self._stop_tick(market, close_tick, float(data.lstop[0]))
            if not (math.isfinite(stop_tick) and stop_tick > 0):
                self._log_signal(**base, action="SKIP_BAD_STOP")
                continue
            sess_dt = pd.Timestamp(x["sess"])
            if market == "MNQ":
                lock = None
                if self.arm.mnq_qty_lock is not None:
                    lock = self.arm.mnq_qty_lock.get(pd.Timestamp(cur))
                if lock is not None:
                    qty = min(qty, int(lock))
            if qty < 1:
                # consume this market's session signal; for Asia do NOT consume the night
                self.last_trade_sess[market] = x["sess"]
                self._log_signal(**base, action="SKIP_ZERO_QTY", equity=equity, qty=0)
                if market == "MNQ":
                    break
                continue
            # accept: reserve session and (Asia) night
            self.last_trade_sess[market] = x["sess"]
            if market != "MNQ":
                self.night_used.add(x["night"])
            self.trade_id += 1
            tid = self.trade_id
            self.pending = {
                "market": market, "data": data, "sleeve": x["sleeve"], "lsig": x["lsig"],
                "qty": int(qty), "orig_qty": int(qty),
                "stop_tick": stop_tick, "L": float(data.brkL[0]),
                "signal_dt": cur, "signal_equity": equity, "signal_raw": raw,
                "signal_close_pts": close_tick * tick, "signal_bn": x["bn"],
                "sess": x["sess"], "sess_ts": x["sess"], "night": x["night"],
                "entry_ts": int(data.next_rth_ts[0]),
                "exit_ts": int(data.exit_ts[0]),
                "intraday_exit_ts": int(data.intraday_exit_ts[0]),
                "last_bn": int(data.last_bn[0]), "trade_id": tid,
            }
            self.trade_meta[tid] = {"trade_id": tid, "market": market, "sleeve": x["sleeve"],
                                    "signal_dt": cur, "signal_equity": equity, "signal_raw": raw,
                                    "stop_tick": stop_tick, "L": float(data.brkL[0]),
                                    "sess": x["sess"], "orig_qty": int(qty), "entry_bn": int(x["bn"] + 1),
                                    "signal_bn": x["bn"]}
            self._log_signal(**base, action="ARMED", equity=equity, qty=int(qty),
                             stop_points=stop_tick * tick)
            break

    # ------------------------------------------------------------- submission
    def _submit_entry(self, p: dict, cur: pd.Timestamp):
        market = p["market"]
        data = p["data"]
        c = dict(p)
        c.update({
            "entry_filled": False, "entry_price": None, "entry_comm": 0.0,
            "entry_dt": None, "open_qty": 0, "partial_done": False, "fail_count": 0,
            "fail_bar1": None, "fail_bar2": None, "fail_decision": None, "last_fail_bn": None,
            "exiting": False, "stops": {}, "entry_ref": None, "entry_sess": p["sess_ts"],
            "entry_bn": int(data.bn[0]),
        })
        self.cur = c
        self.cur_trade_id = p["trade_id"]
        o = self.buy(data=data, size=int(p["qty"]))
        c["entry_ref"] = int(o.ref)
        self.order_meta[o.ref] = {"market": market, "purpose": "ENTRY", "trade_id": p["trade_id"]}
        qty = int(p["qty"])
        stop_tick = float(p["stop_tick"])
        if p["sleeve"] == "ORB" and self.arm.half_fail and qty >= 2:
            half = qty // 2
            rest = qty - half
            h = self.sell(data=data, size=half, price=stop_tick, exectype=bt.Order.Stop)
            self.order_meta[h.ref] = {"market": market, "purpose": "HALF_STOP", "trade_id": p["trade_id"]}
            r = self.sell(data=data, size=rest, price=stop_tick, exectype=bt.Order.Stop)
            self.order_meta[r.ref] = {"market": market, "purpose": "REST_STOP", "trade_id": p["trade_id"]}
            c["stops"] = {"half": h, "rest": r}
        else:
            s = self.sell(data=data, size=qty, price=stop_tick, exectype=bt.Order.Stop)
            self.order_meta[s.ref] = {"market": market, "purpose": "STOP", "trade_id": p["trade_id"]}
            c["stops"] = {"rest": s}
        self._note(when=cur, market=market, note="ENTRY_SUBMIT", qty=qty, stop=stop_tick,
                   sleeve=p["sleeve"], trade_id=p["trade_id"])

    def _cancel_stops(self, c: dict):
        for k, o in list(c.get("stops", {}).items()):
            if o is not None:
                try:
                    self.cancel(o)
                except Exception:
                    pass
                c["stops"][k] = None


    # ------------------------------------------------------------ shock (Asia first-hour)
    def _fx_at(self, cur: pd.Timestamp) -> float:
        if not self._fx_dates:
            return self._fx_last
        d = pd.Timestamp(cur).normalize()
        # last PIT USDJPY date <= ET date; keeps previous value when no new date
        import bisect
        i = bisect.bisect_right(self._fx_dates, d) - 1
        if i >= 0:
            self._fx_last = float(self.fx_map[self._fx_dates[i]])
        return self._fx_last

    def _set_fx(self, cur: pd.Timestamp):
        self._fx_now = self._fx_at(cur)
        if 'OSE' in self.comm:
            c = self.comm['OSE']
            # OSE feed prices are ticks=5 points; 1 tick=500 JPY; USD/tick=500/fx
            c.p.mult = 500.0 / self._fx_now
            c.p.margin = 330000.0 / self._fx_now

    def _mnq_flat(self) -> bool:
        return (self.cur is None and self.pending is None and self.pending_partial is None
                and self._total_pos() == 0)

    def _asia_flat(self) -> bool:
        if self.arm.requires_mnq_flat and not self._mnq_flat():
            return False
        return (self.shock_cur is None and self.shock_pending is None
                and self.cur is None and self.pending is None and self.pending_partial is None
                and self._total_pos() == 0)

    def _shock_qty(self, rec: dict, equity: float, fx: float) -> int:
        m = C.MARKETS[rec['market']]
        price = float(rec['wait_close'])
        if not (math.isfinite(equity) and equity > 0 and math.isfinite(price) and price > 0):
            return 0
        if rec['market'] == 'OSE':
            pv = 100.0 / fx; margin = 330000.0 / fx
        elif rec['market'] == 'MHI':
            pv = 10.0 / C.HKD_USD; margin = 23820.0 / C.HKD_USD
        else:
            pv = 1.0; margin = 1000.0
        comm = m['commission'] * self.arm.asia_commission_mult
        margin *= self.arm.asia_margin_mult
        notional = price * pv
        lots = min(math.floor(self.arm.asia_leverage * equity / notional),
                   math.floor(self.arm.asia_margin_budget * equity / (margin + comm)))
        return max(0, int(lots))

    def _scan_shock(self, cur: pd.Timestamp, adv: list[str]):
        if not self.arm.shock_mode:
            return
        if self.start_ns and self._cur_ns(cur) < self.start_ns:
            return
        # candidates only when this timestamp is a signal end for the market
        cands = []
        for m in self.arm.shock_markets:
            rec = self.shock_by_signal.get((m, cur))
            if rec is None:
                continue
            base = dict(when=cur, market=m, sleeve='SHOCK', session=rec['bj_date'], price_raw=float(rec['wait_close']) if np.isfinite(float(rec['wait_close'])) else float('nan'))
            if not bool(rec.get('entry_available')):
                self.shock_signals.append({**base, 'action': 'SHOCK_SKIP_NO_ENTRY_BAR', 'r': rec.get('r'), 'q': rec.get('q')})
                continue
            if rec['bj_date'] in self.shock_date_used:
                self.shock_signals.append({**base, 'action': 'SHOCK_SKIP_DATE_USED', 'r': rec.get('r'), 'q': rec.get('q')})
                continue
            if not self._asia_flat():
                self.shock_signals.append({**base, 'action': 'SHOCK_SKIP_POSITION_BUSY', 'r': rec.get('r'), 'q': rec.get('q')})
                continue
            cands.append(rec)
        if not cands:
            return
        if len(cands) > 1:
            # MHI/CN simultaneous: choose larger |r|/q; exact tie MHI (priority list)
            pr = {m: i for i, m in enumerate(self.arm.priority)}
            cands.sort(key=lambda x: (-float(x.get('absr_over_q', 0.0)), pr.get(x['market'], 99)))
            for other in cands[1:]:
                self.shock_signals.append({'when': cur, 'market': other['market'], 'sleeve': 'SHOCK',
                                           'session': other['bj_date'], 'action': 'SHOCK_SKIP_SIMULTANEOUS',
                                           'r': other.get('r'), 'q': other.get('q')})
            cands = cands[:1]
        rec = cands[0]
        ent = pd.Timestamp(rec['entry_end_et'])
        if self.arm.asia_entry_delay_min:
            ent = ent + pd.Timedelta(minutes=int(self.arm.asia_entry_delay_min))
        if ent <= cur:
            self.shock_signals.append({'when': cur, 'market': rec['market'], 'sleeve': 'SHOCK',
                                       'session': rec['bj_date'], 'action': 'SHOCK_SKIP_BAD_ENTRY', 'r': rec.get('r'), 'q': rec.get('q')})
            return
        self.shock_pending = dict(rec); self.shock_pending['entry_end_et'] = ent
        self.shock_signals.append({'when': cur, 'market': rec['market'], 'sleeve': 'SHOCK',
                                   'session': rec['bj_date'], 'action': 'SHOCK_ARMED',
                                   'r': rec.get('r'), 'q': rec.get('q'), 'side': int(rec['side']),
                                   'entry_end_et': ent, 'exit_end_et': rec['exit_end_et']})

    def _shock_on_open(self):
        if not self.arm.shock_mode:
            return
        cur, adv = self._master(); cur = pd.Timestamp(cur); cur_ns = self._cur_ns(cur)
        self._set_fx(cur)
        # pending shock entry
        p = self.shock_pending
        if p is not None:
            if cur_ns > self._cur_ns(p['entry_end_et']):
                self.shock_notes.append({'when': cur, 'market': p['market'], 'note': 'SHOCK_MISSING_ENTRY_BAR'})
                self.shock_pending = None; p = None
            elif cur_ns == self._cur_ns(p['entry_end_et']):
                if (self.arm.requires_mnq_flat and not self._mnq_flat()) or self.shock_cur is not None:
                    self.shock_signals.append({'when': cur, 'market': p['market'], 'sleeve': 'SHOCK',
                                               'session': p['bj_date'], 'action': 'SHOCK_SKIP_POSITION_BUSY_ENTRY'})
                    self.shock_pending = None; p = None
                elif p['market'] not in adv:
                    # wait for the entry bar of that market; if later, it becomes missing
                    pass
                else:
                    data = self.data_by_name[p['market']]
                    if (not (float(data.volume[0]) > 0)) or (not bool(p.get('entry_available', False))):
                        self.shock_signals.append({'when': cur, 'market': p['market'], 'sleeve': 'SHOCK',
                                                   'session': p['bj_date'], 'action': 'SHOCK_SKIP_ZERO_VOLUME_ENTRY',
                                                   'r': p.get('r'), 'q': p.get('q')})
                        self.shock_pending = None; p = None
                    else:
                        equity = float(self.broker.getvalue()); fx = self._fx_now
                        qty = self._shock_qty(p, equity, fx)
                        if qty < 1:
                            self.shock_signals.append({'when': cur, 'market': p['market'], 'sleeve': 'SHOCK',
                                                       'session': p['bj_date'], 'action': 'SHOCK_SKIP_ZERO_QTY',
                                                       'equity': equity, 'r': p.get('r'), 'q': p.get('q')})
                            self.shock_pending = None; p = None
                        else:
                            self._submit_shock_entry(p, cur, qty)
                            self.shock_pending = None; p = None
        # active shock exit
        c = self.shock_cur
        if c is not None and not c.get('exiting'):
            if cur_ns >= self._cur_ns(c['exit_end_et']):
                if c['market'] not in adv:
                    self.shock_notes.append({'when': cur, 'market': c['market'], 'note': 'SHOCK_EXIT_WAITING_BAR'})
                else:
                    data = self.data_by_name[c['market']]
                    if not (float(data.volume[0]) > 0):
                        self.shock_notes.append({'when': cur, 'market': c['market'], 'note': 'SHOCK_EXIT_ZERO_VOLUME_WAIT',
                                                 'delay_min': float((cur_ns - self._cur_ns(c['exit_end_et'])) / 60e9)})
                        return
                    if cur_ns > self._cur_ns(c['exit_end_et']):
                        self.shock_notes.append({'when': cur, 'market': c['market'], 'note': 'SHOCK_DELAYED_EXIT',
                                                 'delay_min': float((cur_ns - self._cur_ns(c['exit_end_et'])) / 60e9)})
                    c['exiting'] = True
                    o = (self.sell(data=data, size=int(c['open_qty'])) if int(c['side']) > 0
                         else self.buy(data=data, size=int(c['open_qty'])))
                    self.order_meta[o.ref] = {'market': c['market'], 'purpose': 'SHOCK_EXIT', 'trade_id': c['trade_id']}
                    self.shock_notes.append({'when': cur, 'market': c['market'], 'note': 'SHOCK_EXIT_SUBMIT',
                                             'qty': int(c['open_qty']), 'trade_id': c['trade_id']})

    def _submit_shock_entry(self, p: dict, cur: pd.Timestamp, qty: int):
        market = p['market']; data = self.data_by_name[market]
        self.trade_id += 1; tid = self.trade_id
        c = dict(p); c.update({'entry_filled': False, 'entry_price': None, 'entry_comm': 0.0,
                               'entry_dt': None, 'open_qty': 0, 'exiting': False, 'trade_id': tid,
                               'entry_ref': None, 'entry_equity': float(self.broker.getvalue()),
                               'entry_fx': self._fx_now})
        self.shock_cur = c
        o = (self.buy(data=data, size=int(qty)) if int(c['side']) > 0 else self.sell(data=data, size=int(qty)))
        c['entry_ref'] = int(o.ref)
        self.order_meta[o.ref] = {'market': market, 'purpose': 'SHOCK_ENTRY', 'trade_id': tid}
        self.shock_notes.append({'when': cur, 'market': market, 'note': 'SHOCK_ENTRY_SUBMIT', 'qty': int(qty),
                                 'trade_id': tid, 'side': int(c['side']), 'entry_fx': c['entry_fx'],
                                 'entry_equity': c['entry_equity'], 'wait_close': c.get('wait_close'),
                                 'planned_commission': C.MARKETS[market]['commission'] * self.arm.asia_commission_mult})

    def _add_extra_slip(self, market: str, qty: int, cur: pd.Timestamp):
        if not self.arm.asia_extra_slip_ticks or market == 'MNQ':
            return
        m = C.MARKETS[market]; tick = m['tick']
        if market == 'OSE':
            pv = 100.0 / self._fx_now
        elif market == 'MHI':
            pv = 10.0 / C.HKD_USD
        else:
            pv = 1.0
        cost = float(self.arm.asia_extra_slip_ticks) * tick * pv * qty
        self.broker.add_cash(-cost)
        self.fills[-1]['extra_slip_usd'] = cost

    # ---------------------------------------------------------------- notify
    def notify_order(self, order: bt.Order):
        ref = int(order.ref)
        meta = self.order_meta.get(ref, {})
        if order.status in (order.Margin, order.Rejected):
            self._note(when=bt.num2date(order.created.dt), market=meta.get("market"),
                       note="ORDER_REJECTED", purpose=meta.get("purpose"), status=str(order.status))
            if meta.get("purpose") == "ENTRY" and self.cur is not None and self.cur["trade_id"] == meta.get("trade_id"):
                self._cancel_stops(self.cur)
                self.cur = None
            if meta.get("purpose") in ("SHOCK_ENTRY", "SHOCK_EXIT"):
                self.shock_notes.append({'when': bt.num2date(order.created.dt), 'market': meta.get('market'),
                                         'note': 'SHOCK_ORDER_REJECTED', 'purpose': meta.get('purpose'),
                                         'status': str(order.status)})
                if meta.get("purpose") == "SHOCK_ENTRY" and self.shock_cur is not None and self.shock_cur.get('trade_id') == meta.get('trade_id'):
                    self.shock_cur = None
                if meta.get("purpose") == "SHOCK_EXIT" and self.shock_cur is not None and self.shock_cur.get('trade_id') == meta.get('trade_id'):
                    self.shock_cur['exiting'] = False
            return
        if order.status != order.Completed:
            return
        dt = pd.Timestamp(bt.num2date(order.executed.dt))
        market = meta.get("market")
        purpose = meta.get("purpose", "")
        tid = meta.get("trade_id")
        price = float(order.executed.price)
        size = abs(int(order.executed.size))
        comm = float(order.executed.comm)
        tick = C.MARKETS[market]["tick"]
        self.fills.append({"trade_id": tid, "market": market, "purpose": purpose,
                           "dt": dt.strftime("%Y-%m-%d %H:%M:%S"), "price_tick": price,
                           "price_points": price * tick, "qty": size, "comm": comm,
                           "side": "BUY" if order.isbuy() else "SELL"})
        if purpose in ("SHOCK_ENTRY", "SHOCK_EXIT"):
            sc = self.shock_cur
            # Native Backtrader slippage is clamped at bar high/low (R8 convention); the new
            # plan requires adverse slippage on ALL Asia fills.  Make the effective fill price
            # open +/- 1 tick and post the cash difference to the native broker account.
            tick = C.MARKETS[market]['tick']
            actual_pts = price * tick
            open_pts = float(order.data.open[0]) * tick
            desired_pts = open_pts + (tick if order.isbuy() else -tick)
            mult_tick = float(self.comm[market].p.mult) if market in self.comm else 0.0
            mult_pt = mult_tick / tick
            adj = (actual_pts - desired_pts) * size * mult_pt * (1.0 if order.isbuy() else -1.0)
            if abs(adj) > 1e-12:
                self.broker.add_cash(adj)
            self.fills[-1]['native_price_points'] = actual_pts
            self.fills[-1]['price_points'] = desired_pts
            self.fills[-1]['slip_adjust_usd'] = adj
            self._add_extra_slip(market, size, dt)
            if purpose == "SHOCK_ENTRY":
                if sc is not None and sc.get('trade_id') == tid:
                    sc['entry_filled'] = True; sc['entry_price'] = price; sc['entry_comm'] = comm
                    sc['entry_dt'] = dt; sc['open_qty'] = size; sc['entry_bar_dt'] = dt
                    self.shock_date_used.add(str(sc['bj_date']))
                    if market == 'OSE':
                        pv = 100.0 / float(self._fx_now); margin = 330000.0 / float(self._fx_now)
                    elif market == 'MHI':
                        pv = 10.0 / C.HKD_USD; margin = 23820.0 / C.HKD_USD
                    else:
                        pv = 1.0; margin = 1000.0
                    margin *= self.arm.asia_margin_mult
                    eq = float(sc.get('entry_equity', 0.0)); q = int(size)
                    notional = float(desired_pts) * pv * q
                    m_usd = margin * q
                    comm_per_lot = C.MARKETS[market]['commission'] * self.arm.asia_commission_mult
                    cap_margin = m_usd + comm_per_lot * q
                    self.fills[-1].update({
                        'entry_equity': eq, 'entry_fx': float(self._fx_now),
                        'entry_planned_price': float(sc.get('wait_close', float('nan'))),
                        'entry_notional_usd': notional, 'entry_margin_usd': m_usd,
                        'entry_commission': float(comm),
                        'entry_notional_pct': (notional / eq * 100.0) if eq > 0 else float('nan'),
                        'entry_margin_pct': (cap_margin / eq * 100.0) if eq > 0 else float('nan'),
                        'entry_notional_dev_pp': (notional / eq * 100.0 - 100.0) if eq > 0 else float('nan'),
                        'entry_margin_dev_pp': (cap_margin / eq * 100.0 - 20.0) if eq > 0 else float('nan'),
                        'entry_qty': q,
                    })
            else:
                if sc is not None and sc.get('trade_id') == tid:
                    sc['open_qty'] = int(sc.get('open_qty', 0)) - size
                    if sc['open_qty'] <= 0:
                        self.shock_cur = None
            return
        c = self.cur
        if purpose == "ENTRY":
            if c is not None and c["trade_id"] == tid:
                c["entry_filled"] = True
                c["entry_price"] = price
                c["entry_comm"] = comm
                c["entry_dt"] = dt
                c["open_qty"] = size
                c["entry_bn"] = int(c["data"].bn[0])
            return
        if c is not None and c["trade_id"] == tid:
            c["open_qty"] = int(c["open_qty"]) - size
            if c["open_qty"] <= 0:
                # closed: clear remaining stops if any and detach
                self._cancel_stops(c)
                self.cur = None
                self.pending_partial = None

    # ---------------------------------------------------------------- results
    def result(self) -> dict:
        # daily equity series with per-arm anchor/window
        start = pd.Timestamp(self.arm.start_date or C.START_ET).normalize()
        end = pd.Timestamp(self.arm.end_date or C.END_ET).normalize()
        anchor = NY_SESSIONS[NY_SESSIONS < start][-1]
        daily = pd.Series(self.daily).sort_index()
        daily = daily[(daily.index >= start) & (daily.index <= end)]
        all_sess = NY_SESSIONS[(NY_SESSIONS >= start) & (NY_SESSIONS <= end)]
        missing = [str(d.date()) for d in all_sess if d not in daily.index]
        daily = daily.reindex(all_sess)
        daily_anchor = pd.concat([pd.Series([C.CASH], index=[anchor]), daily])
        marks = pd.DataFrame(self.marks, columns=["dt", "value", "pos", "held"])
        return {"daily": daily_anchor, "marks": marks, "fills": pd.DataFrame(self.fills),
                "signals": pd.DataFrame(self.signal_log), "notes": pd.DataFrame(self.notes),
                "shock_signals": pd.DataFrame(self.shock_signals), "shock_notes": pd.DataFrame(self.shock_notes),
                "trade_meta": self.trade_meta, "missing_daily": missing}


# ---------------------------------------------------------------------- metrics
def account_metrics(daily: pd.Series, anchor: bool = True) -> dict:
    e = daily.dropna().astype(float)
    if len(e) < 2:
        return {"days": int(len(e))}
    days = (e.index[-1] - e.index[0]).days
    cagr = ((e.iloc[-1] / C.CASH) ** (365.25 / days) - 1) * 100 if days > 0 else np.nan
    dd = float((e / e.cummax() - 1).min() * 100)
    ret = e.pct_change().dropna()
    sharpe = float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else np.nan
    return {"days": int(len(e)), "start": str(e.index[0].date()), "end": str(e.index[-1].date()),
            "ending_equity": float(e.iloc[-1]), "cagr_pct": float(cagr), "max_dd_pct": dd,
            "sharpe": float(sharpe)}


def yearly_metrics(daily: pd.Series, marks: pd.DataFrame | None = None) -> pd.DataFrame:
    """Same convention as R8 r8_analysis: annual anchor = prior year's last equity.
    2020 includes the 2020-04-24 anchor (days=175: anchor + 174 sessions? see note)."""
    e = daily.dropna().astype(float)
    rows = []
    for y, g in e.groupby(e.index.year):
        if len(g) < 2:
            rows.append({"year": int(y), "days": int(len(g))})
            continue
        prior = e[e.index < g.index[0]]
        anchor = float(prior.iloc[-1]) if len(prior) else C.CASH
        block = pd.concat([pd.Series([anchor]), g.reset_index(drop=True)])
        ret = block.pct_change().dropna()
        row = {"year": int(y), "days": int(len(g)),
               "return_pct": float((g.iloc[-1] / anchor - 1) * 100),
               "dd_pct": float((block / block.cummax() - 1).min() * 100),
               "sharpe": float(ret.mean() / ret.std() * np.sqrt(252)) if ret.std() > 0 else np.nan,
               "ending_equity": float(g.iloc[-1]), "anchor": anchor}
        if marks is not None and len(marks):
            mm = marks[(marks["dt"] >= pd.Timestamp(f"{y}-01-01")) & (marks["dt"] <= pd.Timestamp(f"{y}-12-31 23:59:59"))]
            if len(mm):
                v = pd.concat([pd.Series([anchor]), mm["value"].reset_index(drop=True)])
                row["dd_15m_pct"] = float((v / v.cummax() - 1).min() * 100)
        rows.append(row)
    return pd.DataFrame(rows)


def run_arm(spec: ArmSpec, feeds: dict[str, pd.DataFrame], shock_schedule=None, fx_map=None) -> dict:
    cerebro = bt.Cerebro(stdstats=False, cheat_on_open=True)
    cerebro.broker.setcash(C.CASH)
    cerebro.broker.set_slippage_fixed(spec.slip_ticks)
    # all markets are added as feeds (clock/timeline + daily marks); only spec.markets are traded
    for market in ["MNQ", "MHI", "CN", "OSE"]:
        if market not in feeds:
            continue
        m = C.MARKETS[market]
        comm_mult = spec.commission_mult if market == "MNQ" else spec.asia_commission_mult
        margin_mult = spec.margin_mult if market == "MNQ" else spec.asia_margin_mult
        cinfo = bt.CommInfoBase(
            commission=m["commission"] * comm_mult,
            mult=m["point_value"] * m["tick"],
            margin=m["margin"] * margin_mult,
            commtype=bt.CommInfoBase.COMM_FIXED,
        )
        cerebro.adddata(MultiFeed(dataname=feeds[market]), name=market)
        cerebro.broker.addcommissioninfo(cinfo, name=market)
    close_map = {int(pd.Timestamp(ts).value): pd.Timestamp(d).normalize()
                 for d, ts in SESSION_CLOSES.items()
                 if pd.Timestamp("2020-04-20") <= pd.Timestamp(d) <= pd.Timestamp(C.END_ET)}
    cerebro.addstrategy(MultiStrategy, arm=spec, close_map=close_map,
                        shock_schedule=shock_schedule, fx_map=fx_map)
    strat = cerebro.run()[0]
    res = strat.result()
    res["arm"] = spec.name
    res["spec"] = spec
    return res
