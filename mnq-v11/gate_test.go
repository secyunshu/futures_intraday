package main

import (
	"encoding/json"
	"math"
	"testing"
	"time"
)

func day(n int) time.Time { return at("2026-01-01", "00:00").AddDate(0, 0, n) }

func series(n int, f func(i int) float64) []dailyClose {
	out := make([]dailyClose, n)
	for i := range out {
		out[i] = dailyClose{Day: day(i), Close: f(i)}
	}
	return out
}

func TestRollGapTableLoads(t *testing.T) {
	gaps, err := loadRollGaps()
	if err != nil {
		t.Fatal(err)
	}
	if len(gaps) < 10 {
		t.Fatalf("expected the embedded roll table, got %d rows", len(gaps))
	}
	for _, g := range gaps {
		if g.Gap <= 0 || g.Cutoff.IsZero() {
			t.Fatalf("invalid roll gap %+v", g)
		}
	}
}

func TestAdjustedDailyCumulatesGaps(t *testing.T) {
	bars := []dailyClose{{Day: day(0), Close: 100}, {Day: day(3), Close: 100}}
	gaps := []rollGap{{Cutoff: at(day(1).Format(dateLayout), "09:45"), Gap: 10},
		{Cutoff: at(day(4).Format(dateLayout), "09:45"), Gap: 5}}
	adj := adjustedDaily(bars, gaps)
	if adj[0].Close != 115 || adj[1].Close != 105 {
		t.Fatalf("unexpected adjusted closes %+v", adj)
	}
}

func TestCollectRTHClosesKeeps1600Only(t *testing.T) {
	raw := []rawHistoryBar{
		{Time: "2026-01-02 09:45:00", Close: 101, Volume: 10},
		{Time: "2026-01-02 16:00:00", Close: 102, Volume: 10},
		{Time: "2026-01-02 17:00:00", Close: 999, Volume: 10},
		{Time: "2026-01-05 16:00:00", Close: 0, Volume: 10},
		{Time: "2026-01-06 16:00:00", Close: 103, Volume: 10, Blank: true},
	}
	out := collectRTHCloses(raw)
	if len(out) != 1 || out[0].Close != 102 {
		t.Fatalf("unexpected RTH closes %+v", out)
	}
}

func TestComputeGateTrendUpAndEquality(t *testing.T) {
	now := day(220)
	gaps := []rollGap{{Cutoff: at(day(500).Format(dateLayout), "09:45"), Gap: 1}}
	up := series(220, func(i int) float64 { return float64(100 + i) })
	st, err := computeGate(up, gaps, now)
	if err != nil || !st.Up {
		t.Fatalf("rising series must be UP: %+v %v", st, err)
	}
	flat := series(220, func(int) float64 { return 100 })
	st, err = computeGate(flat, gaps, now)
	if err != nil || st.Up {
		t.Fatalf("equality must count as DOWN: %+v %v", st, err)
	}
	down := series(220, func(i int) float64 { return float64(400 - i) })
	st, err = computeGate(down, gaps, now)
	if err != nil || st.Up {
		t.Fatalf("falling series must be DOWN: %+v %v", st, err)
	}
}

func TestComputeGateRequiresHistoryAndFreshBars(t *testing.T) {
	gaps := []rollGap{{Cutoff: at(day(999).Format(dateLayout), "09:45"), Gap: 1}}
	if _, err := computeGate(series(50, func(int) float64 { return 100 }), gaps, day(60)); err == nil {
		t.Fatal("expected insufficient-history error")
	}
	old := series(250, func(i int) float64 { return float64(100 + i) })
	if _, err := computeGate(old, gaps, day(250+30)); err == nil {
		t.Fatal("expected stale-bar error")
	}
}

func TestGateStateIsObservable(t *testing.T) {
	st := gateState{Up: true, Close: 101, SMA: 100, Bars: 220, AsOf: "2026-12-10"}
	raw, err := json.Marshal(st)
	if err != nil {
		t.Fatal(err)
	}
	var back map[string]any
	if err := json.Unmarshal(raw, &back); err != nil {
		t.Fatal(err)
	}
	if back["up"] != true || math.Abs(back["sma200"].(float64)-100) > 1e-9 {
		t.Fatalf("unexpected gate JSON %s", raw)
	}
}
