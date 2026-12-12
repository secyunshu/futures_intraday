package main

// Env-guarded helper used by the F01 full-history Python/Go gate parity check.
// Not a normal unit test: it dumps Go gate states for a supplied daily-close CSV.

import (
	"encoding/csv"
	"fmt"
	"os"
	"strconv"
	"testing"
	"time"
)

func TestGateHistoryDump(t *testing.T) {
	in := os.Getenv("GATE_HISTORY_DAILY")
	out := os.Getenv("GATE_HISTORY_OUT")
	if in == "" || out == "" {
		t.Skip("set GATE_HISTORY_DAILY and GATE_HISTORY_OUT to run the parity dump")
	}
	f, err := os.Open(in)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil {
		t.Fatal(err)
	}
	bars := make([]dailyClose, 0, len(rows)-1)
	for _, row := range rows[1:] {
		session, err := time.ParseInLocation(dateLayout, row[0], eastern)
		if err != nil {
			t.Fatal(err)
		}
		closeTime, err := time.ParseInLocation("2006-01-02 15:04:05", row[1], eastern)
		if err != nil {
			t.Fatal(err)
		}
		closeV, err := strconv.ParseFloat(row[2], 64)
		if err != nil {
			t.Fatal(err)
		}
		bars = append(bars, dailyClose{Session: session, CloseTime: closeTime, Close: closeV})
	}
	cal, err := tradingCalendar()
	if err != nil {
		t.Fatal(err)
	}
	gaps, err := loadRollGaps()
	if err != nil {
		t.Fatal(err)
	}
	lastData := bars[len(bars)-1].Session
	w, err := os.Create(out)
	if err != nil {
		t.Fatal(err)
	}
	defer w.Close()
	cw := csv.NewWriter(w)
	defer cw.Flush()
	if err := cw.Write([]string{"evaluation_session", "state", "reason", "close", "sma200", "expected_as_of"}); err != nil {
		t.Fatal(err)
	}
	start := at("2020-04-27", "00:00")
	for _, session := range cal {
		if session.Before(start) || session.After(lastData) {
			continue
		}
		st, cerr := computeGate(bars, gaps, cal, at(session.Format(dateLayout), "08:00"))
		state, reason := "UNKNOWN", ""
		if cerr == nil {
			if st.Up {
				state = "UP"
			} else {
				state = "DOWN"
			}
			reason = ""
		} else {
			reason = cerr.Error()
		}
		exp := st.ExpectedAsOf
		if cerr != nil {
			exp = ""
		}
		if err := cw.Write([]string{session.Format(dateLayout), state, reason,
			fmt.Sprintf("%.10f", st.Close), fmt.Sprintf("%.10f", st.SMA), exp}); err != nil {
			t.Fatal(err)
		}
	}
}
