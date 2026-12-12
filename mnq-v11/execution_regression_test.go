package main

import (
	"crypto/sha1"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"strings"
	"testing"
	"time"
)

// An in-memory pipe supplies protocol replies to the unmodified adapter.
func probeWire(t *testing.T, replies ...string) *OpenD {
	return probeWireInspect(t, nil, replies...)
}

func probeWireInspect(t *testing.T, inspect func(uint32, []byte), replies ...string) *OpenD {
	t.Helper()
	a, b := net.Pipe()
	t.Cleanup(func() { a.Close(); b.Close() })
	go func() {
		for _, reply := range replies {
			h := make([]byte, 44)
			if _, err := io.ReadFull(b, h); err != nil {
				return
			}
			request := make([]byte, binary.LittleEndian.Uint32(h[12:16]))
			if _, err := io.ReadFull(b, request); err != nil {
				return
			}
			if inspect != nil {
				inspect(binary.LittleEndian.Uint32(h[2:6]), request)
			}
			body := []byte(reply)
			binary.LittleEndian.PutUint32(h[12:16], uint32(len(body)))
			d := sha1.Sum(body)
			copy(h[16:36], d[:])
			if _, err := b.Write(append(h, body...)); err != nil {
				return
			}
		}
	}()
	return &OpenD{conn: a, Contract: "US.MNQ2612", Expected: "dummy", header: TradeHeader{0, "dummy", 11}}
}
func TestPaperWireShortReachesBoundedRepair(t *testing.T) {
	for _, qty := range []int{1, -1, -10} {
		s := fmt.Sprintf(`{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"positionList":[{"code":"MNQ2612","positionSide":1,"qty":%d,"canSellQty":%d}]}}`, qty, min(qty, 0))
		wire := probeWire(t, s, emptyWireOrders, acceptedWireOrder)
		e := newTestEngine(t, &testBroker{})
		e.Broker = wire
		if qty == -1 {
			e.State.RepairShort = 1
		}
		var ev []string
		e.Emit = func(n string, _ any) { ev = append(ev, n) }
		_, err := e.reconcile(time.Now(), true)
		if qty == -10 {
			if err == nil || !strings.Contains(err.Error(), "unowned paper short -10") || len(ev) != 0 {
				t.Fatal(err, ev)
			}
			continue
		}
		if qty == 1 {
			if err == nil || !strings.Contains(err.Error(), "unowned paper short") || len(ev) != 0 {
				t.Fatal(err, ev)
			}
			continue
		}
		if err == nil || !strings.Contains(err.Error(), "unexpected short") || len(ev) != 4 || ev[3] != "short_fix_submitted" {
			t.Fatal(err, ev)
		}
	}
}

const emptyWireOrders = `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"orderList":[]}}`
const acceptedWireOrder = `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"orderIDEx":"fix-id"}}`

func TestInactiveExitClearsPendingForReconciledRetry(t *testing.T) {
	for _, status := range []int{22, 24} {
		now := et("2026-12-07 11:30:05")
		b := &testBroker{}
		e := newTestEngine(t, b)
		e.State.Position = &PositionState{Entry: 100, Stop: 95, Reason: "stop_loss", Opened: now.Add(-time.Hour), ExitAt: now.Add(time.Hour), Qty: 1}
		b.pos = BrokerPosition{Qty: 1, Sellable: 1}
		if err := e.Exit("stop_loss", now, false); err != nil {
			t.Fatal(err)
		}
		b.orders = []BrokerOrder{{ID: "paper-id", Remark: e.State.Pending.Remark, Side: sideSell, Status: status}}
		if status == 24 {
			b.orders[0].FillQty, b.orders[0].FillPrice = 1, 95
		}
		for _, s := range []int{30, 60, 90} {
			if err := e.Reconcile(now.Add(time.Duration(s) * time.Second)); err != nil {
				t.Fatal(err)
			}
		}
		if e.State.Pending != nil || b.cancels != 0 || len(b.changes) != 1 || e.State.Position == nil || e.State.Position.Reason != "stop_loss" {
			t.Fatal(e.State.Pending, b.cancels, len(b.changes))
		}
		if err := e.Exit("stop_loss", now.Add(91*time.Second), false); err != nil || len(b.changes) != 2 {
			t.Fatal(err, b.changes)
		}
	}
}
func TestExplicitRejectionRetriesButTimeoutRetainsExitIntent(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	pre := `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"positionList":[{"code":"MNQ2612","positionSide":0,"qty":1,"canSellQty":1}]}}`
	orders := `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"orderList":[]}}`
	for _, tc := range []struct {
		reply   string
		pending bool
	}{
		{`{"retType":-1,"errCode":1,"retMsg":"order rejected: invalid quantity"}`, false},
		{`{"retType":-100,"retMsg":"timeout"}`, true},
		{`{"retType":-400,"retMsg":"unknown order outcome"}`, true},
	} {
		wire := probeWire(t, pre, orders, tc.reply, pre, orders, acceptedWireOrder)
		e := newTestEngine(t, &testBroker{})
		e.Broker = wire
		e.State.Position = &PositionState{Entry: 100, Stop: 95, Reason: "stop_loss", Opened: now.Add(-time.Hour), ExitAt: now.Add(time.Hour), Qty: 1}
		err := e.Exit("stop_loss", now, false)
		var re remoteError
		if !errors.As(err, &re) || (e.State.Pending != nil) != tc.pending {
			t.Errorf("response %s: pending=%v err=%v", tc.reply, e.State.Pending, err)
			continue
		}
		err = e.Exit("stop_loss", now.Add(7*time.Second), false)
		if tc.pending {
			if err == nil || e.State.Pending.ID != "" {
				t.Fatal("ambiguous exit retried", err)
			}
		} else if err != nil || e.State.Pending == nil || e.State.Pending.ID != "fix-id" {
			t.Fatal("definite refusal prevented safe retry", err)
		}
	}
}
func TestTradeBeforeKnownBuyFillCannotTriggerStop(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	if err := e.Enter("ORB", 95, 0, now); err != nil {
		t.Fatal(err)
	}
	b.pos = BrokerPosition{Qty: 1, Sellable: 1, Cost: 100}
	b.orders = []BrokerOrder{{ID: "paper-id", Remark: e.State.Pending.Remark, Side: sideBuy, Status: 11, FillQty: 1, FillPrice: 100, Updated: now.Add(3 * time.Second)}}
	m := &Monitor{}
	m.tape.add([]Tick{{At: now.Add(time.Second), Price: 94}, {At: now.Add(3 * time.Second), Price: 100}})
	status, _, err := m.cycle(Options{Paper: true}, e, App{Path: "/nonexistent-test-executable"}, now.Add(4*time.Second))
	if err != nil || status != "position_monitored" || len(b.changes) != 1 || !e.State.Position.Opened.Equal(now.Add(3*time.Second)) {
		t.Fatal(status, err, b.changes)
	}
}
func TestKnownOvernightStopClosesWithHealthyBrokerWithoutFreshQuote(t *testing.T) {
	now := et("2026-12-07 20:00:05")
	b := &testBroker{pos: BrokerPosition{Qty: 1, Sellable: 1, Cost: 100}}
	e := newTestEngine(t, b)
	e.State.Position = &PositionState{Opened: now.Add(-time.Hour), ExitAt: now.Add(12 * time.Hour), Entry: 100, Stop: 95}
	m := &Monitor{}
	m.tape.add([]Tick{{At: now.Add(-15 * time.Second), Price: 94}})
	status, _, err := m.cycle(Options{Paper: true}, e, App{Path: "/nonexistent-test-executable"}, now)
	if e.State.Position.Reason != "stop_loss" || len(b.changes) != 1 || b.changes[0].Ref != 0 || err != nil || status != "closing" {
		t.Fatal(status, err, b.changes)
	}
	t.Log(status, e.State.Position.Reason, len(b.changes))
}
func TestWorkingRepairOrderBlocksStrategyEntryEvenWhenFlat(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	b := &testBroker{orders: []BrokerOrder{{ID: "pending-fix", Remark: "mnq11-fix-1", Side: sideBuy, Status: 5}}}
	e := newTestEngine(t, b)
	err := e.Enter("ORB", 95, 0, now)
	if err == nil || len(b.changes) != 0 {
		t.Fatal(err, b.changes)
	}
}

func TestStopAndScheduledExitSubmitSingleOrder(t *testing.T) {
	now := et("2026-12-07 11:30:05")
	b := &testBroker{pos: BrokerPosition{Qty: 3, Sellable: 3}}
	e := newTestEngine(t, b)
	e.State.Position = &PositionState{Stop: 95, Opened: now.Add(-time.Hour), Qty: 3}
	if err := e.Exit("stop_loss", now, false); err != nil {
		t.Fatal(err)
	}
	// The second request must be refused by the pending-exit guard; what matters
	// is that it never places a second order.
	_ = e.Exit("next_open", now, false)
	if len(b.changes) != 1 || b.changes[0].Side != sideSell || b.changes[0].Qty != 3 {
		t.Fatalf("stop + scheduled exit must submit exactly one sell, got %+v", b.changes)
	}
	if e.State.Pending == nil || e.State.Pending.Side != sideSell {
		t.Fatalf("exit intent must stay durable, got %+v", e.State.Pending)
	}
}

func TestCancelErrorSurfacesAndDoesNotStackOrders(t *testing.T) {
	now := et("2026-12-07 10:45:05")
	b := &testBroker{cancelErr: errors.New("cancel timeout")}
	e := newTestEngine(t, b)
	if err := e.Enter("ORB", 26490, 2, now); err != nil {
		t.Fatal(err)
	}
	b.orders = []BrokerOrder{{ID: "paper-id", Remark: e.State.Pending.Remark, Status: 5}}
	if err := e.Reconcile(now.Add(16 * time.Second)); err == nil {
		t.Fatal("a failed cancel must surface, not be assumed successful")
	}
	if b.cancels != 1 || len(b.changes) != 1 || e.State.Pending == nil {
		t.Fatalf("failed cancel must keep the durable intent and send nothing else: cancels=%d changes=%d state=%+v",
			b.cancels, len(b.changes), e.State)
	}
	// Inside the 6s cancel backoff it must not retry-or-stack; still no new order.
	if err := e.Reconcile(now.Add(17 * time.Second)); err != nil {
		t.Fatal(err)
	}
	if b.cancels != 1 || len(b.changes) != 1 {
		t.Fatalf("cancel retry must respect the backoff: cancels=%d changes=%d", b.cancels, len(b.changes))
	}
}
