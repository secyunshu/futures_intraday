package main

import (
	"encoding/csv"
	"os"
	"strconv"
	"testing"
	"time"
)

// TestGateFixtureParity compares the Go gate with the independent Python oracle
// over a fixed canonical fixture (WP2/G04). The oracle applies the frozen rule:
// last 200 full sessions < D, 16:00 closes, roll adjustment for close < 09:45.
func TestGateFixtureParity(t *testing.T) {
	daily := readCSV(t, "testdata/gate_daily_fixture.csv")
	expected := readCSV(t, "testdata/gate_expected.csv")
	cal := mustCalendar(t)
	gaps, err := loadRollGaps()
	if err != nil {
		t.Fatal(err)
	}
	bars := make([]dailyClose, 0, len(daily))
	for _, row := range daily {
		session, err := time.ParseInLocation(dateLayout, row["session"], eastern)
		if err != nil {
			t.Fatal(err)
		}
		closeTime, err := time.ParseInLocation("2006-01-02 15:04:05", row["close_time"], eastern)
		if err != nil {
			t.Fatal(err)
		}
		closeV, err := strconv.ParseFloat(row["raw_close"], 64)
		if err != nil {
			t.Fatal(err)
		}
		bars = append(bars, dailyClose{Session: session, CloseTime: closeTime, Close: closeV})
	}
	if len(expected) < 100 {
		t.Fatalf("fixture too small: %d expected days", len(expected))
	}
	for _, row := range expected {
		session, err := time.ParseInLocation(dateLayout, row["evaluation_session"], eastern)
		if err != nil {
			t.Fatal(err)
		}
		now := at(session.Format(dateLayout), "08:00")
		st, err := computeGate(bars, gaps, cal, now)
		if err != nil {
			t.Fatalf("%s: %v", row["evaluation_session"], err)
		}
		wantUp := row["state"] == "UP"
		if st.Up != wantUp || st.Session != row["evaluation_session"] {
			t.Fatalf("%s: state mismatch: got %+v want %s", row["evaluation_session"], st, row["state"])
		}
		for _, num := range []struct {
			name string
			got  float64
			key  string
		}{{"close", st.Close, "close"}, {"sma200", st.SMA, "sma200"}, {"delta", st.Delta, "delta"}} {
			want, err := strconv.ParseFloat(row[num.key], 64)
			if err != nil {
				t.Fatal(err)
			}
			if diff := num.got - want; diff > 1e-6 || diff < -1e-6 {
				t.Fatalf("%s: %s got %.10f want %.10f", row["evaluation_session"], num.name, num.got, want)
			}
		}
		if st.DataHash != row["data_hash"] {
			t.Fatalf("%s: data hash mismatch", row["evaluation_session"])
		}
	}
	t.Logf("parity ok over %d evaluation sessions", len(expected))
}

func readCSV(t *testing.T, path string) []map[string]string {
	t.Helper()
	f, err := os.Open(path)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) < 2 {
		t.Fatalf("%s: empty csv", path)
	}
	out := make([]map[string]string, 0, len(rows)-1)
	for _, row := range rows[1:] {
		m := make(map[string]string, len(rows[0]))
		for i, key := range rows[0] {
			m[key] = row[i]
		}
		out = append(out, m)
	}
	return out
}
