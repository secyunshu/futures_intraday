package main

import (
	"strings"
	"testing"
	"time"
)

func TestFreshWithinSeparatesTradingFromRollWarmup(t *testing.T) {
	now := time.Date(2026, 12, 8, 9, 0, 0, 0, eastern)
	// A 45s-old print: normal for the next quarter contract, stale for trading.
	ticks := []Tick{{At: now.Add(-45 * time.Second), Price: 26900.25}}

	if _, err := fresh(ticks, now); err == nil || !strings.Contains(err.Error(), "stale") {
		t.Fatalf("trading path must reject a 45s-old print, got %v", err)
	}
	if _, err := freshWithin(ticks, now, rollQuoteMaxAge); err != nil {
		t.Fatalf("roll prewarm must accept a 45s-old print, got %v", err)
	}
}

func TestFreshWithinStillRejectsOldAndFuturePrints(t *testing.T) {
	now := time.Date(2026, 12, 8, 9, 0, 0, 0, eastern)
	for name, at := range map[string]time.Time{
		"too old":   now.Add(-3 * time.Minute),
		"in future": now.Add(5 * time.Second),
	} {
		ticks := []Tick{{At: at, Price: 26900.25}}
		if _, err := freshWithin(ticks, now, rollQuoteMaxAge); err == nil {
			t.Fatalf("%s: expected rejection", name)
		}
	}
}

func TestFreshRejectsEmptyOrInvalidPrints(t *testing.T) {
	now := time.Date(2026, 12, 8, 9, 0, 0, 0, eastern)
	for name, ticks := range map[string][]Tick{
		"empty":      {},
		"zero time":  {{Price: 26900}},
		"zero price": {{At: now, Price: 0}},
	} {
		if _, err := fresh(ticks, now); err == nil {
			t.Fatalf("%s: expected rejection", name)
		}
	}
}
