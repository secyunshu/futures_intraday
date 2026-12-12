package main

// F03: full-chain async gate / exit integration tests (fake broker, fake tape,
// controllable clock, blocked daily-history fetch).

import (
	"context"
	"errors"
	"testing"
	"time"
)

type f03Env struct {
	m      *Monitor
	e      *Engine
	b      *testBroker
	gate   *gateWorker
	now    time.Time
	cancel context.CancelFunc
}

func newF03(t *testing.T, now time.Time, qty int, stop, price float64) *f03Env {
	t.Helper()
	b := &testBroker{}
	if qty > 0 {
		b.pos = BrokerPosition{Qty: float64(qty), Sellable: float64(qty)}
	}
	e := newTestEngine(t, b)
	if qty > 0 {
		e.State.Position = &PositionState{Stop: stop, Opened: now.Add(-time.Hour), Qty: qty}
	}
	cal := mustCalendar(t)
	session := at("2026-12-08", "00:00")
	block := make(chan struct{})
	fetch := func(ctx context.Context, begin, end time.Time) ([]dailyClose, error) {
		select {
		case <-block:
			return barsFor(t, cal, session, rising), nil
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	g := newGateWorker(t.TempDir(), fetch)
	g.now = func() time.Time { return now }
	ctx, cancel := context.WithCancel(context.Background())
	g.Start(ctx)
	tick := Tick{At: now, Price: price}
	return &f03Env{m: &Monitor{tape: Tape{items: []Tick{tick}, last: tick}}, e: e, b: b, gate: g, now: now, cancel: cancel}
}

func (f *f03Env) close() { f.cancel() }

func TestF03BlockedDailyFetchDoesNotDelayStopExit(t *testing.T) {
	now := et("2026-12-07 10:50:05")
	env := newF03(t, now, 3, 26500, 26400) // price below stop
	defer env.close()
	start := time.Now()
	status, _, err := env.m.cycle(Options{Paper: true, EntryUntil: "2026-12-10"}, env.e, App{}, now, env.gate)
	elapsed := time.Since(start)
	if err != nil {
		t.Fatalf("exit must not fail while the gate fetch is blocked: %v", err)
	}
	if len(env.b.changes) != 1 || env.b.changes[0].Side != sideSell || env.b.changes[0].Qty != 3 {
		t.Fatalf("expected one protective sell, got status=%s changes=%+v", status, env.b.changes)
	}
	if elapsed > 200*time.Millisecond {
		t.Fatalf("cycle waited for the blocked gate fetch: %v", elapsed)
	}
	if st := env.gate.Snapshot(); st.Valid {
		t.Fatalf("gate must remain UNKNOWN while fetch is blocked: %+v", st)
	}
}

func TestF03TimedExitDuringGateRefresh(t *testing.T) {
	now := et("2026-12-08 09:30:05")
	env := newF03(t, now, 2, 26000, 26500)
	defer env.close()
	env.e.State.Position.Reason = "next_open" // latched by the previous session
	status, _, err := env.m.cycle(Options{Paper: true, EntryUntil: "2026-12-10"}, env.e, App{}, now, env.gate)
	if err != nil {
		t.Fatalf("scheduled exit must run while refresh is pending: %v", err)
	}
	if len(env.b.changes) != 1 || env.b.changes[0].Side != sideSell {
		t.Fatalf("expected one exit sell, got status=%s changes=%+v", status, env.b.changes)
	}
}

func TestF03StaleGateSnapshotStillExitsPosition(t *testing.T) {
	now := et("2026-12-07 10:50:05")
	env := newF03(t, now, 1, 26500, 26300)
	defer env.close()
	// Simulate an UP snapshot from the previous session: it must not authorise a
	// new session but must never block the position's stop/exit path.
	prev := gateState{Valid: true, Up: true, Session: "2026-12-04", Close: 1, SMA: 1}
	env.gate.publish(&prev)
	status, _, err := env.m.cycle(Options{Paper: true, EntryUntil: "2026-12-10"}, env.e, App{}, now, env.gate)
	if err != nil {
		t.Fatalf("stale gate must not block the exit: %v", err)
	}
	if len(env.b.changes) != 1 || env.b.changes[0].Side != sideSell {
		t.Fatalf("stale gate still must exit the position, got status=%s changes=%+v", status, env.b.changes)
	}
	if gateAllows(prev, now) {
		t.Fatal("previous-session UP snapshot must not allow entries")
	}
}

func TestF03QuoteFailureDoesNotBlockStopExit(t *testing.T) {
	now := et("2026-12-07 10:50:05")
	env := newF03(t, now, 1, 26500, 26300)
	defer env.close()
	env.m.tape.err = errors.New("ticker feed down")
	env.e.State.Position.Reason = "stop_loss"
	status, _, err := env.m.cycle(Options{Paper: true, EntryUntil: "2026-12-10"}, env.e, App{}, now, env.gate)
	if err != nil && status != "closing" {
		t.Fatalf("stop exit should proceed despite quote failure: status=%s err=%v", status, err)
	}
	if len(env.b.changes) != 1 || env.b.changes[0].Side != sideSell {
		t.Fatalf("expected exit sell despite quote failure, got %+v", env.b.changes)
	}
}
