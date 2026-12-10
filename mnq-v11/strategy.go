package main

import (
	_ "embed"
	"errors"
	"fmt"
	"math"
	"strings"
	"time"
)

const (
	dateLayout = "2006-01-02"
	barSpan    = 15 * time.Minute
	window     = 78
	tickSize   = 0.25
	// 200 RTH bars keep the EMA50 within ~0.2 points of the research recursion.
	// At 104 bars the error reached ~16 points, enough to flip marginal signals.
	minHistory = 200
)

//go:embed sessions.csv
var sessionCSV string

var (
	eastern  = loadEastern()
	sessions = loadSessions()
)

func loadEastern() *time.Location {
	loc, err := time.LoadLocation("America/New_York")
	if err != nil {
		panic(err)
	}
	return loc
}

func loadSessions() map[string]string {
	table := make(map[string]string)
	for _, line := range strings.Fields(sessionCSV) {
		day, closeAt, ok := strings.Cut(line, ",")
		if !ok {
			panic("invalid embedded session calendar")
		}
		table[day] = closeAt
	}
	return table
}

func dayKey(t time.Time) string { return t.In(eastern).Format(dateLayout) }

func at(day, hm string) time.Time {
	t, err := time.ParseInLocation("2006-01-02 15:04", day+" "+hm, eastern)
	if err != nil {
		panic(err)
	}
	return t
}

func nextOpen(t time.Time) (time.Time, error) {
	d := at(dayKey(t), "09:30")
	for range 10 {
		d = d.AddDate(0, 0, 1)
		if sessions[dayKey(d)] != "" {
			return d, nil
		}
	}
	return time.Time{}, errors.New("next cash session beyond calendar")
}

func entryBar(t time.Time) time.Time {
	e := latestEntryBar(t)
	age := t.Sub(e)
	if e.IsZero() || age < 3*time.Second || age > 15*time.Second {
		return time.Time{}
	}
	return e
}

func latestEntryBar(t time.Time) time.Time {
	e := t.In(eastern).Truncate(barSpan)
	day := dayKey(e)
	if sessions[day] != "16:00" || e.Before(at(day, "09:45")) || e.After(at(day, "15:45")) {
		return time.Time{}
	}
	return e
}

func cashSessionOpen(t time.Time) bool {
	day := dayKey(t)
	closeAt := sessions[day]
	return closeAt != "" && !t.Before(at(day, "09:30")) && t.Before(at(day, closeAt))
}

type Bar struct {
	End    time.Time
	Open   float64
	High   float64
	Low    float64
	Close  float64
	Volume float64
}

type Decision struct {
	Bar       time.Time `json:"bar_end"`
	Rule      string    `json:"rule,omitempty"`
	Stop      float64   `json:"stop,omitempty"`
	Close     float64   `json:"close"`
	EMA       float64   `json:"ema50"`
	ATR       float64   `json:"atr14"`
	ORB       bool      `json:"orb"`
	B         bool      `json:"b"`
	BTests    int       `json:"b_tests"`
	Reference float64   `json:"b_reference"`
	Bars      int       `json:"rth_bars"`
}

func orb(day []Bar, ema float64) (bool, float64) {
	if len(day) <= 4 {
		return false, 0
	}
	high, low := day[0].High, day[0].Low
	for _, b := range day[1:4] {
		high, low = max(high, b.High), min(low, b.Low)
	}
	for n, b := range day[4:] {
		if b.Close < low {
			return false, 0
		}
		if b.Close > high {
			return n == len(day)-5 && b.Close > ema, low
		}
	}
	return false, 0
}

func resistance(highs, lows []float64, atr float64) (float64, float64, int) {
	top := 0
	for i, h := range highs {
		if h > highs[top] {
			top = i
		}
	}
	level := highs[top]
	kept := make([]int, 0, 8)
	for j, h := range highs {
		if h < level-0.4*atr || (j != top && (j == 0 || j == len(highs)-1 || h < highs[j-1] || h < highs[j+1])) {
			continue
		}
		if len(kept) == 0 {
			kept = append(kept, j)
			continue
		}
		last := kept[len(kept)-1]
		if j-last >= 3 && minimum(lows[last+1:j]) <= min(highs[last], h)-0.3*atr {
			kept = append(kept, j)
		} else if h > highs[last] {
			kept[len(kept)-1] = j
		}
	}
	var stop float64
	if len(kept) >= 2 {
		stop = minimum(lows[kept[len(kept)-2]+1 : kept[len(kept)-1]])
	}
	return level, stop, len(kept)
}

func minimum(values []float64) float64 {
	out := math.Inf(1)
	for _, v := range values {
		out = min(v, out)
	}
	return out
}

func evaluate(bars []Bar, end time.Time) (Decision, error) {
	history := make([]Bar, 0, len(bars))
	seen := make(map[time.Time]bool)
	for _, b := range bars {
		day := dayKey(b.End)
		// The research series keeps observed bars in this clock window,
		// including CME trading on NYSE holidays and half-days.
		if b.End.After(end) || b.End.Before(at(day, "09:45")) || b.End.After(at(day, "16:00")) {
			continue
		}
		if b.End.Second() != 0 || b.End.Minute()%15 != 0 ||
			(len(history) != 0 && !b.End.After(history[len(history)-1].End)) {
			return Decision{}, errors.New("unsorted, duplicate or misaligned 15-minute bar")
		}
		if len(history) > 0 {
			previous := history[len(history)-1].End
			if dayKey(previous) == day && b.End.Sub(previous) != barSpan {
				return Decision{}, fmt.Errorf("gapped RTH prices before %s", b.End.Format(time.RFC3339))
			}
		}
		seen[b.End] = true
		history = append(history, b)
	}
	n := len(history)
	if n < minHistory || !history[n-1].End.Equal(end) {
		return Decision{}, fmt.Errorf("latest complete bar or %d-bar warmup unavailable (%d RTH bars)", minHistory, n)
	}
	count := 0
	first := history[0].End
	for d := at(dayKey(end), "09:45"); !d.Before(at(dayKey(first), "09:45")); d = d.AddDate(0, 0, -1) {
		closeAt := sessions[dayKey(d)]
		if closeAt == "" {
			continue
		}
		for b := d; !b.After(end) && !b.After(at(dayKey(d), closeAt)); b = b.Add(barSpan) {
			if b.Before(first) {
				continue // The oldest day may start midway through the provider window.
			}
			if !seen[b] {
				return Decision{}, fmt.Errorf("gapped warmup at %s", b.Format(time.RFC3339))
			}
			count++
		}
	}
	if count <= window {
		return Decision{}, errors.New("insufficient verified NYSE-session history")
	}
	ema, atr := history[0].Close, 0.0
	dayStart := n - 1
	for i := 1; i < n; i++ {
		b, p := history[i], history[i-1]
		tr := max(b.High-b.Low, math.Abs(b.High-p.Close), math.Abs(b.Low-p.Close))
		if i <= 14 {
			atr += tr / 14
		} else {
			atr = (13*atr + tr) / 14
		}
		ema += (b.Close - ema) * (2.0 / 51)
		if dayKey(b.End) != dayKey(p.End) && dayKey(b.End) == dayKey(end) {
			dayStart = i
		}
	}
	highs, lows := make([]float64, window), make([]float64, window)
	for i, b := range history[n-1-window : n-1] {
		highs[i], lows[i] = b.High, b.Low
	}
	level, stopB, tests := resistance(highs, lows, atr)
	goORB, stopORB := orb(history[dayStart:], ema)
	last := history[n-1]
	d := Decision{Bar: end, Close: last.Close, EMA: ema, ATR: atr, ORB: goORB,
		B: tests >= 2 && last.Close > level, BTests: tests, Reference: level, Bars: n}
	switch {
	case d.ORB:
		d.Rule, d.Stop = "ORB", stopORB
	case d.B:
		d.Rule, d.Stop = "B", stopB
	}
	return d, nil
}

func exitReason(p PositionState, ticks []Tick, now time.Time) string {
	if p.Reason != "" {
		return p.Reason
	}
	for _, t := range ticks {
		if t.At.Before(p.Opened) || t.At.After(now) {
			continue
		}
		if t.Price <= p.Stop {
			if !p.OpenedVerified && !p.Observed.IsZero() && t.At.Before(p.Observed) {
				return "uncertain_entry_stop"
			}
			return "stop_loss"
		}
		if p.Target > 0 && t.Price >= p.Target {
			return "take_profit"
		}
		if !t.At.Before(p.ExitAt) {
			break
		}
	}
	if !now.Before(p.ExitAt) {
		return "next_open"
	}
	return ""
}
