package main

import (
	"strings"
	"testing"
	"time"
)

// A long-only strategy must never hold a short: an overshooting sell has to be
// bought back before any further accounting runs.
func TestUnexpectedShortIsFlattened(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: -1, Sellable: 0}}
	e := newTestEngine(t, b)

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

func TestShortFixIsThrottled(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: -2}}
	e := newTestEngine(t, b)

	_ = e.Reconcile(now)
	_ = e.Reconcile(now.Add(5 * time.Second))
	if len(b.changes) != 1 {
		t.Fatalf("throttle must suppress repeat orders, got %d", len(b.changes))
	}
	// A second order is allowed once the cooldown expires.
	_ = e.Reconcile(now.Add(31 * time.Second))
	if len(b.changes) != 2 {
		t.Fatalf("cooldown expiry must allow another attempt, got %d", len(b.changes))
	}
}

func TestWorkingShortFixOrderIsNotUnowned(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{
		pos:    BrokerPosition{Qty: -1},
		orders: []BrokerOrder{{ID: "fix1", Remark: shortFixPrefix + "123", Status: 1}},
	}
	e := newTestEngine(t, b)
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
