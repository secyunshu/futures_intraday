package main

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

func TestHalfFailReadyRequiresTwoAdjacentCloses(t *testing.T) {
	opened := et("2026-12-11 10:45:05")
	end := et("2026-12-11 11:15:00")
	bars := []Bar{
		{End: et("2026-12-11 10:45:00"), Close: 99},
		{End: et("2026-12-11 11:00:00"), Close: 99},
		{End: end, Close: 99},
	}
	if ready, present := halfFailReady(bars, end, opened, 100); !ready || !present {
		t.Fatalf("two lower closes after entry must trigger: ready=%v present=%v", ready, present)
	}
	bars[2].Close = 100
	if ready, _ := halfFailReady(bars, end, opened, 100); ready {
		t.Fatal("equality at L must not trigger the strict lower-close test")
	}
	bars[2].Close = 99
	bars[1].End = et("2026-12-11 10:45:00")
	if ready, _ := halfFailReady(bars, end, opened, 100); ready {
		t.Fatal("non-adjacent closes must not trigger")
	}
}

func TestHalfFailEntryAndPartialReconcile(t *testing.T) {
	now := et("2026-12-11 10:45:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.HalfFail = true
	e.EntryQty = 4
	if err := e.Enter("ORB", 100, 0, now); err != nil {
		t.Fatal(err)
	}
	if e.State.Pending == nil || !e.State.Pending.HalfFailEligible || e.State.Pending.HalfFailL != 100 {
		t.Fatalf("ORB entry must carry the frozen HALF_FAIL range low: %+v", e.State.Pending)
	}
	b.orders = []BrokerOrder{{ID: "paper-id", Remark: e.State.Pending.Remark, Status: 11, FillQty: 4, FillPrice: 102}}
	b.pos = BrokerPosition{Qty: 4, Sellable: 4}
	if err := e.Reconcile(now.Add(2 * time.Second)); err != nil {
		t.Fatal(err)
	}
	p := e.State.Position
	if p == nil || !p.HalfFailEligible || p.HalfFailL != 100 || p.HalfFailDone || p.Qty != 4 {
		t.Fatalf("entry position did not preserve HALF_FAIL metadata: %+v", p)
	}
	e.Quote = 101.5
	if err := e.ReduceHalf(now.Add(3 * time.Second)); err != nil {
		t.Fatal(err)
	}
	if e.State.Pending == nil || e.State.Pending.Qty != 2 || e.State.Pending.Rule != "half_fail" || !e.State.Position.HalfFailDone {
		t.Fatalf("partial intent/state wrong: pending=%+v pos=%+v", e.State.Pending, e.State.Position)
	}
	pending := e.State.Pending
	b.orders = []BrokerOrder{{ID: "paper-id", Remark: pending.Remark, Side: sideSell, Status: 11, FillQty: 2, FillPrice: 101}}
	b.pos = BrokerPosition{Qty: 2, Sellable: 2}
	if err := e.Reconcile(now.Add(4 * time.Second)); err != nil {
		t.Fatal(err)
	}
	if e.State.Position == nil || e.State.Position.Qty != 2 || !e.State.Position.HalfFailDone || e.State.Pending != nil {
		t.Fatalf("partial fill must leave the protected remainder: %+v pending=%+v", e.State.Position, e.State.Pending)
	}
	if err := e.ReduceHalf(now.Add(5 * time.Second)); err == nil {
		t.Fatal("HALF_FAIL must be one-shot")
	}
}

func TestHalfFailSingleLotMarksDoneWithoutSelling(t *testing.T) {
	now := et("2026-12-11 10:45:05")
	b := &testBroker{pos: BrokerPosition{Qty: 1, Sellable: 1}}
	e := newTestEngine(t, b)
	e.HalfFail = true
	e.Quote = 101
	e.State.Position = &PositionState{Entry: 101, Stop: 99, Opened: now, ExitAt: now.Add(24 * time.Hour),
		Rule: "ORB", Qty: 1, HalfFailEligible: true, HalfFailL: 100}
	if err := e.ReduceHalf(now.Add(time.Minute)); err != nil {
		t.Fatal(err)
	}
	if e.State.Position == nil || !e.State.Position.HalfFailDone || len(b.changes) != 0 {
		t.Fatalf("single lot must be marked done without a sell: pos=%+v changes=%d", e.State.Position, len(b.changes))
	}
}

func TestHalfFailMonitorSubmitsAtNextBarOpen(t *testing.T) {
	dir := t.TempDir()
	appPath := filepath.Join(dir, "fake-app")
	script := `#!/bin/sh
printf '%s\n' '{"security":{"code":"MNQ2612","market":"US"},"kl_list":[{"time":"2026-12-11 10:45:00","open_price":101,"high_price":102,"low_price":100,"close_price":101,"volume":10},{"time":"2026-12-11 11:00:00","open_price":101,"high_price":101,"low_price":98,"close_price":99,"volume":10},{"time":"2026-12-11 11:15:00","open_price":99,"high_price":100,"low_price":98,"close_price":99,"volume":10}]}'
`
	if err := os.WriteFile(appPath, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	now := et("2026-12-11 11:15:05")
	b := &testBroker{pos: BrokerPosition{Qty: 4, Sellable: 4}}
	e := newTestEngine(t, b)
	e.HalfFail = true
	e.Quote = 101
	e.State.Position = &PositionState{Entry: 102, Stop: 100, Opened: et("2026-12-11 10:45:05"),
		ExitAt: et("2026-12-14 09:30:00"), Rule: "ORB", Qty: 4,
		HalfFailEligible: true, HalfFailL: 100}
	m := &Monitor{lastTick: Tick{At: now, Price: 101}}
	done, err := m.reduceOnOrbFailure(App{Path: appPath, Contract: "US.MNQ2612"}, e, now)
	if err != nil || !done {
		t.Fatalf("monitor did not submit HALF_FAIL: done=%v err=%v", done, err)
	}
	if e.State.Pending == nil || e.State.Pending.Qty != 2 || e.State.Pending.Rule != "half_fail" {
		t.Fatalf("unexpected HALF_FAIL intent: %+v", e.State.Pending)
	}
}

func TestHalfFailEntryOnlyMarksORB(t *testing.T) {
	now := et("2026-12-11 10:45:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.HalfFail = true
	e.EntryQty = 1
	if err := e.Enter("B", 100, 0, now); err != nil {
		t.Fatal(err)
	}
	if e.State.Pending == nil || e.State.Pending.HalfFailEligible || e.State.Pending.HalfFailL != 0 {
		t.Fatalf("situation B must not carry HALF_FAIL metadata: %+v", e.State.Pending)
	}
}

func TestHalfFailDefaultFlagIsOn(t *testing.T) {
	old := os.Args
	defer func() { os.Args = old }()
	os.Args = []string{"mnq-v11", "run", "--paper"}
	opts, err := parse()
	if err != nil {
		t.Fatal(err)
	}
	if !opts.HalfFail {
		t.Fatal("v1.3 default must enable --half-fail")
	}
}
