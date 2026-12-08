package main

import (
	"crypto/sha1"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"testing"
	"time"
)

func TestDrawdownAtExactlyFifteenPercentPersistsAcrossRecoveryAndRestart(t *testing.T) {
	now := et("2026-12-08 10:45:05")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.EquityGuard = true
	if err := e.recordEquity(50_000, now); err != nil {
		t.Fatal(err)
	}
	if err := e.recordEquity(42_500.01, now.Add(time.Second)); err != nil || e.entryRisk(now.Add(time.Second)) != nil {
		t.Fatalf("one cent above the threshold must stay eligible: %v", err)
	}
	if err := e.recordEquity(42_500, now.Add(2*time.Second)); err != nil || !errors.Is(e.entryRisk(now.Add(2*time.Second)), errDrawdownHalted) {
		t.Fatalf("exact 15 percent must trigger the latch: %v", err)
	}
	s, err := loadState(e.Store)
	if err != nil {
		t.Fatal(err)
	}
	e.State, e.equityReady = s, false
	if err := e.recordEquity(51_000, now.Add(3*time.Second)); err != nil {
		t.Fatal(err)
	}
	if err := e.Enter("ORB", 26200, 0, now.Add(3*time.Second)); !errors.Is(err, errDrawdownHalted) || len(b.changes) != 0 {
		t.Fatalf("recovery and restart must not resume entry after the trip: %v", err)
	}
}

func TestDrawdownMissingEquityBlocksEntryAndNeverBlocksManagedExit(t *testing.T) {
	now := et("2026-12-08 09:30:00")
	b := &testBroker{}
	e := newTestEngine(t, b)
	e.EquityGuard = true
	if err := e.Enter("B", 26200, 0, now); !errors.Is(err, errEquityUnavailable) || len(b.changes) != 0 {
		t.Fatalf("must fail closed at startup: %v", err)
	}
	if err := e.recordEquity(50_000, now); err != nil {
		t.Fatal(err)
	}
	if err := e.entryRisk(now.Add(31 * time.Second)); !errors.Is(err, errEquityUnavailable) {
		t.Fatal("an obsolete quote must block entry")
	}
	if err := e.recordEquity(math.NaN(), now.Add(time.Second)); err == nil {
		t.Fatal("bad net equity must be rejected")
	}
	b.pos = BrokerPosition{Qty: 1, Sellable: 1}
	e.State.Position = &PositionState{Stop: 26200, Opened: now.Add(-time.Hour), ExitAt: now}
	if err := e.Exit("next_open", now.Add(31*time.Second), false); err != nil || len(b.changes) != 1 || b.changes[0].Side != sideSell {
		t.Fatalf("loss of funds data must preserve the protective exit path: %v", err)
	}
}

func TestDrawdownCancelsWorkingBuyRemainderButPreservesFilledPosition(t *testing.T) {
	now := et("2026-12-08 10:45:05")
	b := &testBroker{pos: BrokerPosition{Qty: 1, Sellable: 1, Cost: 26500}}
	e := newTestEngine(t, b)
	e.EquityGuard = true
	if err := e.recordEquity(50_000, now); err != nil {
		t.Fatal(err)
	}
	if err := e.recordEquity(42_000, now.Add(time.Second)); err != nil {
		t.Fatal(err)
	}
	e.State.Pending = &Intent{Side: sideBuy, Qty: 2, Remark: "entry-partial", Since: now,
		ExitAt: now.Add(24 * time.Hour), Stop: 26400}
	b.orders = []BrokerOrder{{ID: "existing", Side: sideBuy, Remark: "entry-partial", Status: 10, FillQty: 1}}
	if err := e.Reconcile(now.Add(2 * time.Second)); err != nil || b.cancels != 1 ||
		e.State.Position == nil || e.State.Position.Qty != 1 || e.State.Position.Reason != "" || len(b.changes) != 0 {
		t.Fatalf("guard should cancel unfilled increases and preserve existing exits: %v", err)
	}
}

func TestProtectionPlanBindsStopAndTimedExitToExistingPosition(t *testing.T) {
	p, err := protectionPlan("US.MNQ2703", "123456", 2, 26100.25)
	if err != nil || p.Stop.PositionID != "123456" || p.Exit.PositionID != "123456" ||
		p.Stop.OrderType != "STOP" || p.Stop.TimeInForce != "GTC" || p.Stop.AuxPrice != "26100.25" ||
		p.Exit.OrderType != "MARKET" || p.Exit.TimeInForce != "DAY" || p.Submitted {
		t.Fatalf("only produce offline, specified-position payloads: %+v %v", p, err)
	}
	for _, bad := range []string{"", "0", "abc"} {
		if _, err := protectionPlan("US.MNQ2703", bad, 2, 26100.25); err == nil {
			t.Fatal("ordinary SELL without a verified position identifier must not be produced")
		}
	}
	if _, err := protectionPlan("US.MNQ2703", "123456", 2, 26100.12); err == nil {
		t.Fatal("reject stop prices outside MNQ tick increments")
	}
}

func TestOpenDEquityChecksCurrencyAndUsesNetAssetsFromAccount(t *testing.T) {
	for _, currency := range []int{currencyUSD, 1} {
		t.Run(fmt.Sprint(currency), func(t *testing.T) {
			c, peer := net.Pipe()
			b := &OpenD{conn: c, header: TradeHeader{paperEnvironment, "123", usPaperFutures}}
			defer b.Close()
			defer peer.Close()
			server := make(chan error, 1)
			go func() {
				header := make([]byte, 44)
				if _, err := io.ReadFull(peer, header); err != nil {
					server <- err
					return
				}
				body := make([]byte, binary.LittleEndian.Uint32(header[12:16]))
				if _, err := io.ReadFull(peer, body); err != nil {
					server <- err
					return
				}
				var request struct {
					Params struct {
						Header   TradeHeader
						Currency int
						Refresh  bool `json:"refreshCache"`
					} `json:"c2s"`
				}
				err := json.Unmarshal(body, &request)
				if err != nil || binary.LittleEndian.Uint32(header[2:6]) != 2101 ||
					request.Params.Header != b.header || request.Params.Currency != currencyUSD || !request.Params.Refresh {
					server <- fmt.Errorf("wrong account or funds request: %v", err)
					_ = peer.Close()
					return
				}
				reply := []byte(fmt.Sprintf(`{"retType":0,"s2c":{"header":{"trdEnv":0,"accID":"123","trdMarket":11},"funds":{"currency":%d,"totalAssets":42000,"power":300000}}}`, currency))
				binary.LittleEndian.PutUint32(header[12:16], uint32(len(reply)))
				digest := sha1.Sum(reply)
				copy(header[16:36], digest[:])
				_, err = peer.Write(append(header, reply...))
				server <- err
			}()
			usd, err := b.usdEquity()
			if serverErr := <-server; serverErr != nil {
				t.Fatal(serverErr)
			}
			if currency == currencyUSD && (err != nil || usd != 42000) {
				t.Fatalf("expected net USD equity, got %v %v", usd, err)
			}
			if currency != currencyUSD && err == nil {
				t.Fatal("response in the wrong currency must prevent opening")
			}
		})
	}
}
