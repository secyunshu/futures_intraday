package main

import (
	"encoding/json"
	"errors"
	"path/filepath"
	"slices"
	"strconv"
	"testing"
	"time"
)

const (
	wireFlat           = `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"positionList":[]}}`
	wireLong31         = `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"positionList":[{"code":"MNQ2612","positionSide":0,"qty":31,"canSellQty":31,"averageCostPrice":27000}]}}`
	wireLargerFunds    = `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"funds":{"totalAssets":480000,"currency":2,"power":480000}}}`
	wireVerifiedMargin = `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"maxTrdQtys":{"longRequiredIM":4204}}}`
)

func TestGoRuntimeSizesAndRoundsTripThirtyOneLotsThroughOpenD(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	var sent []Intent
	var wireOrders []uint32
	var buyRemark, sellRemark string
	path := filepath.Join(t.TempDir(), "state.json")
	atSell := now.Add(10 * time.Second)
	wireReply := func(side, remark string, fillPrice string) string {
		return `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"orderList":[{"code":"MNQ2612","orderIDEx":"fix-id","remark":"` + remark + `","trdSide":` + side + `,"orderStatus":11,"qty":31,"fillQty":31,"fillAvgPrice":` + fillPrice + `}]}}`
	}
	buyRemark = "mnq11-1-" + strconv.FormatInt(now.UnixNano(), 10)
	sellRemark = "mnq11-2-" + strconv.FormatInt(atSell.UnixNano(), 10)
	buyReply := wireReply("1", buyRemark, "27000")
	sellReply := wireReply("2", sellRemark, "26799.75")
	b := probeWireInspect(t, func(proto uint32, body []byte) {
		wireOrders = append(wireOrders, proto)
		if proto != 2202 {
			return
		}
		var req struct {
			Args struct {
				Qty    int
				Side   int `json:"trdSide"`
				Remark string
			} `json:"c2s"`
		}
		if err := json.Unmarshal(body, &req); err != nil {
			t.Error(err)
			return
		}
		sent = append(sent, Intent{Qty: req.Args.Qty, Side: req.Args.Side, Remark: req.Args.Remark})
		state, err := loadState(path)
		if err != nil || state.Pending == nil || state.Pending.Qty != 31 || state.Pending.Remark != req.Args.Remark {
			t.Errorf("wire order must be preceded by durable size and remark: %+v %v", state.Pending, err)
		}
	}, wireFlat, emptyWireOrders, wireLargerFunds, wireVerifiedMargin, acceptedWireOrder,
		wireLong31, buyReply, wireLong31, buyReply, acceptedWireOrder, wireFlat, sellReply)
	e, err := setupEngine(Options{Mode: "run", Paper: true, Contract: b.Contract}, b, path, nil)
	if err != nil {
		t.Fatal(err)
	}
	e.EntryQuote = func() (Tick, error) { return Tick{At: now, Price: 27000}, nil }
	var sawFillRisk bool
	e.Emit = func(name string, _ any) { sawFillRisk = sawFillRisk || name == "entry_risk_fill" }
	if err := e.Enter("ORB", 26800, 0, now); err != nil || e.State.Pending == nil || e.State.Pending.EntryRisk == nil {
		t.Fatalf("entry risk details must reach the live intent: %+v %v", e.State.Pending, err)
	}
	if err := e.Reconcile(now.Add(time.Second)); err != nil || e.State.Position == nil || e.State.Position.Qty != 31 || !sawFillRisk {
		t.Fatalf("completed large buy lost coverage or execution risk event: %+v %v", e.State.Position, err)
	}
	if err := e.Exit("stop_loss", atSell, false); err != nil {
		t.Fatal(err)
	}
	if err := e.Reconcile(atSell.Add(time.Second)); err != nil || e.State.Pending != nil || e.State.Position != nil {
		t.Fatalf("managed large position did not flatten: %+v %v", e.State, err)
	}
	if !slices.Equal(wireOrders, []uint32{2102, 2201, 2101, 2111, 2202, 2102, 2201, 2102, 2201, 2202, 2102, 2201}) ||
		!slices.EqualFunc(sent, []Intent{{Qty: 31, Side: sideBuy, Remark: buyRemark}, {Qty: 31, Side: sideSell, Remark: sellRemark}}, func(a, b Intent) bool { return a.Qty == b.Qty && a.Side == b.Side && a.Remark == b.Remark }) {
		t.Fatalf("unexpected wire order sequence: %v %+v", wireOrders, sent)
	}
}

func TestLostAckAndRestartAcrossPartialEntryAndPartialExitPreserveOnlyOwnedLots(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	wire := &OpenD{Expected: "dummy", Contract: "US.MNQ2612"}
	opts := Options{Mode: "run", Paper: true, Contract: wire.Contract}
	path := filepath.Join(t.TempDir(), "state.json")
	b := &testBroker{err: errors.New("connection dropped after write")}
	restart := func() *Engine {
		t.Helper()
		e, err := setupEngine(opts, wire, path, nil)
		if err != nil {
			t.Fatal(err)
		}
		e.Broker, e.Emit = b, func(string, any) {}
		return e
	}
	e := restart()
	e.EntryQuote = func() (Tick, error) { return Tick{At: now, Price: 27000}, nil }
	e.EntryBudget = func(float64) (EntryBudget, error) { return EntryBudget{480000, 480000, 4204}, nil }
	if err := e.Enter("ORB", 26800, 0, now); err == nil || len(b.changes) != 1 {
		t.Fatalf("only the original 31-lot order should be attempted: %v", err)
	}
	e = restart()
	if p := e.State.Pending; p == nil || p.Qty != 31 || p.EntryRisk == nil || p.EntryRisk.Qty != 31 || p.ID != "" {
		t.Fatalf("uncertain order was not preserved on disk: %+v", p)
	}
	if err := e.Enter("ORB", 26800, 0, now.Add(time.Second)); err == nil || len(b.changes) != 1 {
		t.Fatalf("restart retried an unconfirmed buy: %v", err)
	}

	requested := 31.0
	b.pos = BrokerPosition{Qty: 23, Sellable: 23, Cost: 27000}
	b.orders = []BrokerOrder{{ID: "buy-1", Remark: e.State.Pending.Remark, Side: sideBuy, Status: 10, Qty: &requested, FillQty: 23, FillPrice: 27000}}
	if err := e.Reconcile(now.Add(2 * time.Second)); err != nil || e.State.Position == nil || e.State.Position.Qty != 23 {
		t.Fatalf("partially bought lots need protection before terminal status: %+v %v", e.State, err)
	}
	if err := e.Latch("stop_loss"); err != nil {
		t.Fatal(err)
	}
	e = restart()
	if err := e.Reconcile(now.Add(3 * time.Second)); err != nil || b.cancels != 1 || len(b.changes) != 1 {
		t.Fatalf("restart must cancel the buy remainder before selling: %v", err)
	}
	b.orders[0].Status = 14 // cancelled after the partial fill
	if err := e.Reconcile(now.Add(4 * time.Second)); err != nil || e.State.Pending != nil {
		t.Fatal(err)
	}
	b.err = nil
	e = restart()
	if err := e.Exit("stop_loss", now.Add(5*time.Second), false); err != nil || b.changes[1].Qty != 23 {
		t.Fatalf("expected exit of the 23 owned lots: %v", err)
	}
	e = restart()
	b.pos = BrokerPosition{Qty: 14, Sellable: 14, Cost: 27000}
	b.orders = []BrokerOrder{{ID: e.State.Pending.ID, Remark: e.State.Pending.Remark, Side: sideSell, Status: 14, FillQty: 9, FillPrice: 26799}}
	if err := e.Reconcile(now.Add(6 * time.Second)); err != nil || e.State.Position == nil || e.State.Position.Qty != 14 {
		t.Fatalf("partial sell must leave fourteen contracts for protection: %+v %v", e.State, err)
	}
	e = restart()
	b.orders = nil
	if err := e.Exit("stop_loss", now.Add(12*time.Second), false); err != nil || b.changes[2].Qty != 14 {
		t.Fatalf("restarted exit must sell fourteen, once: %v", err)
	}
	e = restart()
	b.pos = BrokerPosition{}
	b.orders = []BrokerOrder{{ID: e.State.Pending.ID, Remark: e.State.Pending.Remark, Side: sideSell, Status: 11, FillQty: 14, FillPrice: 26798}}
	if err := e.Reconcile(now.Add(13 * time.Second)); err != nil {
		t.Fatal(err)
	}
	e = restart()
	if e.State.Pending != nil || e.State.Position != nil || len(b.changes) != 3 {
		t.Fatalf("journal after full exit should be flat and three submissions accounted for: %+v", e.State)
	}
}

func TestBrokerQuantityMismatchCannotClearDurableIntent(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.State.Pending = &Intent{Qty: 31, Side: sideBuy, Remark: "owned", Since: now}
	reported := 30.0
	b.orders = []BrokerOrder{{ID: "order", Remark: "owned", Side: sideBuy, Status: 15, Qty: &reported}}
	if err := e.Reconcile(now.Add(time.Second)); err == nil || e.State.Pending == nil || len(b.changes) != 0 {
		t.Fatalf("broker acknowledgement must match the pre-crash quantity: %v", err)
	}
}
