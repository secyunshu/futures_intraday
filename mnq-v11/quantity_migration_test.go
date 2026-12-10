package main

import (
	"encoding/json"
	"path/filepath"
	"slices"
	"testing"
)

func TestPaperSnapshotRecoversManagedSizedPositionBeyondTen(t *testing.T) {
	wire := probeWire(t, `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"positionList":[{"code":"MNQ2612","positionSide":0,"qty":31,"canSellQty":31,"averageCostPrice":27000}]}}`, emptyWireOrders)
	snap, err := wire.FreshSnapshot()
	if err != nil || snap.Position.Qty != 31 || snap.Position.Sellable != 31 {
		t.Fatalf("strategy-owned quantity must survive wire decoding: %+v %v", snap, err)
	}
}

func TestPaperAdapterCanSubmitAndProtectMoreThanTen(t *testing.T) {
	for _, side := range []int{sideBuy, sideSell} {
		wire := probeWire(t, acceptedWireOrder)
		id, err := wire.Place(Intent{Side: side, Qty: 31, Remark: "test-31"})
		if err != nil || id != "fix-id" {
			t.Fatalf("adapter rejected a valid %d order of 31: %q %v", side, id, err)
		}
	}
}

func TestRuntimeRestoresPreparedOrderAndManagedPositionBeyondTen(t *testing.T) {
	now := et("2026-12-08 11:30:05")
	exit, err := nextOpen(now)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(t.TempDir(), "state.json")
	state := State{Account: "dummy", Contract: "US.MNQ2612",
		Position: &PositionState{Rule: "ORB", Opened: now, ExitAt: exit, Stop: 26800, Qty: 18},
		Pending: &Intent{Side: sideBuy, Rule: "ORB", Remark: "durable-buy", Qty: 31, Since: now,
			ExitAt: exit, Stop: 26800},
	}
	if err := writeJSON(path, state); err != nil {
		t.Fatal(err)
	}
	engine, err := setupEngine(Options{Mode: "run", Paper: true, Contract: state.Contract}, &OpenD{Expected: state.Account}, path, nil)
	if err != nil || engine.State.Pending.Qty != 31 || engine.State.Position.Qty != 18 {
		t.Fatalf("restart discarded a durable quantity: %v", err)
	}
}

func TestRiskUsesUSDAndRequestsTheActualMonthlyContract(t *testing.T) {
	var calls []uint32
	broker := probeWireInspect(t, func(proto uint32, body []byte) {
		calls = append(calls, proto)
		var request struct {
			Args struct {
				Header       TradeHeader
				Currency     int
				RefreshCache bool
				OrderType    int
				Code         string
				Price        float64
				SecMarket    int
			} `json:"c2s"`
		}
		if err := json.Unmarshal(body, &request); err != nil {
			t.Error(err)
			return
		}
		a := request.Args
		if a.Header != (TradeHeader{0, "dummy", 11}) {
			t.Errorf("unverified paper header: %+v", a.Header)
		}
		switch proto {
		case 2101:
			if !a.RefreshCache || a.Currency != 2 {
				t.Errorf("funds must refresh in USD: %+v", a)
			}
		case 2111:
			if a.Code != "MNQ2703" || a.OrderType != 2 || a.SecMarket != 2 || a.Price != 27345.25 {
				t.Errorf("margin must use the new monthly US contract and current market quote: %+v", a)
			}
		}
	}, usdPaperFunds, `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"maxTrdQtys":{"longRequiredIM":4229}}}`)
	broker.Contract = "US.MNQ2703"
	budget, err := broker.paperEntryBudget(27345.25)
	if err != nil || budget != (EntryBudget{49785.9, 50245.9, 4229}) || !slices.Equal(calls, []uint32{2101, 2111}) {
		t.Fatalf("expected two verified read-only RPCs: %+v %v %v", budget, err, calls)
	}
}

const usdPaperFunds = `{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"funds":{"totalAssets":49785.9,"currency":2,"power":50245.9}}}`

func TestMissingMarginOrWrongAccountHeaderCannotAuthorizeRisk(t *testing.T) {
	for _, response := range []string{
		`{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"maxTrdQtys":{}}}`,
		`{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"dummy","trdMarket":11},"maxTrdQtys":{"longRequiredIM":-4229}}}`,
		`{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"other","trdMarket":11},"maxTrdQtys":{"longRequiredIM":4229}}}`,
	} {
		wire := probeWire(t, usdPaperFunds, response)
		if _, err := wire.paperEntryBudget(27345.25); err == nil {
			t.Fatalf("bad margin response authorized a buy")
		}
	}
}
