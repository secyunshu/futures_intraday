package main

import (
	"encoding/csv"
	"io"
	"math"
	"os"
	"strconv"
	"testing"
)

func TestHistoricalV11SignalsMatchIndependentResearchReplay(t *testing.T) {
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
	cases := []struct {
		ts, rule string
		stop     float64
		ema, atr float64
		tests    int
	}{
		{"2026-11-30 09:45:00", "", 0, 25979.17603351, 219.97089540, 2},
		{"2026-11-30 12:15:00", "ORB", 26901.50, 26323.19591140, 166.50754584, 2},
		{"2026-11-30 13:00:00", "B", 26964.75, 26416.01796655, 150.34213856, 3},
		{"2026-12-01 10:00:00", "B", 27072.75, 26737.51070270, 119.35691639, 2},
		{"2026-12-01 11:00:00", "ORB", 27140.50, 26823.46933948, 131.48105318, 1},
		{"2026-12-02 09:45:00", "", 0, 27208.13110659, 86.76525637, 2},
	}
	for _, c := range cases {
		got, err := evaluate(bars, et(c.ts))
		if err != nil {
			t.Fatal(err)
		}
		if got.Rule != c.rule || got.Stop != c.stop || got.BTests != c.tests ||
			math.Abs(got.EMA-c.ema) > 1e-7 || math.Abs(got.ATR-c.atr) > 1e-7 {
			t.Errorf("%s disagrees with independent expected values: %+v", c.ts, got)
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
