package main

import (
	"errors"

	"path/filepath"
	"testing"
	"time"
)

func TestRepairPendingBuyWithObservedLongLatchesStopWithoutDuplicateSell(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: 1, Sellable: 1}}
	e := newTestEngine(t, b)
	e.State.Pending = &Intent{Side: sideBuy, Stop: 26500, Remark: "lost-ack", Since: now.Add(-5 * time.Second),
		ExitAt: et("2026-12-08 09:30:00")}
	m := &Monitor{}
	m.tape.add([]Tick{{At: now, Price: 26490}})
	_, _, _ = m.cycle(Options{Paper: true}, e, App{}, now)
	if e.State.Position == nil || e.State.Position.Reason != "stop_loss" || len(b.changes) != 0 {
		t.Fatalf("observed long must retain a stop while awaiting entry reconciliation: %+v", e.State)
	}
	b.orders = []BrokerOrder{{Side: sideBuy, ID: "found", Remark: "lost-ack", Status: 11, FillQty: 1, FillPrice: 26520}}
	if err := e.Reconcile(now.Add(time.Second)); err != nil || e.State.Pending != nil ||
		e.State.Position == nil || e.State.Position.Reason != "stop_loss" {
		t.Fatalf("late fill must retain the already-triggered protection: %+v %v", e.State, err)
	}
}

func TestRepairScheduledFlatUsesBrokerWhenAppFeedUnavailableDuringCashSession(t *testing.T) {
	now := et("2026-12-08 09:30:01")
	b := &testBroker{pos: BrokerPosition{Qty: 1, Sellable: 1}}
	e := newTestEngine(t, b)
	e.State.Position = &PositionState{Stop: 26200, Opened: now.Add(-12 * time.Hour), ExitAt: now.Add(-time.Second)}
	m := &Monitor{}
	app := App{Path: filepath.Join(t.TempDir(), "missing-app"), Contract: "US.MNQ2612"}
	_, _, err := m.cycle(Options{Paper: true}, e, app, now)
	if len(b.changes) != 1 || b.changes[0].Side != sideSell || e.State.Pending == nil {
		t.Fatalf("known cash session exit must reach the healthy paper broker: %v", err)
	}
}

func TestRepairTapeOverflowSignalsMissingRiskTicks(t *testing.T) {
	tape := Tape{}
	at := et("2026-12-07 11:30:05")
	tape.add([]Tick{{At: at, Price: 26490}})
	burst := make([]Tick, 16000)
	for i := range burst {
		burst[i] = Tick{At: at.Add(time.Second), Price: 26510}
	}
	tape.add(burst)
	_, _, err := tape.read(true)
	if err == nil {
		t.Fatal("a lost trigger tick must be visible to risk monitoring")
	}
}

func TestRepairMissedEligibleBarIsDistinguishedFromWaiting(t *testing.T) {
	now := et("2026-12-07 11:15:16")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.State.LastBar = et("2026-12-07 11:00:00")
	m := &Monitor{}
	m.tape.add([]Tick{{At: now, Price: 26495}})
	status, _, err := m.cycle(Options{Paper: true, EntryUntil: "2026-12-10"}, e, App{}, now)
	if status != "entry_window_missed" || err == nil {
		t.Fatalf("missed closed bar must emit a fault, got %s %v", status, err)
	}
}

func TestRepairRolloverWaitsForBothPositionsAndOrdersThenKeepsDailyLimit(t *testing.T) {
	now := et("2026-12-14 09:00:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.State.LastDay = "2026-12-10"
	e.State.LastBar = et("2026-12-10 15:45:00")
	plan, err := makeRollPlan("US.MNQ2612", "US.MNQ2703", "2026-12-14")
	if err != nil || plan.Cutoff != "2027-03-11" {
		t.Fatalf("invalid quarterly schedule: %+v %v", plan, err)
	}
	warm := func() error { return nil }
	if switched, err := e.roll(plan, now.Add(-time.Minute), warm); err != nil || switched {
		t.Fatal("must not roll before the scheduled time")
	}
	e.State.Pending = &Intent{Side: sideBuy}
	if switched, _ := e.roll(plan, now, warm); switched {
		t.Fatal("a pending submit must keep the old month active")
	}
	e.State.Pending = nil
	b.pos = BrokerPosition{Qty: 1, Sellable: 1}
	if switched, err := e.roll(plan, now, warm); err == nil || switched {
		t.Fatal("unexpected broker position must block the switch")
	}
	b.pos = BrokerPosition{}
	b.orders = []BrokerOrder{{ID: "manual-working", Status: 5}}
	if switched, err := e.roll(plan, now, warm); err == nil || switched {
		t.Fatal("working broker order must block the switch")
	}
	b.orders = nil
	if switched, err := e.roll(plan, now, func() error { return errors.New("stale next month quote") }); err == nil ||
		switched || e.State.Contract != "US.MNQ2612" {
		t.Fatal("stale next-month data must keep the old state pinned")
	}
	if switched, err := e.roll(plan, now, warm); err != nil || !switched {
		t.Fatalf("flat account and usable feed should switch: %v", err)
	}
	saved, err := loadState(e.Store)
	if err != nil || saved.Contract != "US.MNQ2703" || saved.LastDay != "2026-12-10" || !saved.LastBar.IsZero() {
		t.Fatalf("contract and day ownership must survive restart: %+v %v", saved, err)
	}
	if switched, err := e.roll(plan, now, warm); err != nil || switched {
		t.Fatal("already switched state must be idempotent")
	}
}

func TestRepairPartialBuyAndSellKeepOnlyRemainingQuantityProtected(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.EntryQty = 3
	if err := e.Enter("B", 26500, 0, now); err != nil || b.changes[0].Qty != 3 {
		t.Fatalf("expected a three-contract paper request: %v", err)
	}
	b.pos = BrokerPosition{Qty: 2, Sellable: 2, Cost: 26520}
	b.orders = []BrokerOrder{{Side: sideBuy, ID: "paper-id", Remark: e.State.Pending.Remark, Status: 10,
		FillQty: 2, FillPrice: 26520}}
	if err := e.Reconcile(now.Add(time.Second)); err != nil || e.State.Position == nil || e.State.Position.Qty != 2 {
		t.Fatalf("partial buy must arm protection at its observed size: %v", err)
	}
	if err := e.Latch("stop_loss"); err != nil {
		t.Fatal(err)
	}
	if err := e.Reconcile(now.Add(2 * time.Second)); err != nil || b.cancels != 1 || len(b.changes) != 1 {
		t.Fatalf("stop on partial buy must cancel the remainder before selling: %v", err)
	}
	b.orders[0].Status = 14 // Cancelled_Part, with the two prior fills retained.
	if err := e.Reconcile(now.Add(3 * time.Second)); err != nil || e.State.Pending != nil ||
		e.State.Position.Reason != "stop_loss" {
		t.Fatalf("cancelled remainder must preserve the existing stop: %v", err)
	}
	if err := e.Exit("stop_loss", now.Add(4*time.Second), false); err != nil || b.changes[1].Qty != 2 {
		t.Fatalf("first sell must match current two-contract position: %v", err)
	}
	b.orders = []BrokerOrder{{Side: sideSell, ID: "paper-id", Remark: e.State.Pending.Remark, Status: 14,
		FillQty: 1, FillPrice: 26480}}
	b.pos = BrokerPosition{Qty: 1, Sellable: 1}
	if err := e.Reconcile(now.Add(5 * time.Second)); err != nil || e.State.Position == nil || e.State.Position.Qty != 1 {
		t.Fatalf("partially completed exit must retain a one-contract position: %v", err)
	}
	b.orders = nil
	if err := e.Exit("stop_loss", now.Add(11*time.Second), false); err != nil || b.changes[2].Qty != 1 {
		t.Fatalf("retry must sell the remaining one contract only: %v", err)
	}
}

type repairHistoryBroker struct {
	testBroker
	historical *BrokerOrder
}

func (b *repairHistoryBroker) FindOrder(Intent, time.Time) (*BrokerOrder, error) {
	return b.historical, nil
}

func TestRepairRestoresKnownHistoricalTerminalOrderAfterLostResponse(t *testing.T) {
	now := et("2026-12-08 09:30:05")
	b := &repairHistoryBroker{}
	e := newTestEngine(t, &b.testBroker)
	e.Broker = b
	e.State.Pending = &Intent{Side: sideBuy, Stop: 26000, Remark: "sent-buy", Since: now.Add(-20 * time.Hour), ExitAt: now}
	b.pos = BrokerPosition{Qty: 1, Sellable: 1, Cost: 26300}
	b.historical = &BrokerOrder{ID: "old-order", Remark: "sent-buy", Side: sideBuy, Status: 11,
		FillQty: 1, FillPrice: 26300}
	if err := e.Reconcile(now); err != nil || e.State.Pending != nil || e.State.Position == nil {
		t.Fatalf("historical terminal must resolve position ownership after restart: %v", err)
	}
}

func TestRepairProvenUnsentOrderDoesNotLeavePermanentPending(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	b := &testBroker{err: unsentOrder{errors.New("preflight failed before place")}}
	e := newTestEngine(t, b)
	if err := e.Enter("ORB", 26200, 0, now); err == nil || e.State.Pending != nil || e.State.LastDay != dayKey(now) {
		t.Fatalf("proven unsent entry should clear intent while consuming the day's attempt: %v", err)
	}
	if err := e.Reconcile(now.Add(24 * time.Hour)); err != nil {
		t.Fatalf("next session must be able to start normally: %v", err)
	}
}

type repairLatencyBroker struct {
	testBroker
	duringSnapshot func()
}

func (b *repairLatencyBroker) Snapshot() (BrokerSnapshot, error) {
	if b.duringSnapshot != nil {
		fn := b.duringSnapshot
		b.duringSnapshot = nil
		fn()
	}
	return b.testBroker.Snapshot()
}

func TestRepairTradeDuringSlowBrokerReadIsNotDiscarded(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	m := &Monitor{}
	m.tape.add([]Tick{{At: now, Price: 26510}})
	b := &repairLatencyBroker{testBroker: testBroker{pos: BrokerPosition{Qty: 1, Sellable: 1}}}
	b.duringSnapshot = func() {
		time.Sleep(8 * time.Millisecond)
		m.tape.add([]Tick{{At: now.Add(3 * time.Millisecond), Price: 26490}})
	}
	e := newTestEngine(t, &b.testBroker)
	e.Broker = b
	e.State.Position = &PositionState{Stop: 26500, Opened: now.Add(-time.Hour), ExitAt: now.Add(time.Hour)}
	_, _, err := m.cycle(Options{Paper: true}, e, App{}, now)
	if err != nil || len(b.changes) != 1 || b.changes[0].Rule != "stop_loss" {
		t.Fatalf("ticks arriving during an account read must still be processed: %v", err)
	}
}

func TestEntryDoesNotSendAfterSlowReconciliationConsumesWindow(t *testing.T) {
	b := &repairLatencyBroker{}
	b.duringSnapshot = func() { time.Sleep(20 * time.Millisecond) }
	e := newTestEngine(t, &b.testBroker)
	e.Broker = b
	start := time.Now()
	err := e.enterBefore("ORB", 26400, 0, start, start.Add(5*time.Millisecond))
	if !errors.Is(err, errEntryWindowExpired) || len(b.changes) != 0 ||
		e.State.Pending != nil || e.State.LastDay != "" {
		t.Fatalf("slow snapshot must not create an order or consume the daily attempt: %v", err)
	}
}
