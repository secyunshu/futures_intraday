package main

import (
	"encoding/csv"
	"io"
	"math"
	"os"
	"strconv"
	"testing"
	"time"
)

func historicalParityBars(t *testing.T) []Bar {
	t.Helper()
	f, err := os.Open("testdata/mnq_15m_parity.csv")
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	r := csv.NewReader(f)
	if _, err := r.Read(); err != nil {
		t.Fatal(err)
	}
	bars := make([]Bar, 0, 900)
	for {
		row, err := r.Read()
		if err == io.EOF {
			break
		}
		if err != nil {
			t.Fatal(err)
		}
		var v [5]float64
		for j := range v {
			v[j], err = strconv.ParseFloat(row[j+1], 64)
			if err != nil {
				t.Fatal(err)
			}
		}
		if v[4] > 0 {
			bars = append(bars, Bar{et(row[0]), v[0], v[1], v[2], v[3], v[4]})
		}
	}
	return bars
}

func TestHistoricalV11SignalsMatchResearchOracleAfterShortSessions(t *testing.T) {
	bars := historicalParityBars(t)
	f, err := os.Open("testdata/mnq_research_oracle.csv")
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil || len(rows) != 7 {
		t.Fatalf("expected one header and six research records: %v", err)
	}
	for _, row := range rows[1:] {
		oracleFloat := func(col int) float64 {
			val, err := strconv.ParseFloat(row[col], 64)
			if err != nil {
				t.Fatal(err)
			}
			return val
		}
		wantORB, wantB := row[3] == "True", row[4] == "True"
		wantRule := ""
		if wantORB {
			wantRule = "ORB"
		} else if wantB {
			wantRule = "B"
		}
		got, err := evaluate(bars, et(row[0]))
		if err != nil {
			t.Fatal(err)
		}
		if got.Rule != wantRule || got.ORB != wantORB || got.B != wantB || got.Stop != oracleFloat(5) ||
			float64(got.BTests) != oracleFloat(6) || got.Reference != oracleFloat(7) ||
			math.Abs(got.EMA-oracleFloat(1)) > 1e-7 || math.Abs(got.ATR-oracleFloat(2)) > 1e-7 {
			t.Errorf("%s disagrees with research oracle %v: %+v", row[0], row[1:], got)
		}
	}
}

func TestSignalEvaluationRejectsShallowEMASeed(t *testing.T) {
	bars := historicalParityBars(t)
	end := et("2026-12-02 09:45:00")
	if _, err := evaluate(bars[len(bars)-100:], end); err == nil {
		t.Fatal("100 bars meet the breakout lookback but are insufficient for the EMA warmup gate")
	}
}

func TestShortSessionBarsAreHistoryOnly(t *testing.T) {
	for _, end := range []string{"2026-11-26 10:45:00", "2026-11-27 10:45:00"} {
		if !entryBar(et(end).Add(5 * time.Second)).IsZero() {
			t.Fatalf("a shortened session must remain ineligible for entry: %s", end)
		}
	}
}

func TestStreamingTradeMustMatchSubscribedContract(t *testing.T) {
	line := []byte(`{"proto_id":3011,"s2c":{"security":{"code":"MNQ2612","market":11},"tickerList":[{"price":26633.25,"timestamp":1796652778.586}]}}`)
	got, err := decodeTicker(line, "US.MNQ2612")
	if err != nil || len(got) != 1 || got[0].Price != 26633.25 {
		t.Fatalf("valid trade was lost: %v %v", got, err)
	}
	if _, err := decodeTicker(line, "US.MNQ2703"); err == nil {
		t.Fatal("a different expiry's trade must not trigger this position")
	}
}

func TestEntireMissingNYSESessionInsideWarmupBlocksSignal(t *testing.T) {
	bars := historicalParityBars(t)
	end := et("2026-12-02 09:45:00")
	if _, err := evaluate(bars, end); err != nil {
		t.Fatalf("control history must evaluate before removing a session: %v", err)
	}
	const missing = "2026-11-23"
	var tested []Bar
	for _, b := range bars {
		if dayKey(b.End) != missing {
			tested = append(tested, b)
		}
	}
	if _, err := evaluate(tested, end); err == nil {
		t.Fatal("an entire missing NYSE session must not silently reseed EMA and change a trade decision")
	}
}
