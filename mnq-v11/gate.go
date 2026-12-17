package main

// Daily SMA200 trend gate (inherited by v1.3 PAPER standard).
//
// Spec: docs/trend_lab/RULES_V1_3.md (inherits v1.2 gate rules).
// For evaluation session D the gate uses only completed NYSE sessions strictly
// before D: the last 200 canonical full sessions (16:00 ET close), each with an
// MNQ main-contract RTH 16:00 close, roll-adjusted by the reviewed gap table.
// UP allows new v1.1 longs; DOWN or UNKNOWN blocks new entries but never touches
// an existing position, whose stop/exit path stays independent of this worker.
//
// The historical fetch runs in a background worker. The trading loop only reads
// an immutable snapshot (atomic pointer), never the network.

import (
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/csv"
	"encoding/hex"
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
	"sync/atomic"
	"time"
)

//go:embed roll_gaps.csv
var rollGapCSV string

//go:embed sessions_full.csv
var sessionsCSV string

//go:embed roll_schedule.csv
var rollScheduleCSV string

const (
	gateSMA          = 200
	mainSymbol       = "US.MNQmain"
	gateLookback     = 310 * 24 * time.Hour
	gateRetry        = 10 * time.Minute
	gateTick         = 10 * time.Second
	gateFetchTimeout = 90 * time.Second
	// request_history_kl is capped at 60 calls / 30 s by the provider.
	historyMinInterval = 700 * time.Millisecond
)

// Artefact versions are derived from the embedded bytes so any edit to the
// calendar or roll table changes the provenance recorded in every snapshot.
var (
	gateCalendarVersion string
	gateRollVersion     string
	gateScheduleVersion string
)

func init() {
	gateCalendarVersion = "cal-" + shortHash(sessionsCSV)
	gateRollVersion = "roll-" + shortHash(rollGapCSV)
	gateScheduleVersion = "sched-" + shortHash(rollScheduleCSV)
}

func shortHash(s string) string {
	h := sha256.Sum256([]byte(s))
	return hex.EncodeToString(h[:])[:16]
}

type dailyClose struct {
	Session   time.Time // NYSE session date at 00:00 ET
	CloseTime time.Time // actual bar end time (must be 16:00:00 ET)
	Close     float64
}

type rollGap struct {
	Cutoff time.Time
	Gap    float64
}

// rollSwitch is one reviewed quarterly main-contract switch.
type rollSwitch struct {
	Date   time.Time
	Status string // reviewed_gap | reviewed_no_gap | pending
}

// gateState is the immutable snapshot published by the gate worker.
type gateState struct {
	Valid           bool      `json:"valid"`
	Up              bool      `json:"up"`
	Session         string    `json:"evaluation_session,omitempty"`
	ExpectedAsOf    string    `json:"expected_as_of,omitempty"`
	ActualAsOf      string    `json:"actual_as_of,omitempty"`
	Close           float64   `json:"close"`
	SMA             float64   `json:"sma200"`
	Delta           float64   `json:"delta"`
	Bars            int       `json:"bars"`
	Reason          string    `json:"reason,omitempty"`
	ComputedAt      time.Time `json:"computed_at,omitempty"`
	DataHash        string    `json:"data_hash,omitempty"`
	CalendarVersion string    `json:"calendar_version,omitempty"`
	RollVersion     string    `json:"roll_version,omitempty"`
	ScheduleVersion string    `json:"schedule_version,omitempty"`
	Generation      uint64    `json:"generation,omitempty"`
	Source          string    `json:"source,omitempty"`
}

func (s gateState) allowed() bool { return s.Valid && s.Session != "" && s.Up }

// gateAllows is the only entry permission check: the snapshot must be valid,
// UP, and evaluated for the session that is current for now. A snapshot from an
// older session never authorises a new session's entry.
func gateAllows(s gateState, now time.Time) bool {
	if !s.Valid || !s.Up || s.Session == "" {
		return false
	}
	cal, err := tradingCalendar()
	if err != nil {
		return false
	}
	session, err := evaluationSession(cal, now)
	if err != nil {
		return false
	}
	return s.Session == session.Format(dateLayout)
}

func loadRollSchedule() ([]rollSwitch, error) {
	r := csv.NewReader(strings.NewReader(strings.TrimSpace(rollScheduleCSV)))
	rows, err := r.ReadAll()
	if err != nil {
		return nil, err
	}
	var out []rollSwitch
	for i, row := range rows {
		if i == 0 {
			continue
		}
		if len(row) < 4 {
			return nil, fmt.Errorf("roll_schedule row %d malformed", i+1)
		}
		day, err := time.ParseInLocation(dateLayout, strings.TrimSpace(row[0]), eastern)
		if err != nil {
			return nil, err
		}
		status := strings.TrimSpace(row[3])
		switch status {
		case "reviewed_gap", "reviewed_no_gap", "pending":
		default:
			return nil, fmt.Errorf("roll_schedule row %d unknown status %q", i+1, status)
		}
		if len(out) > 0 && !day.After(out[len(out)-1].Date) {
			return nil, fmt.Errorf("roll_schedule not strictly increasing at %s", day.Format(dateLayout))
		}
		out = append(out, rollSwitch{Date: day, Status: status})
	}
	if len(out) == 0 {
		return nil, errors.New("empty roll schedule")
	}
	return out, nil
}

func loadRollGaps() ([]rollGap, error) {
	r := csv.NewReader(strings.NewReader(strings.TrimSpace(rollGapCSV)))
	rows, err := r.ReadAll()
	if err != nil {
		return nil, err
	}
	var out []rollGap
	for i, row := range rows {
		if i == 0 {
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
		cutoff := at(day.Format(dateLayout), "09:45")
		if len(out) > 0 && !cutoff.After(out[len(out)-1].Cutoff) {
			return nil, fmt.Errorf("roll_gaps not strictly increasing at %s", day.Format(dateLayout))
		}
		out = append(out, rollGap{Cutoff: cutoff, Gap: gap})
	}
	if len(out) == 0 {
		return nil, errors.New("empty roll gap table")
	}
	return out, nil
}

var (
	calOnce sync.Once
	calList []time.Time
	calErr  error
)

func tradingCalendar() ([]time.Time, error) {
	calOnce.Do(func() { calList, calErr = parseCalendar(sessionsCSV) })
	return calList, calErr
}

func parseCalendar(raw string) ([]time.Time, error) {
	var out []time.Time
	for i, line := range strings.Split(strings.TrimSpace(raw), "\n") {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		parts := strings.Split(line, ",")
		day, err := time.ParseInLocation(dateLayout, strings.TrimSpace(parts[0]), eastern)
		if err != nil {
			return nil, fmt.Errorf("calendar line %d: %w", i+1, err)
		}
		if len(out) > 0 && !day.After(out[len(out)-1]) {
			return nil, fmt.Errorf("calendar line %d not strictly increasing", i+1)
		}
		out = append(out, day)
	}
	if len(out) < gateSMA {
		return nil, fmt.Errorf("calendar has %d sessions, need at least %d", len(out), gateSMA)
	}
	return out, nil
}

// evaluationSession returns the session the gate is evaluated for: the first
// canonical session on/after the ET day of now.
func evaluationSession(cal []time.Time, now time.Time) (time.Time, error) {
	today := at(dayKey(now), "00:00")
	i := sort.Search(len(cal), func(i int) bool { return !cal[i].Before(today) })
	if i >= len(cal) {
		return time.Time{}, fmt.Errorf("calendar does not cover %s", today.Format(dateLayout))
	}
	return cal[i], nil
}

// expectedSessions returns the gateSMA canonical sessions strictly before the
// evaluation session.
func expectedSessions(cal []time.Time, session time.Time) ([]time.Time, error) {
	i := sort.Search(len(cal), func(i int) bool { return !cal[i].Before(session) })
	if i >= len(cal) || !cal[i].Equal(session) {
		return nil, fmt.Errorf("session %s is not in the calendar", session.Format(dateLayout))
	}
	if i < gateSMA {
		return nil, fmt.Errorf("calendar has only %d sessions before %s, need %d", i, session.Format(dateLayout), gateSMA)
	}
	return cal[i-gateSMA : i], nil
}

// checkRollCoverage requires every reviewed quarterly switch inside the 200-day
// window to be represented correctly, and fails closed on any pending switch.
// A switch with reviewed_gap needs exactly one gap row; reviewed_no_gap must not
// have one. windowStart is the first expected session of the window.
func checkRollCoverage(gaps []rollGap, schedule []rollSwitch, windowStart, session time.Time) error {
	if len(gaps) == 0 {
		return errors.New("roll gap table empty")
	}
	// A. every quarterly switch whose switch window could fall inside the 200-day
	// window must have exactly one reviewed schedule record (catches a future
	// quarter that was never registered and a deleted historical record).
	byQuarter := map[string]int{}
	for _, sw := range schedule {
		byQuarter[quarterKey(sw.Date)]++
	}
	for _, expiry := range quarterlyExpiries(windowStart, session) {
		key := quarterKey(expiry)
		if byQuarter[key] == 0 {
			return fmt.Errorf("roll schedule lacks a reviewed record for the %s quarterly switch (expiry %s)",
				key, expiry.Format(dateLayout))
		}
		if byQuarter[key] > 1 {
			return fmt.Errorf("roll schedule has duplicate records for the %s quarterly switch", key)
		}
	}
	// B. every gap row must belong to a reviewed_gap schedule record (orphan gap).
	schedStatus := make(map[string]string, len(schedule))
	for _, sw := range schedule {
		schedStatus[sw.Date.Format(dateLayout)] = sw.Status
	}
	byDay := make(map[string]float64, len(gaps))
	for _, g := range gaps {
		key := g.Cutoff.Format(dateLayout)
		if _, dup := byDay[key]; dup {
			return fmt.Errorf("duplicate roll gap for %s", key)
		}
		if schedStatus[key] != "reviewed_gap" {
			return fmt.Errorf("orphan roll gap for %s (no reviewed_gap schedule record)", key)
		}
		byDay[key] = g.Gap
	}
	for _, sw := range schedule {
		if !sw.Date.After(windowStart) || sw.Date.After(session) {
			continue
		}
		key := sw.Date.Format(dateLayout)
		if sw.Status == "pending" {
			return fmt.Errorf("roll schedule has a pending switch at %s; owner review required", key)
		}
		_, hasGap := byDay[key]
		switch sw.Status {
		case "reviewed_gap":
			if !hasGap {
				return fmt.Errorf("reviewed switch %s is missing from roll_gaps.csv", key)
			}
		case "reviewed_no_gap":
			if hasGap {
				return fmt.Errorf("roll_gaps.csv has an unreviewed gap for switch %s", key)
			}
		}
	}
	firstSwitch := schedule[0].Date
	if !windowStart.After(firstSwitch) {
		return fmt.Errorf("reviewed roll schedule starts at %s, inside the window starting %s",
			firstSwitch.Format(dateLayout), windowStart.Format(dateLayout))
	}
	return nil
}

// quarterKey identifies the quarterly expiry a switch belongs to (year+quarter).
func quarterKey(t time.Time) string {
	return fmt.Sprintf("%dQ%d", t.Year(), (int(t.Month())-1)/3+1)
}

// quarterlyExpiries returns the third-Friday expiries whose switch (expiry-9d ..
// expiry) could intersect (windowStart, session].
func quarterlyExpiries(windowStart, session time.Time) []time.Time {
	var out []time.Time
	start := time.Date(windowStart.Year(), windowStart.Month(), 1, 0, 0, 0, 0, eastern).AddDate(0, -1, 0)
	for m := start; !m.After(session); m = m.AddDate(0, 1, 0) {
		if m.Month()%3 != 0 {
			continue
		}
		expiry := rollDate(m).AddDate(0, 0, 4) // third Friday
		switchEnd := expiry
		switchStart := expiry.AddDate(0, 0, -9)
		if switchStart.After(session) || switchEnd.Before(windowStart) {
			continue
		}
		out = append(out, expiry)
	}
	return out
}

func finite(v float64) bool { return !math.IsNaN(v) && !math.IsInf(v, 0) }

// adjustedDaily adds the cumulative excess roll gaps that fall strictly after
// each bar's real 16:00 close. Comparing close_timestamp (not midnight) with
// the 09:45 cutoff keeps the roll day itself unadjusted.
func adjustedDaily(bars []dailyClose, gaps []rollGap) []dailyClose {
	out := make([]dailyClose, len(bars))
	for i, b := range bars {
		delta := 0.0
		for _, g := range gaps {
			if b.CloseTime.Before(g.Cutoff) {
				delta += g.Gap
			}
		}
		out[i] = dailyClose{Session: b.Session, CloseTime: b.CloseTime, Close: b.Close + delta}
	}
	return out
}

// validateDaily enforces one final 16:00 bar for every expected session, rejects
// conflicting duplicates and invalid values, and ignores CME-only sessions that
// are not NYSE sessions.
func validateDaily(bars []dailyClose, expected []time.Time) (map[string]dailyClose, error) {
	byDay := make(map[string]dailyClose, len(bars))
	for _, b := range bars {
		if b.Session.IsZero() || b.CloseTime.IsZero() {
			return nil, errors.New("daily bar with empty session or close time")
		}
		if !finite(b.Close) || b.Close <= 0 {
			return nil, fmt.Errorf("invalid close %v at %s", b.Close, b.Session.Format(dateLayout))
		}
		if b.CloseTime.Format("15:04:05") != "16:00:00" {
			return nil, fmt.Errorf("bar %s ends at %s, want 16:00:00", b.Session.Format(dateLayout), b.CloseTime.Format("15:04:05"))
		}
		if dayKey(b.CloseTime) != b.Session.Format(dateLayout) {
			return nil, fmt.Errorf("bar session %s does not match close time %s", b.Session.Format(dateLayout), b.CloseTime)
		}
		key := b.Session.Format(dateLayout)
		if prev, ok := byDay[key]; ok {
			if prev.Close != b.Close {
				return nil, fmt.Errorf("conflicting duplicate for %s: %v vs %v", key, prev.Close, b.Close)
			}
			continue
		}
		byDay[key] = b
	}
	out := make(map[string]dailyClose, len(expected))
	for _, s := range expected {
		key := s.Format(dateLayout)
		b, ok := byDay[key]
		if !ok {
			return nil, fmt.Errorf("missing complete session %s", key)
		}
		out[key] = b
	}
	return out, nil
}

// computeGate validates the fetched bars against the canonical calendar and
// returns a valid UP/DOWN snapshot. Any mismatch is an error (= UNKNOWN).
func computeGate(bars []dailyClose, gaps []rollGap, cal []time.Time, now time.Time) (gateState, error) {
	session, err := evaluationSession(cal, now)
	if err != nil {
		return gateState{}, err
	}
	expected, err := expectedSessions(cal, session)
	if err != nil {
		return gateState{}, err
	}
	schedule, err := loadRollSchedule()
	if err != nil {
		return gateState{}, err
	}
	if err := checkRollCoverage(gaps, schedule, expected[0], session); err != nil {
		return gateState{}, err
	}
	byDay, err := validateDaily(bars, expected)
	if err != nil {
		return gateState{}, err
	}
	raw := make([]dailyClose, 0, len(expected))
	h := sha256.New()
	for _, s := range expected {
		key := s.Format(dateLayout)
		b := byDay[key]
		raw = append(raw, b)
	}
	adj := adjustedDaily(raw, gaps)
	for i, b := range raw {
		fmt.Fprintf(h, "%s,%.10f,%.10f\n", b.Session.Format(dateLayout), b.Close, adj[i].Close)
	}
	sum := 0.0
	for _, b := range adj {
		sum += b.Close
	}
	sma := sum / float64(len(adj))
	last := adj[len(adj)-1]
	return gateState{
		Valid:           true,
		Up:              last.Close > sma,
		Session:         session.Format(dateLayout),
		ExpectedAsOf:    expected[len(expected)-1].Format(dateLayout),
		ActualAsOf:      actualAsOf(bars, expected[len(expected)-1]),
		Close:           last.Close,
		SMA:             sma,
		Delta:           last.Close - sma,
		Bars:            len(adj),
		ComputedAt:      now,
		DataHash:        hex.EncodeToString(h.Sum(nil)),
		CalendarVersion: gateCalendarVersion,
		RollVersion:     gateRollVersion,
		ScheduleVersion: gateScheduleVersion,
		Source:          mainSymbol + " RTH16:00 roll-adj SMA200",
	}, nil
}

func actualAsOf(bars []dailyClose, fallback time.Time) string {
	last := time.Time{}
	for _, b := range bars {
		if b.Session.After(last) {
			last = b.Session
		}
	}
	if last.IsZero() {
		last = fallback
	}
	return last.Format(dateLayout)
}

// rawHistoryBar is one request-history-kl entry.
type rawHistoryBar struct {
	Time   string  `json:"time"`
	Close  float64 `json:"close_price"`
	Volume float64 `json:"volume"`
	Blank  bool    `json:"is_blank"`
}

// collectRTHCloses keeps the 16:00 RTH close of each session from 15m history.
// It fails closed on malformed or non-finite values instead of dropping them.
func collectRTHCloses(bars []rawHistoryBar) ([]dailyClose, error) {
	byDay := map[string]dailyClose{}
	for _, b := range bars {
		if b.Blank {
			continue // provider placeholder for future/paused sessions
		}
		t, err := time.ParseInLocation("2006-01-02 15:04:05", b.Time, eastern)
		if err != nil {
			return nil, fmt.Errorf("invalid bar time %q", b.Time)
		}
		if t.Format("15:04") != "16:00" {
			continue
		}
		if b.Volume <= 0 {
			return nil, fmt.Errorf("zero-volume 16:00 bar at %s", b.Time)
		}
		if !finite(b.Close) || b.Close <= 0 {
			return nil, fmt.Errorf("invalid close %v at %s", b.Close, b.Time)
		}
		key := t.Format(dateLayout)
		if prev, ok := byDay[key]; ok {
			if prev.Close != b.Close {
				return nil, fmt.Errorf("conflicting duplicate 16:00 bars for %s", key)
			}
			continue
		}
		byDay[key] = dailyClose{Session: at(key, "00:00"), CloseTime: t, Close: b.Close}
	}
	out := make([]dailyClose, 0, len(byDay))
	for _, b := range byDay {
		out = append(out, b)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Session.Before(out[j].Session) })
	return out, nil
}

// RTHDailyCloses pages 15m main-contract history and returns RTH 16:00 closes.
func (a App) RTHDailyCloses(ctx context.Context, begin, end time.Time) ([]dailyClose, error) {
	const page = 900
	all := make([]rawHistoryBar, 0, 4096)
	start := begin
	requests := 0
	for start.Before(end) {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		chunkEnd := start.AddDate(0, 3, 0)
		if chunkEnd.After(end) {
			chunkEnd = end
		}
		key := ""
		for pages := 0; pages < 40; pages++ {
			if err := ctx.Err(); err != nil {
				return nil, err
			}
			if requests > 0 {
				select {
				case <-ctx.Done():
					return nil, ctx.Err()
				case <-time.After(historyMinInterval):
				}
			}
			requests++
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
			if err := a.requestHistory(ctx, &reply, args...); err != nil {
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
	closes, err := collectRTHCloses(all)
	if err != nil {
		return nil, err
	}
	if len(closes) == 0 {
		return nil, errors.New("daily history returned no RTH closes")
	}
	return closes, nil
}

// gateWorker refreshes the gate off the trading path and publishes immutable
// snapshots. The worker is the only writer; readers use Snapshot().
type gateWorker struct {
	snap atomic.Pointer[gateState]

	fetch func(context.Context, time.Time, time.Time) ([]dailyClose, error)
	cal   []time.Time
	gaps  []rollGap
	dir   string

	retry, tick, fetchTimeout time.Duration
	now                       func() time.Time

	mu                 sync.Mutex
	lastAttemptSession string
	lastAttempt        time.Time
	gen                uint64

	pubMu sync.Mutex
}

func newGateWorker(dir string, fetch func(context.Context, time.Time, time.Time) ([]dailyClose, error)) *gateWorker {
	g := &gateWorker{
		fetch: fetch, dir: dir,
		retry: gateRetry, tick: gateTick, fetchTimeout: gateFetchTimeout,
		now: func() time.Time { return time.Now().In(eastern) },
	}
	g.cal, _ = tradingCalendar()
	g.gaps, _ = loadRollGaps()
	g.snap.Store(&gateState{Valid: false, Up: false, Reason: "gate worker not ready",
		CalendarVersion: gateCalendarVersion, RollVersion: gateRollVersion, ScheduleVersion: gateScheduleVersion})
	return g
}

func (g *gateWorker) Snapshot() gateState {
	if p := g.snap.Load(); p != nil {
		return *p
	}
	return gateState{Valid: false, Up: false, Reason: "gate worker not started"}
}

func (g *gateWorker) Start(ctx context.Context) {
	go func() {
		g.refresh(ctx)
		t := time.NewTicker(g.tick)
		defer t.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-t.C:
				g.refresh(ctx)
			}
		}
	}()
}

func (g *gateWorker) session(now time.Time) (time.Time, error) {
	if len(g.cal) == 0 {
		return time.Time{}, errors.New("calendar unavailable")
	}
	return evaluationSession(g.cal, now)
}

// refresh attempts at most one historical fetch per retry interval per session.
func (g *gateWorker) refresh(ctx context.Context) {
	now := g.now()
	session, err := g.session(now)
	if err != nil {
		g.publish(&gateState{Valid: false, Reason: "calendar: " + err.Error(), ComputedAt: now,
			CalendarVersion: gateCalendarVersion, RollVersion: gateRollVersion, ScheduleVersion: gateScheduleVersion})
		return
	}
	key := session.Format(dateLayout)
	cur := g.Snapshot()
	if cur.Valid && cur.Session == key {
		return
	}
	g.mu.Lock()
	if g.lastAttemptSession == key && now.Sub(g.lastAttempt) < g.retry {
		g.mu.Unlock()
		return
	}
	g.lastAttemptSession = key
	g.lastAttempt = now
	g.gen++
	gen := g.gen
	g.mu.Unlock()

	st := gateState{Valid: false, Session: key, ComputedAt: now, Generation: gen,
		CalendarVersion: gateCalendarVersion, RollVersion: gateRollVersion, ScheduleVersion: gateScheduleVersion}
	fctx, cancel := context.WithTimeout(ctx, g.fetchTimeout)
	defer cancel()
	if g.fetch == nil {
		st.Reason = "fetch function not configured"
	} else if bars, ferr := g.fetch(fctx, session.Add(-gateLookback), now); ferr != nil {
		st.Reason = "fetch: " + ferr.Error()
	} else if ok, cerr := computeGate(bars, g.gaps, g.cal, now); cerr != nil {
		st.Reason = "validate: " + cerr.Error()
	} else {
		ok.ComputedAt = now
		ok.Generation = gen
		st = ok
	}
	g.publish(&st)
}

func (g *gateWorker) publish(st *gateState) {
	g.pubMu.Lock()
	defer g.pubMu.Unlock()
	if old := g.snap.Load(); old != nil && st.Generation != 0 && old.Generation > st.Generation {
		return
	}
	g.snap.Store(st)
	g.write(*st)
}

// write persists the snapshot atomically; failure is surfaced by the caller's
// next Snapshot read but never used to grant entry permission.
func (g *gateWorker) write(st gateState) {
	if g.dir == "" {
		return
	}
	raw, err := json.MarshalIndent(st, "", "  ")
	if err != nil {
		return
	}
	tmp := filepath.Join(g.dir, ".trend_gate.json.tmp")
	final := filepath.Join(g.dir, "trend_gate.json")
	if err := os.WriteFile(tmp, append(raw, '\n'), 0600); err == nil {
		_ = os.Rename(tmp, final)
	}
}

// RefreshOnce performs one synchronous refresh for the doctor preflight. It is
// never called from the trading loop.
func (g *gateWorker) RefreshOnce(ctx context.Context) (gateState, bool) {
	now := g.now()
	session, err := g.session(now)
	if err != nil {
		return gateState{Valid: false, Reason: "calendar: " + err.Error()}, false
	}
	fctx, cancel := context.WithTimeout(ctx, g.fetchTimeout)
	defer cancel()
	st := gateState{Valid: false, Session: session.Format(dateLayout), ComputedAt: now,
		CalendarVersion: gateCalendarVersion, RollVersion: gateRollVersion, ScheduleVersion: gateScheduleVersion}
	bars, ferr := g.fetch(fctx, session.Add(-gateLookback), now)
	if ferr != nil {
		st.Reason = "fetch: " + ferr.Error()
	} else if ok, cerr := computeGate(bars, g.gaps, g.cal, now); cerr != nil {
		st.Reason = "validate: " + cerr.Error()
	} else {
		ok.ComputedAt = now
		ok.CalendarVersion = gateCalendarVersion
		ok.RollVersion = gateRollVersion
		st = ok
	}
	g.publish(&st)
	return st, st.Valid
}
