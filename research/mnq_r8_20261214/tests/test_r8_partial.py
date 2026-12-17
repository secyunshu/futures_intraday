from __future__ import annotations
import pandas as pd, pytest
import helpers as H, common, lab_engine


def _feed(day, closes, stop=95.0, next_day=True):
    labels = H.all_labels("09:45", "16:00")
    bars = H.make_bars([day] + ([str((pd.Timestamp(day) + pd.Timedelta(days=1)).date())] if next_day else []),
                       labels, lambda d, l: closes.get((d, l), closes.get(l, 100.0)), spread=0.5)
    reg = pd.Series(1.0, index=bars.index)
    return H.mnq_feed(bars, lsig=pd.Series({common.label(day, "10:00"): 1}),
                      lstop=pd.Series({common.label(day, "10:00"): stop}), regime=reg)


def _cfg(levels, partial=True, time=False, fail=("ORB",)):
    return lab_engine.RunCfg(mode="b0", arm="B0", instrument="MNQ", group="A", leg_exit_label="16:00",
                             allow_b0=True, breakout_levels=levels,
                             exit_fail_modules=frozenset(fail),
                             time_control=time, time_control_modules=frozenset({"ORB"}),
                             partial_modules=frozenset({"ORB"}) if partial else frozenset())


def test_half_fail_reduces_half_and_keeps_rest_protected_to_next_open():
    day = "2021-01-04"; nxt = "2021-01-05"
    feed = _feed(day, {"10:00": 103, "10:15": 100, "10:30": 99, "10:45": 99, "11:00": 99,
                       (nxt, "09:45"): 102})
    res = lab_engine.run_case(feed, None, _cfg({common.label(day, "10:00"): 101}), arm="B0", with_leg=False)
    t = res["trades"]
    part = t[t.reason == "HALF_FAIL_PARTIAL"].iloc[0]
    rem = t[t.leg_part == "REMAINDER"].iloc[0]
    assert int(part["size"]) == int(t[t.leg_part == "FULL"].shape[0]) if False else int(part["size"]) >= 1
    assert part["exit_label"] == "10:45" and rem["reason"] == "NEXT_0930"
    assert int(part["size"]) + int(rem["size"]) == int(rem["orig_qty"])
    assert int(part["size"]) == int(rem["orig_qty"]) // 2


def test_single_lot_not_reduced():
    day = "2021-01-04"; nxt = "2021-01-05"
    # high price -> 1 lot; no partial, remainder exits original next open
    feed = _feed(day, {"10:00": 45003, "10:15": 45000, "10:30": 44999, "10:45": 44999, "11:00": 44999,
                       (nxt, "09:45"): 45002}, stop=44500)
    res = lab_engine.run_case(feed, None, _cfg({common.label(day, "10:00"): 45001}), arm="B0", with_leg=False)
    t = res["trades"]
    assert len(t) == 1 and int(t.iloc[0]["size"]) == 1
    assert t.iloc[0]["reason"] != "HALF_FAIL_PARTIAL"


def test_partial_and_remainder_same_bar_stop():
    day = "2021-01-04"; nxt = "2021-01-05"
    bars = H.make_bars([day, nxt], H.all_labels("09:45", "16:00"),
                       lambda d, l: {"10:00": 103, "10:15": 100, "10:30": 99, "10:45": 90, "11:00": 90,
                                     "16:00": 90}.get(l, 100.0), spread=0.0)
    # low of 10:45 = min(open 99, close 90)-0.5 = 89.5 <= stop 95
    bars.loc[common.label(day, "10:45"), "low"] = 89.0
    reg = pd.Series(1.0, index=bars.index)
    feed = H.mnq_feed(bars, lsig=pd.Series({common.label(day, "10:00"): 1}),
                      lstop=pd.Series({common.label(day, "10:00"): 95}), regime=reg)
    res = lab_engine.run_case(feed, None, _cfg({common.label(day, "10:00"): 101}), arm="B0", with_leg=False)
    t = res["trades"]
    assert (t.reason == "HALF_FAIL_PARTIAL").sum() == 1
    assert (t.reason == "STOP").sum() >= 1
    assert int(t[t.reason == "HALF_FAIL_PARTIAL"]["size"].sum()) + int(t[t.reason == "STOP"]["size"].sum()) == int(t.iloc[0]["orig_qty"])


def test_odd_lot_reduces_floor_and_keeps_ceil():
    day = "2021-01-04"; nxt = "2021-01-05"
    feed = _feed(day, {"10:00": 29003, "10:15": 29000, "10:30": 28999, "10:45": 28998, "11:00": 28998,
                       (nxt, "09:45"): 29001}, stop=28500)
    res = lab_engine.run_case(feed, None, _cfg({common.label(day, "10:00"): 29001}), arm="B0", with_leg=False)
    t = res["trades"]
    part = t[t.reason == "HALF_FAIL_PARTIAL"].iloc[0]
    rem = t[~t.reason.isin(["HALF_FAIL_PARTIAL"])].iloc[0]
    assert int(part["orig_qty"]) % 2 == 1
    assert int(part["size"]) == int(part["orig_qty"]) // 2
    assert int(part["size"]) + int(rem["size"]) == int(part["orig_qty"])


def test_half_day_end_without_next_bar_blocks_no_partial():
    day = "2021-01-04"; nxt = "2021-01-05"
    labels = [l for l in H.all_labels("09:45", "16:00") if l <= "12:45"] + ["16:00"]
    bars = H.make_bars([day, nxt], labels, lambda d, l: {"12:15": 103, "12:30": 100, "12:45": 99}.get(l, 100.0), spread=0.5)
    reg = pd.Series(1.0, index=bars.index)
    feed = H.mnq_feed(bars, lsig=pd.Series({common.label(day, "12:15"): 1}),
                      lstop=pd.Series({common.label(day, "12:15"): 95}), regime=reg)
    res = lab_engine.run_case(feed, None, _cfg({common.label(day, "12:15"): 101}), arm="B0", with_leg=False)
    assert (res["trades"].reason == "HALF_FAIL_PARTIAL").sum() == 0


def test_gap_through_stop_no_partial():
    day = "2021-01-04"; nxt = "2021-01-05"
    feed = _feed(day, {"10:00": 103, "10:15": 100, "10:30": 90, "10:45": 90, "11:00": 90}, stop=95)
    res = lab_engine.run_case(feed, None, _cfg({common.label(day, "10:00"): 101}), arm="B0", with_leg=False)
    assert (res["trades"].reason == "HALF_FAIL_PARTIAL").sum() == 0
    assert (res["trades"].reason == "STOP").sum() >= 1


def test_only_one_partial_and_no_reentry():
    day = "2021-01-04"; nxt = "2021-01-05"
    feed = _feed(day, {"10:00": 103, "10:15": 100, "10:30": 99, "10:45": 98, "11:00": 97, "11:15": 96,
                       (nxt, "09:45"): 102})
    res = lab_engine.run_case(feed, None, _cfg({common.label(day, "10:00"): 101}), arm="B0", with_leg=False)
    t = res["trades"]
    assert (t.reason == "HALF_FAIL_PARTIAL").sum() == 1
    assert t.signal_dt.nunique() == 1


def _cfgq(levels, **kw):
    c = _cfg(levels)
    for k, v in kw.items(): setattr(c, k, v)
    return c


def test_cap3_limits_qty_and_half_floor():
    day = "2021-01-04"; nxt = "2021-01-05"
    feed = _feed(day, {"10:00": 10003, "10:15": 10000, "10:30": 9999, "10:45": 9998, "11:00": 9998,
                       (nxt, "09:45"): 10001}, stop=9500)
    res = lab_engine.run_case(feed, None, _cfgq({common.label(day, "10:00"): 10001}, max_qty=3), arm="B0", with_leg=False)
    t = res["trades"]
    assert int(t["size"].sum()) <= 3
    part = t[t.reason == "HALF_FAIL_PARTIAL"].iloc[0]
    assert int(part["size"]) == int(t["size"].sum()) // 2


def test_delay_one_bar_executes_at_next_next_open():
    day = "2021-01-04"; nxt = "2021-01-05"
    feed = _feed(day, {"10:00": 103, "10:15": 100, "10:30": 99, "10:45": 98, "11:00": 97, "11:15": 96,
                       (nxt, "09:45"): 102})
    res = lab_engine.run_case(feed, None, _cfgq({common.label(day, "10:00"): 101}, partial_delay_bars=1), arm="B0", with_leg=False)
    t = res["trades"]
    part = t[t.reason == "HALF_FAIL_PARTIAL"].iloc[0]
    # decision at 10:30 close, normal exit 10:45, delayed exit 11:00
    assert part["exit_label"] == "11:00" and int(part["size"]) == int(part["orig_qty"]) // 2
    assert (t.reason == "HALF_FAIL_PARTIAL").sum() == 1


def test_delay_stop_before_execution_no_partial():
    day = "2021-01-04"; nxt = "2021-01-05"
    feed = _feed(day, {"10:00": 103, "10:15": 100, "10:30": 99, "10:45": 90, "11:00": 90, "11:15": 90}, stop=95)
    res = lab_engine.run_case(feed, None, _cfgq({common.label(day, "10:00"): 101}, partial_delay_bars=1), arm="B0", with_leg=False)
    assert (res["trades"].reason == "HALF_FAIL_PARTIAL").sum() == 0
    assert (res["trades"].reason == "STOP").sum() >= 1
