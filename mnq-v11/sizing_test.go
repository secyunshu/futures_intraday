package main

import (
	"errors"
	"math"
	"testing"
	"time"
)

func TestEntrySizingTakesLargestWholeQuantityAllowedByEachConstraint(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	for _, tc := range []struct {
		name                         string
		equity, price, margin, power float64
		want                         int
	}{
		{"leverage limits 50000 account", 50000, 27000, 5540, 50000, 3},
		{"strategy allows more than ten", 200000, 27000, 5540, 200000, 12},
		{"margin budget limits cheap contract", 50000, 9000, 5540, 50000, 4},
		{"broker buying power independently tightens size", 50000, 21000, 5540, 11200, 2},
		{"commission prevents opening at exact margin boundary", 11080, 2000, 5540, 11080, 0},
		{"inclusive leverage boundary", 54000, 27000, 1200, 54000, 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			plan, err := planEntry(Tick{At: now, Price: tc.price}, EntryBudget{tc.equity, tc.power, tc.margin})
			if err != nil || plan.Qty != tc.want || plan.Leverage > 3.5 || plan.MarginShare > 0.5 {
				t.Fatalf("plan = %+v, %v, want %d", plan, err, tc.want)
			}
		})
	}
}

func TestUnavailableOrMalformedRiskInputsNeverReachOrderSubmission(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	for _, tc := range []struct {
		name      string
		budget    EntryBudget
		quote     Tick
		sourceErr error
	}{
		{"margin response failed", EntryBudget{}, Tick{At: now, Price: 27000}, errors.New("OpenD unavailable")},
		{"undefined broker margin", EntryBudget{50000, 50000, 0}, Tick{At: now, Price: 27000}, nil},
		{"nonfinite equity", EntryBudget{math.NaN(), 50000, 4204}, Tick{At: now, Price: 27000}, nil},
		{"stale quote", EntryBudget{50000, 50000, 4204}, Tick{At: now.Add(-15 * time.Second), Price: 27000}, nil},
		{"no affordable lot", EntryBudget{2000, 2000, 4204}, Tick{At: now, Price: 27000}, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			b := &testBroker{}
			e := newTestEngine(t, b)
			e.EntryBudget = func(float64) (EntryBudget, error) { return tc.budget, tc.sourceErr }
			e.EntryQuote = func() (Tick, error) { return tc.quote, nil }
			err := e.Enter("ORB", 26800, 0, now)
			if !errors.Is(err, errEntryRisk) || len(b.changes) != 0 || e.State.Pending != nil || e.State.LastDay != "" {
				t.Fatalf("risk failure must leave no order or daily entry: %v, %+v", err, e.State)
			}
		})
	}
}

func TestNewerQuoteAfterBrokerReadsCanReduceOrderQuantity(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	quote := Tick{At: now, Price: 27000}
	e.EntryQuote = func() (Tick, error) { return quote, nil }
	e.EntryBudget = func(price float64) (EntryBudget, error) {
		if price != 27000 {
			t.Fatalf("unverified broker quote price %v", price)
		}
		quote.Price = 28000
		return EntryBudget{78000, 78000, 4204}, nil
	}
	if err := e.Enter("ORB", 26800, 0, now); err != nil {
		t.Fatal(err)
	}
	if e.State.Pending == nil || e.State.Pending.Qty != 4 || e.State.Pending.EntryRisk == nil ||
		e.State.Pending.Ref != 28000 {
		t.Fatalf("expected four lots checked against the updated quote: %+v", e.State.Pending)
	}
}

func TestBrokerReadsMayNotExtendBarEntryDeadline(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.EntryQuote = func() (Tick, error) { return Tick{At: now, Price: 27000}, nil }
	e.EntryBudget = func(float64) (EntryBudget, error) {
		time.Sleep(30 * time.Millisecond)
		return EntryBudget{50000, 50000, 4204}, nil
	}
	err := e.enterBefore("ORB", 26800, 0, now, time.Now().Add(15*time.Millisecond))
	if !errors.Is(err, errEntryWindowExpired) || len(b.changes) != 0 || e.State.Pending != nil {
		t.Fatalf("quote and buying power must arrive in the original window: %v", err)
	}
}

func TestQuoteThatAgesOutDuringAccountReconciliationDoesNotAuthorizeEntry(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &repairLatencyBroker{duringSnapshot: func() { time.Sleep(80 * time.Millisecond) }}
	e := newTestEngine(t, &b.testBroker)
	e.Broker = b
	e.EntryQuote = func() (Tick, error) {
		return Tick{At: now.Add(-quoteMaxAge + 30*time.Millisecond), Price: 27000}, nil
	}
	e.EntryBudget = func(float64) (EntryBudget, error) {
		return EntryBudget{50000, 50000, 4204}, nil
	}
	err := e.Enter("ORB", 26800, 0, now)
	if !errors.Is(err, errEntryRisk) || len(b.changes) != 0 {
		t.Fatalf("quote age must include reconciliation time: %v", err)
	}
}
