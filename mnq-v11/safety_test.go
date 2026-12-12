package main

import (
	"strings"
	"testing"
	"time"
)

func TestSafetyInterlockGateReasons(t *testing.T) {
	now := at("2026-12-11", "08:00")
	e := &Engine{State: State{}}
	gate := gateState{Valid: true, Up: true, Session: "2026-12-11"}
	if st := buildSafety(now, e, "run-test", true, gate, false); st.Blocked {
		t.Fatalf("healthy UP gate must not block: %+v", st)
	}
	gate.Up = false
	st := buildSafety(now, e, "run-test", true, gate, false)
	if !st.Blocked || !strings.Contains(strings.Join(st.Reasons, "|"), "trend_gate_down") {
		t.Fatalf("DOWN gate must block: %+v", st)
	}
	gate = gateState{Valid: false, Reason: "fetch: timeout"}
	st = buildSafety(now, e, "run-test", true, gate, false)
	if !st.Blocked || !strings.Contains(strings.Join(st.Reasons, "|"), "trend_gate_unknown") {
		t.Fatalf("UNKNOWN gate must block: %+v", st)
	}
	gate = gateState{Valid: true, Up: true, Session: "2026-12-10"}
	if st := buildSafety(now, e, "run-test", true, gate, false); !st.Blocked {
		t.Fatalf("stale-session gate must block: %+v", st)
	}
	if st := buildSafety(now, e, "run-test", false, gateState{Valid: false}, false); st.Blocked {
		t.Fatalf("disabled gate must not block: %+v", st)
	}
}

func TestSafetyInterlockPendingAndPosition(t *testing.T) {
	now := at("2026-12-11", "08:00")
	e := &Engine{State: State{Pending: &Intent{Side: sideSell, Since: now.Add(-2 * time.Minute)}}}
	st := buildSafety(now, e, "run-test", false, gateState{}, false)
	if !st.Blocked || st.PendingAgeSeconds < 119 || st.PendingAgeSeconds > 121 {
		t.Fatalf("pending age not reported: %+v", st)
	}
	e.State.Pending = nil
	e.State.Position = &PositionState{Qty: 2, Stop: 25000}
	st = buildSafety(now, e, "run-test", false, gateState{}, true)
	joined := strings.Join(st.Reasons, "|")
	if !st.Blocked || !strings.Contains(joined, "position_open") || strings.Contains(joined, "protection_missing") {
		t.Fatalf("protected position snapshot wrong: %+v", st)
	}
	e.State.Position = &PositionState{Qty: 2}
	st = buildSafety(now, e, "run-test", false, gateState{}, false)
	if !strings.Contains(strings.Join(st.Reasons, "|"), "protection_missing") {
		t.Fatalf("missing stop must be reported: %+v", st)
	}
	if st := buildSafety(now, e, "run-test", false, gateState{}, false); st.ProtectionQty != 0 {
		t.Fatalf("protection qty must be zero when stop missing: %+v", st)
	}
}

func TestStrategyIdentity(t *testing.T) {
	if strategyID != "mnq-v1.2" || softwareVersion == "" || gitRevision() == "" {
		t.Fatalf("strategy identity not set: %q %q %q", strategyID, softwareVersion, gitRevision())
	}
}
