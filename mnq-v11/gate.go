package main

// Daily SMA200 trend gate (v1.2 candidate standard).
//
// Spec: docs/trend_lab/RULES_TREND_GATE.md. For session D the gate uses only
// completed sessions before D: MNQ main-contract RTH 16:00 closes, roll-adjusted
// with the embedded quarterly excess gaps, and the 200-session simple average.
// UP allows new v1.1 longs; DOWN (or missing/stale data) blocks new entries but
// never touches an existing position.

import (
	_ "embed"
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

//go:embed roll_gaps.csv
var rollGapCSV string

const (
	gateSMA       = 200
	mainSymbol    = "US.MNQmain"
	gateLookback  = 330 * 24 * time.Hour // calendar lookback, covers 200 sessions + holidays
	gateStaleDays = 7
	gateRetry     = 10 * time.Minute
)

type dailyClose struct {
	Day   time.Time
	Close float64
}

type rollGap struct {
	Cutoff time.Time
	Gap    float64
}

type gateState struct {
	Up     bool    `json:"up"`
	Close  float64 `json:"close"`
	SMA    float64 `json:"sma200"`
	Bars   int     `json:"bars"`
	AsOf   string  `json:"as_of,omitempty"`
	Source string  `json:"source,omitempty"`
	Error  string  `json:"error,omitempty"`
}

func loadRollGaps() ([]rollGap, error) {
	r := csv.NewReader(strings.NewReader(strings.TrimSpace(rollGapCSV)))
	rows, err := r.ReadAll()
	if err != nil {
		return nil, err
	}
	var out []rollGap
	for i, row := range rows {
		if i == 0 { // header
			continue
		}
		if len(row) < 2 {
			return nil, fmt.Errorf("roll_gaps row %d malformed", i+1)
		}
		day, err := time.ParseInLocation(dateLayout, strings.TrimSpace(row[0]), eastern)
		if err != nil {
			return nil, err
		}
		gap, err := strconv.ParseFloat(strings.TrimSpace(row[1]), 64)
		if err != nil || math.IsNaN(gap) || math.IsInf(gap, 0) {
			return nil, fmt.Errorf("roll_gaps invalid gap %q", row[1])
		}
		out = append(out, rollGap{Cutoff: at(day.Format(dateLayout), "09:45"), Gap: gap})
	}
	if len(out) == 0 {
		return nil, errors.New("empty roll gap table")
	}
	return out, nil
}

// adjustedDaily adds the cumulative excess roll gaps that fall after each bar.
func adjustedDaily(bars []dailyClose, gaps []rollGap) []dailyClose {
	out := make([]dailyClose, len(bars))
	for i, b := range bars {
		delta := 0.0
		for _, g := range gaps {
			if b.Day.Before(g.Cutoff) {
				delta += g.Gap
			}
		}
		out[i] = dailyClose{Day: b.Day, Close: b.Close + delta}
	}
	return out
}

// computeGate evaluates the gate for a session; bars must be sorted ascending.
func computeGate(bars []dailyClose, gaps []rollGap, now time.Time) (gateState, error) {
	today := at(dayKey(now), "00:00")
	prior := make([]dailyClose, 0, len(bars))
	for _, b := range bars {
		if b.Day.Before(today) {
			prior = append(prior, b)
		}
	}
	if len(prior) < gateSMA {
		return gateState{}, fmt.Errorf("trend gate needs %d daily closes, have %d", gateSMA, len(prior))
	}
	last := prior[len(prior)-1].Day
	if now.Sub(last) > gateStaleDays*24*time.Hour {
		return gateState{}, fmt.Errorf("trend gate daily bars stale since %s", last.Format(dateLayout))
	}
	adj := adjustedDaily(prior, gaps)
	window := adj[len(adj)-gateSMA:]
	sum := 0.0
	for _, b := range window {
		sum += b.Close
	}
	sma := sum / float64(len(window))
	lastClose := adj[len(adj)-1].Close
	return gateState{
		Up:     lastClose > sma, // equality counts as DOWN
		Close:  lastClose,
		SMA:    sma,
		Bars:   len(adj),
		AsOf:   last.Format(dateLayout),
		Source: mainSymbol + " RTH16:00 roll-adj SMA200",
	}, nil
}

// rawHistoryBar is one request-history-kl entry.
type rawHistoryBar struct {
	Time   string  `json:"time"`
	Close  float64 `json:"close_price"`
	Volume float64 `json:"volume"`
	Blank  bool    `json:"is_blank"`
}

// collectRTHCloses keeps the 16:00 RTH close of each session from 15m history.
func collectRTHCloses(bars []rawHistoryBar) []dailyClose {
	byDay := map[string]float64{}
	for _, b := range bars {
		if b.Blank || b.Volume <= 0 || b.Close <= 0 {
			continue
		}
		t, err := time.ParseInLocation("2006-01-02 15:04:05", b.Time, eastern)
		if err != nil {
			continue
		}
		if t.Format("15:04") == "16:00" {
			byDay[t.Format(dateLayout)] = b.Close
		}
	}
	days := make([]string, 0, len(byDay))
	for d := range byDay {
		days = append(days, d)
	}
	sort.Strings(days)
	out := make([]dailyClose, 0, len(days))
	for _, d := range days {
		day, _ := time.ParseInLocation(dateLayout, d, eastern)
		out = append(out, dailyClose{Day: day, Close: byDay[d]})
	}
	return out
}

// RTHDailyCloses pages 15m main-contract history and returns RTH 16:00 closes.
func (a App) RTHDailyCloses(begin, end time.Time) ([]dailyClose, error) {
	const page = 900
	all := make([]rawHistoryBar, 0, 4096)
	start := begin
	for start.Before(end) {
		chunkEnd := start.AddDate(0, 3, 0)
		if chunkEnd.After(end) {
			chunkEnd = end
		}
		key := ""
		for pages := 0; pages < 40; pages++ {
			args := []string{
				"request-history-kl", "--symbol", mainSymbol, "--kl-type", "7", "--rehab-type", "0",
				"--begin-time", start.Format("2006-01-02"), "--end-time", chunkEnd.Format("2006-01-02"),
				"--max-ack-kl-num", strconv.Itoa(page),
			}
			if key != "" {
				args = append(args, "--next-req-key", key)
			}
			var reply struct {
				List []rawHistoryBar `json:"kl_list"`
				Next string          `json:"next_req_key"`
				S2C  struct {
					List []rawHistoryBar `json:"kl_list"`
					Next string          `json:"next_req_key"`
				} `json:"s2c"`
			}
			if err := a.requestHistory(&reply, args...); err != nil {
				return nil, err
			}
			list := reply.List
			if len(list) == 0 {
				list = reply.S2C.List
			}
			next := reply.Next
			if next == "" {
				next = reply.S2C.Next
			}
			all = append(all, list...)
			key = next
			if key == "" {
				break
			}
		}
		start = chunkEnd
	}
	closes := collectRTHCloses(all)
	if len(closes) == 0 {
		return nil, errors.New("daily history returned no RTH closes")
	}
	return closes, nil
}

// trendGate caches the daily gate state; it refreshes at most once per session
// (and every gateRetry after a failure).
type trendGate struct {
	mu      sync.Mutex
	dir     string
	app     App
	gaps    []rollGap
	day     string
	lastTry time.Time
	state   gateState
}

func newTrendGate(dir string, app App) *trendGate {
	gaps, err := loadRollGaps()
	g := &trendGate{dir: dir, app: app, gaps: gaps}
	if err != nil {
		g.state = gateState{Up: false, Error: "roll gap table: " + err.Error()}
	}
	return g
}

func (g *trendGate) State() gateState {
	g.mu.Lock()
	defer g.mu.Unlock()
	return g.state
}

// Refresh recomputes the gate when the session changed or after a failed try.
func (g *trendGate) Refresh(now time.Time) gateState {
	g.mu.Lock()
	defer g.mu.Unlock()
	day := dayKey(now)
	if g.day == day && g.state.Error == "" {
		return g.state
	}
	if g.day == day && now.Sub(g.lastTry) < gateRetry {
		return g.state
	}
	if g.gaps == nil {
		return g.state // embedding failed at construction
	}
	g.lastTry = now
	bars, err := g.app.RTHDailyCloses(now.Add(-gateLookback), now)
	if err == nil {
		g.state, err = computeGate(bars, g.gaps, now)
	}
	if err != nil {
		g.state = gateState{Up: false, Error: err.Error()}
	} else {
		g.day = day
	}
	g.write()
	return g.state
}

func (g *trendGate) write() {
	if g.dir == "" {
		return
	}
	raw, err := json.MarshalIndent(g.state, "", "  ")
	if err != nil {
		return
	}
	_ = os.WriteFile(filepath.Join(g.dir, "trend_gate.json"), append(raw, '\n'), 0600)
}
