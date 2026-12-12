package main

import (
	"errors"
	"path/filepath"
	"testing"
	"time"
)

type testBroker struct {
	pos       BrokerPosition
	orders    []BrokerOrder
	changes   []Intent
	err       error
	cancelErr error
	cancels   int
}

func (b *testBroker) Snapshot() (BrokerSnapshot, error) {
	return BrokerSnapshot{Position: b.pos, Orders: b.orders}, nil
}

func (b *testBroker) Place(i Intent) (string, error) {
	b.changes = append(b.changes, i)
	if b.err != nil {
		return "", b.err
	}
	return "paper-id", nil
}

func (b *testBroker) Cancel(string) error {
	b.cancels++
	return b.cancelErr
}

func newTestEngine(t *testing.T, b *testBroker) *Engine {
	t.Helper()
	return &Engine{Broker: b, Store: filepath.Join(t.TempDir(), "state.json"), Emit: func(string, any) {}, EntryQty: 1,
		State: State{Account: "test", Contract: "US.MNQ2612"}}
}

func TestUnknownBuyIsReconciledByRemarkWithoutResubmit(t *testing.T) {
	now := et("2026-12-07 10:45:05")
	b := &testBroker{err: errors.New("connection lost after write")}
	e := newTestEngine(t, b)
	if err := e.Enter("ORB", 26400, 0, now); err == nil {
		t.Fatal("missing acknowledgement must be visible")
	}
	state, err := loadState(e.Store)
	if err != nil || state.Pending == nil || state.LastDay != dayKey(now) {
		t.Fatalf("entry must be durable across restart, %v %v", state, err)
	}
	e.State = state
	if err := e.Reconcile(now.Add(2 * time.Second)); err != nil || len(b.changes) != 1 {
		t.Fatalf("unknown submission must never be retried, %v", err)
	}
	b.orders = []BrokerOrder{{ID: "found", Remark: e.State.Pending.Remark, Status: 11, FillQty: 1, FillPrice: 26500}}
	b.pos = BrokerPosition{Qty: 1, Sellable: 1}
	if err := e.Reconcile(now.Add(4 * time.Second)); err != nil || e.State.Position == nil || e.State.Pending != nil {
		t.Fatalf("confirmed buy must arm an independently persisted stop, %v", err)
	}
	if err := e.Enter("B", 26400, 0, now.Add(15*time.Minute)); err == nil {
		t.Fatal("the second signal must not add a position")
	}
}

func TestExitCannotSellAnUnmanagedOrUnsellablePosition(t *testing.T) {
	now := et("2026-12-07 10:45:05")
	b := &testBroker{pos: BrokerPosition{Qty: 1, Sellable: 1}}
	e := newTestEngine(t, b)
	if err := e.Reconcile(now); err == nil || len(b.changes) > 0 {
		t.Fatal("broker position without matching state must block automation")
	}
	e.State.Position = &PositionState{Stop: 26400, Opened: now.Add(-time.Minute), ExitAt: now}
	b.pos.Sellable = 0
	if err := e.Exit("next_open", now, false); err == nil || len(b.changes) > 0 {
		t.Fatal("zero sellable quantity must not submit a short")
	}
	b.pos.Sellable = 1
	if err := e.Exit("next_open", now, false); err != nil || len(b.changes) != 1 {
		t.Fatalf("verified long can submit exactly one closing order, %v", err)
	}
	if err := e.Exit("stop_loss", now.Add(time.Second), false); err == nil || len(b.changes) != 1 {
		t.Fatal("concurrent exit triggers must not create a second sell")
	}
	b.orders = []BrokerOrder{{ID: "paper-id", Remark: e.State.Pending.Remark, Status: 11, FillQty: 1, FillPrice: 26490}}
	b.pos = BrokerPosition{}
	if err := e.Reconcile(now.Add(2 * time.Second)); err != nil || e.State.Position != nil || e.State.Pending != nil {
		t.Fatalf("confirmed close must leave a flat journal, %v", err)
	}
}

func TestCancellationRequestKeepsLateFillUnderManagement(t *testing.T) {
	now := et("2026-12-07 10:45:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	if err := e.Enter("ORB", 26490, 2, now); err != nil {
		t.Fatal(err)
	}
	b.orders = []BrokerOrder{{ID: "paper-id", Remark: e.State.Pending.Remark, Status: 5}}
	if err := e.Reconcile(now.Add(16 * time.Second)); err != nil || b.cancels != 1 || e.State.Pending == nil {
		t.Fatalf("await terminal confirmation after requesting cancel: %v", err)
	}
	b.orders[0].Status, b.orders[0].FillQty, b.orders[0].FillPrice = 11, 1, 26500
	b.pos = BrokerPosition{Qty: 1, Sellable: 1}
	if err := e.Reconcile(now.Add(17 * time.Second)); err != nil || e.State.Position == nil || e.State.Position.Target != 26520 {
		t.Fatalf("cancel/fill race must still arm stop and optional target: %v", err)
	}
}
