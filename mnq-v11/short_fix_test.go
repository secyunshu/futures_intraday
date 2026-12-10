package main

import (
	"errors"
	"strings"
	"testing"
	"time"
)

// A short attributed to a reconciled strategy exit must enter repair before
// any new strategy order can be sent.
func TestUnexpectedShortIsFlattened(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: -1, Sellable: 0}}
	e := newTestEngine(t, b)
	e.State.RepairShort = int(-b.pos.Qty)

	err := e.Reconcile(now)
	if err == nil || !strings.Contains(err.Error(), "unexpected short") {
		t.Fatalf("short must be reported, got %v", err)
	}
	if len(b.changes) != 1 {
		t.Fatalf("expected one flattening order, got %d", len(b.changes))
	}
	got := b.changes[0]
	if got.Side != sideBuy || got.Qty != 1 || got.Rule != "short_fix" {
		t.Fatalf("flattening intent = %+v", got)
	}
	if !strings.HasPrefix(got.Remark, shortFixPrefix) {
		t.Fatalf("flattening remark %q must carry %q", got.Remark, shortFixPrefix)
	}
}

func TestUnconfirmedShortRepairSurvivesRestartWithoutDuplicateBuy(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: -2}, err: errors.New("lost order acknowledgement")}
	e := newTestEngine(t, b)
	e.State.RepairShort = int(-b.pos.Qty)
	_ = e.Reconcile(now)
	state, err := loadState(e.Store)
	if err != nil {
		t.Fatal(err)
	}
	restarted := &Engine{Broker: b, State: state, Store: e.Store, Emit: e.Emit}
	_ = restarted.Reconcile(now.Add(31 * time.Second))
	if len(b.changes) != 1 || state.Pending == nil || state.Pending.Rule != "short_fix" {
		t.Fatal("ambiguous repair must survive restart without a duplicate buy", b.changes, state.Pending)
	}
}

func TestWorkingShortFixOrderIsNotUnowned(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{
		pos:    BrokerPosition{Qty: -1},
		orders: []BrokerOrder{{ID: "fix1", Remark: shortFixPrefix + "123", Status: 1}},
	}
	e := newTestEngine(t, b)
	e.State.RepairShort = int(-b.pos.Qty)
	err := e.Reconcile(now)
	if err == nil || !strings.Contains(err.Error(), "unexpected short") {
		t.Fatalf("expected the short report, got %v", err)
	}
	if strings.Contains(err.Error(), "unowned") {
		t.Fatalf("the flattening order must not be reported as unowned: %v", err)
	}
	if len(b.changes) != 0 {
		t.Fatalf("a working flattening order must not be duplicated, got %d", len(b.changes))
	}
}

func TestUnexpectedShortEventIsThrottled(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: -1}}
	e := newTestEngine(t, b)
	e.State.RepairShort = int(-b.pos.Qty)
	var events []string
	e.Emit = func(name string, _ any) { events = append(events, name) }

	_ = e.Reconcile(now)
	_ = e.Reconcile(now.Add(5 * time.Second))
	_ = e.Reconcile(now.Add(10 * time.Second))

	n := 0
	for _, ev := range events {
		if ev == "unexpected_short" {
			n++
		}
	}
	if n != 1 {
		t.Fatalf("unexpected_short emitted %d times within the cooldown, want 1 (all: %v)", n, events)
	}
}

func TestUnownedWorkingOrderBlocksShortRepair(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{
		pos:    BrokerPosition{Qty: -1},
		orders: []BrokerOrder{{ID: "manual", Side: sideBuy, Status: 5}},
	}
	e := newTestEngine(t, b)
	e.State.RepairShort = 1
	if err := e.Reconcile(now); err == nil || len(b.changes) != 0 {
		t.Fatalf("a working external buy could already close the short: %v %v", err, b.changes)
	}
}

type staleShortBroker struct{ testBroker }

func (b *staleShortBroker) FreshSnapshot() (BrokerSnapshot, error) {
	return BrokerSnapshot{}, nil
}

func TestCachedShortAlreadyFlatAtBrokerDoesNotSubmitRepair(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &staleShortBroker{testBroker: testBroker{pos: BrokerPosition{Qty: -1}}}
	e := newTestEngine(t, &b.testBroker)
	e.Broker = b
	e.State.RepairShort = 1
	if err := e.Reconcile(now); err != nil || len(b.changes) != 0 || e.State.RepairShort != 0 {
		t.Fatalf("fresh snapshot is flat and must not produce a buy: %v %+v", err, b.changes)
	}
}
