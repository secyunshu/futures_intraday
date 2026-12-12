package main

// F03 entry-side minimal chain: a fake App returns a genuine ORB trigger so the
// gate decision can be tested end-to-end (evaluate -> gate -> entry interlock).

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"
)

type fakeBar struct {
	Time   string  `json:"time"`
	Open   float64 `json:"open_price"`
	High   float64 `json:"high_price"`
	Low    float64 `json:"low_price"`
	Close  float64 `json:"close_price"`
	Volume float64 `json:"volume"`
}

func fakeBarsThrough(t *testing.T, target time.Time) []fakeBar {
	t.Helper()
	cal := mustCalendar(t)
	var sessions []time.Time
	for _, s := range cal {
		if !s.After(at(target.Format(dateLayout), "00:00")) {
			sessions = append(sessions, s)
		}
	}
	sessions = sessions[len(sessions)-9:]
	var out []fakeBar
	for _, s := range sessions {
		for b := 0; b < 26; b++ {
			end := at(s.Format(dateLayout), "09:45").Add(time.Duration(b) * barSpan)
			bar := fakeBar{Time: end.Format("2006-01-02 15:04:05"), Open: 10000, High: 10001, Low: 9999, Close: 10000, Volume: 100}
			out = append(out, bar)
		}
	}
	// Target session: first four bars define the ORB; only the final (15:45) bar
	// breaks out and is above the EMA, exactly what the frozen ORB rule needs.
	for i := len(out) - 26; i < len(out); i++ {
		if i == len(out)-2 { // 15:45 bar is the last bar used by the 15:45 entry
			out[i].Open, out[i].Close, out[i].High, out[i].Low = 10010, 10020, 10020, 10010
		}
	}
	return out
}

func fakeApp(t *testing.T, bars []fakeBar) App {
	t.Helper()
	dir := t.TempDir()
	payload := map[string]any{
		"security": map[string]string{"code": "MNQ2612", "market": "US"},
		"kl_list":  bars,
	}
	raw, err := json.Marshal(payload)
	if err != nil {
		t.Fatal(err)
	}
	jsonPath := filepath.Join(dir, "kl.json")
	if err := os.WriteFile(jsonPath, raw, 0600); err != nil {
		t.Fatal(err)
	}
	script := filepath.Join(dir, "fakecli")
	body := "#!/bin/sh\ncat '" + jsonPath + "'\n"
	if err := os.WriteFile(script, []byte(body), 0700); err != nil {
		t.Fatal(err)
	}
	return App{Path: script, Contract: "US.MNQ2612"}
}

func entryEnv(t *testing.T, now time.Time, snap gateState) (*Monitor, *Engine, *testBroker, *gateWorker, App) {
	t.Helper()
	b := &testBroker{}
	e := newTestEngine(t, b)
	engineClock := now.Add(5 * time.Second)
	e.clock = func() time.Time { return engineClock }
	tick := Tick{At: now, Price: 10020}
	clock := now.Add(5 * time.Second)
	m := &Monitor{tape: Tape{items: []Tick{tick}, last: tick}, clock: func() time.Time { return clock }}
	g := newGateWorker("", nil)
	g.publish(&snap)
	app := fakeApp(t, fakeBarsThrough(t, now))
	return m, e, b, g, app
}

func TestF03EntryBlockedUnlessCurrentSessionUP(t *testing.T) {
	now := at("2026-12-10", "15:45").Add(5 * time.Second)
	cases := []struct {
		name   string
		snap   gateState
		status string
	}{
		{"unknown", gateState{Valid: false, Reason: "fetch blocked"}, "trend_gate_unknown"},
		{"down", gateState{Valid: true, Up: false, Session: "2026-12-10"}, "trend_gate_blocked"},
		{"stale_up", gateState{Valid: true, Up: true, Session: "2026-12-09"}, "trend_gate_stale"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			m, e, b, g, app := entryEnv(t, now, tc.snap)
			status, _, err := m.cycle(Options{Paper: true, EntryUntil: "2026-12-10"}, e, app, now, g)
			if err != nil {
				t.Fatalf("%s: %v", tc.name, err)
			}
			if status != tc.status {
				t.Fatalf("%s: got status %q want %q", tc.name, status, tc.status)
			}
			if len(b.changes) != 0 {
				t.Fatalf("%s: blocked gate must not place orders: %+v", tc.name, b.changes)
			}
		})
	}
	// Current-session valid UP must place the normal simulated entry.
	m, e, b, g, app := entryEnv(t, now, gateState{Valid: true, Up: true, Session: "2026-12-10",
		Close: 10020, SMA: 10000, Bars: 200})
	status, _, err := m.cycle(Options{Paper: true, EntryUntil: "2026-12-10"}, e, app, now, g)
	if err != nil {
		t.Fatalf("current UP: %v", err)
	}
	if len(b.changes) != 1 || b.changes[0].Side != sideBuy {
		t.Fatalf("current UP must place one BUY, status=%s changes=%+v", status, b.changes)
	}
}
