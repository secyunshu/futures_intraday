package main

import (
	"testing"
	"time"
)

func TestEngineFillCarriesSlippageReferenceIntoWatcher(t *testing.T) {
	now := et("2026-12-07 10:45:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	w := newWatcher(t.TempDir())
	e.Emit = w.Observe
	e.Quote = 100
	if err := e.Enter("ORB", 95, 0, now); err != nil {
		t.Fatal(err)
	}
	b.pos = BrokerPosition{Qty: 1, Sellable: 1, Cost: 103}
	b.orders = []BrokerOrder{{ID: "paper-id", Remark: e.State.Pending.Remark, Status: 11, FillQty: 1, FillPrice: 103, Side: sideBuy, Updated: now.Add(time.Second)}}
	if err := e.Reconcile(now.Add(2 * time.Second)); err != nil {
		t.Fatal(err)
	}
	s := w.Snapshot(now.Add(2 * time.Second))
	t.Logf("sent reference 100, bought 103: recorded ref %.2f, rule %q, fills %d, slip samples %d", w.fills[0].Ref, w.fills[0].Rule, s.Fills, s.SlipSamples)
	if s.Fills != 1 || s.SlipSamples != 1 || s.SlipMedian != 3 || w.fills[0].Rule != "ORB" {
		t.Fatal("counterexample changed")
	}
}

func TestForwardLossCountsWholePositionAcrossSplitExits(t *testing.T) {
	now := et("2026-12-07 10:45:05")
	w := &Watcher{equity: []equityPoint{{At: now.Add(-time.Second), USD: 50000}}}
	buy := Fill{At: now, Qty: 3, Price: 27000, Side: sideBuy}
	sell := Fill{At: now.Add(time.Second), Qty: 3, Price: 26000, Side: sideSell}
	w.fills = []Fill{buy, sell}
	full := w.Snapshot(now.Add(time.Minute))
	t.Logf("one exit, 12%% loss: status %s, maxLoss %.2f", full.Status, full.MaxLossPct)
	sell.Qty = 1
	rest := sell
	rest.Qty = 2
	rest.At = now.Add(2 * time.Second)
	w.fills = []Fill{buy, sell, rest}
	split := w.Snapshot(now.Add(time.Minute))
	t.Logf("same exit split 1+2: maxLoss %.2f, trips %d", split.MaxLossPct, split.Trades)
	if full.Status != "stop" || full.MaxLossPct != 12 || split.MaxLossPct != 12 || split.Trades != 1 || split.Status != "stop" {
		t.Fatal("counterexample changed")
	}
}

func TestOvernightMissingFullSessionCannotBecomeOneNightObservation(t *testing.T) {
	w := newWatcher(t.TempDir())
	w.overnight = []overnightDay{{Day: "2026-12-03", Overnight: 900}}
	var bars []Bar
	for _, row := range []struct {
		day   string
		price float64
	}{{"2026-12-01", 27000}, {"2026-12-03", 27900}, {"2026-12-04", 27910}} {
		for i := range 26 {
			bars = append(bars, Bar{End: at(row.day, "09:45").Add(time.Duration(i) * barSpan),
				Open: row.price, Close: row.price})
		}
	}
	w.ObserveBars(bars)
	mean, _, n, _ := w.overnightStats()
	if n != 1 || mean != 10 {
		t.Fatalf("expected only the valid +10 close-to-open pair, got %d rows at %g points", n, mean)
	}
}

func TestStrategyOversellRepairsOnlyObservedShortQuantity(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: 3, Sellable: 3}}
	e := newTestEngine(t, b)
	e.State.Position = &PositionState{Stop: 95, Opened: now.Add(-time.Hour), Qty: 3}
	if err := e.Exit("stop_loss", now, false); err != nil {
		t.Fatal(err)
	}
	intent := *e.State.Pending
	b.orders = []BrokerOrder{{ID: intent.ID, Remark: intent.Remark, Side: sideSell, Status: 11, FillQty: 3, FillPrice: 94}}
	b.pos = BrokerPosition{Qty: -1}
	if err := e.Reconcile(now.Add(time.Second)); err != nil {
		t.Fatal(err)
	}
	_ = e.Reconcile(now.Add(2 * time.Second))
	if len(b.changes) != 2 || b.changes[1].Side != sideBuy || b.changes[1].Qty != 1 || e.State.Pending.Rule != "short_fix" {
		t.Fatalf("only the proven one-lot overshoot can be repaired: %+v", b.changes)
	}
	repair := *e.State.Pending
	b.orders = append(b.orders, BrokerOrder{ID: repair.ID, Remark: repair.Remark, Side: sideBuy, Status: 11, FillQty: 1, FillPrice: 94.25})
	// The in-memory broker gives both requests the same ID. Once it ages out of
	// the current list only the matching repair can be seen.
	b.orders = b.orders[1:]
	b.pos = BrokerPosition{}
	if err := e.Reconcile(now.Add(3 * time.Second)); err != nil || e.State.Pending != nil || e.State.RepairShort != 0 || e.State.Position != nil {
		t.Fatalf("repair must settle to a flat journal: %+v, %v", e.State, err)
	}
}
