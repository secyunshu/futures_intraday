package main

import (
	"testing"
	"time"
)

func et(s string) time.Time {
	t, err := time.ParseInLocation("2006-01-02 15:04:05", s, eastern)
	if err != nil {
		panic(err)
	}
	return t
}

func TestFirstDownsideBreakDisablesThatDaysORBLong(t *testing.T) {
	bars := []Bar{
		{End: et("2026-12-07 09:45:00"), High: 100, Low: 95, Close: 98},
		{End: et("2026-12-07 10:00:00"), High: 101, Low: 96, Close: 99},
		{End: et("2026-12-07 10:15:00"), High: 102, Low: 97, Close: 100},
		{End: et("2026-12-07 10:30:00"), High: 102, Low: 97, Close: 101},
		{End: et("2026-12-07 10:45:00"), High: 99, Low: 93, Close: 94},
		{End: et("2026-12-07 11:00:00"), High: 107, Low: 100, Close: 106},
	}
	if side, _ := orb(bars, 95); side {
		t.Fatal("an upside break after the first downside break must not start an ORB trade")
	}
	bars[4].Close = 99
	if side, stop := orb(bars, 95); !side || stop != 95 {
		t.Fatalf("first upside break should be eligible with the opening-range floor, got %v %v", side, stop)
	}
}

func TestResistanceRequiresBothSeparationAndPullback(t *testing.T) {
	h := []float64{95, 100, 99, 99.4, 100, 99.8, 98, 99.9, 97}
	l := []float64{94, 99, 99, 99, 99, 99.4, 97, 99, 96}
	ceiling, stop, count := resistance(h, l, 5)
	if ceiling != 100 || stop != 97 || count != 2 {
		t.Fatalf("shallow retest should merge and deep retest remain, got %v %v %d", ceiling, stop, count)
	}
}

func TestNextCashOpenUsesDSTAndSkipsWeekend(t *testing.T) {
	day := et("2026-03-06 14:00:00")
	next, err := nextOpen(day)
	if err != nil || next.Format(time.RFC3339) != "2026-03-09T09:30:00-04:00" {
		t.Fatalf("cash-open standard is local to New York, got %v %v", next, err)
	}
}

func TestLastBarAndStaleBarsCannotEnter(t *testing.T) {
	for _, ts := range []string{"2026-12-07 16:00:04", "2026-12-07 10:00:17", "2026-11-27 10:00:04"} {
		if end := entryBar(et(ts)); !end.IsZero() {
			t.Fatalf("%s is not a tradable bar window, got %v", ts, end)
		}
	}
	if end := entryBar(et("2026-12-07 15:45:05")); !end.Equal(et("2026-12-07 15:45:00")) {
		t.Fatalf("15:45 is the last eligible signal bar, got %v", end)
	}
}

func TestRecoveredStopWinsBeforeLaterProfitTick(t *testing.T) {
	p := PositionState{Stop: 99, Target: 103, Opened: et("2026-12-07 10:00:00"),
		ExitAt: et("2026-12-08 09:30:00")}
	ticks := []Tick{{At: et("2026-12-07 10:00:01"), Price: 98},
		{At: et("2026-12-07 10:00:02"), Price: 104}}
	if reason := exitReason(p, ticks, et("2026-12-07 10:00:03")); reason != "stop_loss" {
		t.Fatalf("first post-fill trigger must survive price recovery, got %s", reason)
	}
	if reason := exitReason(p, ticks[1:], et("2026-12-07 10:00:03")); reason != "take_profit" {
		t.Fatalf("enabled profit target must close a long, got %s", reason)
	}
	p.Target = 0
	if reason := exitReason(p, ticks[1:], et("2026-12-07 10:00:03")); reason != "" {
		t.Fatalf("v1.1 default must let winner run, got %s", reason)
	}
	if reason := exitReason(p, nil, p.ExitAt); reason != "next_open" {
		t.Fatalf("overnight position must close at the next open, got %s", reason)
	}
}
