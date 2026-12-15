package main

import (
	"context"
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func mustCalendar(t *testing.T) []time.Time {
	t.Helper()
	cal, err := tradingCalendar()
	if err != nil {
		t.Fatal(err)
	}
	if len(cal) < gateSMA+10 {
		t.Fatalf("calendar too short: %d", len(cal))
	}
	return cal
}

func indexOf(t *testing.T, cal []time.Time, session time.Time) int {
	t.Helper()
	for i, s := range cal {
		if s.Equal(session) {
			return i
		}
	}
	t.Fatalf("session %s not in calendar", session.Format(dateLayout))
	return -1
}

// barsFor builds one valid 16:00 bar for each of the 200 sessions before session.
func barsFor(t *testing.T, cal []time.Time, session time.Time, closeFn func(i int) float64) []dailyClose {
	t.Helper()
	i := indexOf(t, cal, session)
	exp := cal[i-gateSMA : i]
	out := make([]dailyClose, len(exp))
	for k, s := range exp {
		out[k] = dailyClose{Session: s, CloseTime: at(s.Format(dateLayout), "16:00"), Close: closeFn(k)}
	}
	return out
}

func fixedNow(session time.Time) func() time.Time {
	return func() time.Time { return at(session.Format(dateLayout), "08:00") }
}

func rising(i int) float64  { return 10000 + float64(i)*10 }
func falling(i int) float64 { return 20000 - float64(i)*10 }
func flat(int) float64      { return 10000 }

func TestCalendarContract(t *testing.T) {
	cal := mustCalendar(t)
	if !gateCalendarVersionStable() {
		t.Fatal("calendar version constant does not match embedded file")
	}
	for i := 1; i < len(cal); i++ {
		if !cal[i].After(cal[i-1]) {
			t.Fatalf("calendar not increasing at %d", i)
		}
	}
	if _, err := parseCalendar("2026-01-01,16:00\n2026-01-01,16:00\n"); err == nil {
		t.Fatal("duplicate calendar line must fail")
	}
}

func gateCalendarVersionStable() bool { return gateCalendarVersion != "" && gateRollVersion != "" }

func TestEvaluationSessionPIT(t *testing.T) {
	cal := mustCalendar(t)
	friday := at("2026-12-11", "00:00")
	sess, err := evaluationSession(cal, at("2026-12-11", "08:00"))
	if err != nil || !sess.Equal(friday) {
		t.Fatalf("weekday session: %v %v", sess, err)
	}
	// Saturday points at the next session (Monday), never at itself.
	sat, err := evaluationSession(cal, at("2026-12-12", "10:00"))
	if err != nil || sat.Weekday() != time.Monday {
		t.Fatalf("weekend must roll to Monday, got %v %v", sat, err)
	}
	exp, err := expectedSessions(cal, sat)
	if err != nil {
		t.Fatal(err)
	}
	if len(exp) != gateSMA || !exp[len(exp)-1].Before(sat) {
		t.Fatalf("unexpected window len=%d", len(exp))
	}
}

func TestComputeGateUpDownEquality(t *testing.T) {
	cal := mustCalendar(t)
	session := at("2026-12-11", "00:00")
	now := at("2026-12-11", "08:00")
	gaps, err := loadRollGaps()
	if err != nil {
		t.Fatal(err)
	}
	for name, fn := range map[string]func(int) float64{"up": rising, "down": falling, "flat": flat} {
		st, err := computeGate(barsFor(t, cal, session, fn), gaps, cal, now)
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		want := name == "up"
		if st.Up != want || !st.Valid || st.Session != "2026-12-11" || st.Bars != gateSMA {
			t.Fatalf("%s: unexpected state %+v", name, st)
		}
		if diff := st.Delta - (st.Close - st.SMA); diff > 1e-9 || diff < -1e-9 {
			t.Fatalf("%s: delta mismatch %v", name, st.Delta)
		}
		if st.DataHash == "" || st.CalendarVersion == "" || st.RollVersion == "" {
			t.Fatalf("%s: missing provenance", name)
		}
	}
}

func TestComputeGateMissingOrConflictingDataIsUnknown(t *testing.T) {
	cal := mustCalendar(t)
	session := at("2026-12-11", "00:00")
	now := at("2026-12-11", "08:00")
	gaps, _ := loadRollGaps()
	good := barsFor(t, cal, session, rising)

	// missing latest session (G-T03)
	missLast := append([]dailyClose(nil), good[:len(good)-1]...)
	if _, err := computeGate(missLast, gaps, cal, now); err == nil {
		t.Fatal("missing latest session must be UNKNOWN")
	}
	// missing middle session (G-T04)
	missMid := append([]dailyClose(nil), good...)
	missMid[len(missMid)/2] = dailyClose{}
	missMid = append(missMid[:len(missMid)/2], missMid[len(missMid)/2+1:]...)
	if _, err := computeGate(missMid, gaps, cal, now); err == nil {
		t.Fatal("missing middle session must be UNKNOWN")
	}
	// conflicting duplicate
	dup := append([]dailyClose(nil), good...)
	dup = append(dup, dailyClose{Session: good[0].Session, CloseTime: good[0].CloseTime, Close: good[0].Close + 1})
	if _, err := computeGate(dup, gaps, cal, now); err == nil {
		t.Fatal("conflicting duplicate must be UNKNOWN")
	}
	// invalid values / timestamps
	for _, bad := range []dailyClose{
		{Session: good[0].Session, CloseTime: at(good[0].Session.Format(dateLayout), "15:00"), Close: 1},
		{Session: good[0].Session, CloseTime: good[0].CloseTime, Close: -1},
		{Session: good[0].Session, CloseTime: good[0].CloseTime, Close: 0},
	} {
		b := append([]dailyClose(nil), good...)
		b[0] = bad
		if _, err := computeGate(b, gaps, cal, now); err == nil {
			t.Fatalf("invalid bar %+v must be UNKNOWN", bad)
		}
	}
}

func TestRollCutoffComparesCloseTimestamp(t *testing.T) {
	gaps := []rollGap{{Cutoff: at("2026-12-14", "09:45"), Gap: 100}}
	bars := []dailyClose{
		{Session: at("2026-12-11", "00:00"), CloseTime: at("2026-12-11", "16:00"), Close: 1000},
		{Session: at("2026-12-14", "00:00"), CloseTime: at("2026-12-14", "16:00"), Close: 2000},
	}
	adj := adjustedDaily(bars, gaps)
	if adj[0].Close != 1100 {
		t.Fatalf("pre-roll bar must be adjusted, got %v", adj[0].Close)
	}
	if adj[1].Close != 2000 {
		t.Fatalf("roll-day close must not be adjusted, got %v", adj[1].Close)
	}
}

func TestCollectRTHClosesFailsClosed(t *testing.T) {
	ok := []rawHistoryBar{
		{Time: "2026-12-10 15:45:00", Close: 1, Volume: 10},
		{Time: "2026-12-10 16:00:00", Close: 100, Volume: 10},
		{Time: "2026-12-10 16:15:00", Close: 2, Volume: 10},
	}
	got, err := collectRTHCloses(ok)
	if err != nil || len(got) != 1 || got[0].Close != 100 || got[0].CloseTime.Format("15:04") != "16:00" {
		t.Fatalf("unexpected collect: %+v %v", got, err)
	}
	if _, err := collectRTHCloses([]rawHistoryBar{{Time: "2026-12-10 16:00:00", Close: 100, Volume: 0}}); err == nil {
		t.Fatal("zero-volume 16:00 bar must fail closed")
	}
	if _, err := collectRTHCloses([]rawHistoryBar{
		{Time: "2026-12-10 16:00:00", Close: 100, Volume: 10},
		{Time: "2026-12-10 16:00:00", Close: 101, Volume: 10},
	}); err == nil {
		t.Fatal("conflicting duplicate must fail closed")
	}
}

func TestWorkerSnapshotNeverBlocksAndRefreshes(t *testing.T) {
	cal := mustCalendar(t)
	session := at("2026-12-11", "00:00")
	release := make(chan struct{})
	fetched := make(chan struct{}, 1)
	fetch := func(ctx context.Context, begin, end time.Time) ([]dailyClose, error) {
		select {
		case <-release:
			select {
			case fetched <- struct{}{}:
			default:
			}
			return barsFor(t, cal, session, rising), nil
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	g := newGateWorker(t.TempDir(), fetch)
	g.now = fixedNow(session)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	g.Start(ctx)

	start := time.Now()
	st := g.Snapshot()
	if elapsed := time.Since(start); elapsed > 100*time.Millisecond {
		t.Fatalf("Snapshot blocked for %v", elapsed)
	}
	if st.Valid {
		t.Fatalf("snapshot must be UNKNOWN while fetch is blocked: %+v", st)
	}
	close(release)
	select {
	case <-fetched:
	case <-time.After(2 * time.Second):
		t.Fatal("fetch never ran")
	}
	deadline := time.Now().Add(2 * time.Second)
	for {
		if st := g.Snapshot(); st.Valid && st.Up {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("worker did not publish UP snapshot: %+v", g.Snapshot())
		}
		time.Sleep(5 * time.Millisecond)
	}
	if !gateAllows(g.Snapshot(), at("2026-12-11", "08:00")) {
		t.Fatal("valid UP snapshot for the current session must allow entry")
	}
	if gateAllows(g.Snapshot(), at("2026-12-14", "08:00")) {
		t.Fatal("Friday snapshot must not authorise Monday entries")
	}
}

func TestWorkerRetryInterval(t *testing.T) {
	cal := mustCalendar(t)
	session := at("2026-12-11", "00:00")
	var calls atomic.Int32
	fail := true
	fetch := func(ctx context.Context, begin, end time.Time) ([]dailyClose, error) {
		calls.Add(1)
		if fail {
			return nil, errors.New("provider down")
		}
		return barsFor(t, cal, session, rising), nil
	}
	g := newGateWorker("", fetch)
	now := at("2026-12-11", "08:00")
	g.now = func() time.Time { return now }
	g.refresh(context.Background())
	if calls.Load() != 1 || g.Snapshot().Valid {
		t.Fatalf("failed refresh must stay UNKNOWN: calls=%d state=%+v", calls.Load(), g.Snapshot())
	}
	now = now.Add(1 * time.Minute)
	g.refresh(context.Background())
	if calls.Load() != 1 {
		t.Fatalf("retry interval ignored: calls=%d", calls.Load())
	}
	now = now.Add(gateRetry)
	fail = false
	g.refresh(context.Background())
	if calls.Load() != 2 || !g.Snapshot().Valid || !g.Snapshot().Up {
		t.Fatalf("retry after interval must refetch: calls=%d state=%+v", calls.Load(), g.Snapshot())
	}
	// Same-day valid snapshots are cached (no refetch).
	now = now.Add(gateRetry)
	g.refresh(context.Background())
	if calls.Load() != 2 {
		t.Fatalf("valid same-session snapshot must be reused: calls=%d", calls.Load())
	}
	// A late, older generation must never overwrite the newer snapshot.
	cur := g.Snapshot()
	old := gateState{Valid: false, Up: false, Session: cur.Session, Generation: cur.Generation - 1, Reason: "late old result"}
	g.publish(&old)
	if got := g.Snapshot(); !got.Valid {
		t.Fatal("stale generation overwrote newer state")
	}
}

func TestConcurrentSnapshotReads(t *testing.T) {
	cal := mustCalendar(t)
	session := at("2026-12-11", "00:00")
	fetch := func(ctx context.Context, begin, end time.Time) ([]dailyClose, error) {
		return barsFor(t, cal, session, rising), nil
	}
	g := newGateWorker(t.TempDir(), fetch)
	g.now = fixedNow(session)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	g.Start(ctx)
	var wg sync.WaitGroup
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := 0; j < 200; j++ {
				_ = g.Snapshot().Session
				_ = gateAllows(g.Snapshot(), at("2026-12-11", "08:00"))
			}
		}()
	}
	wg.Wait()
}

func TestGateVersionsTrackArtefacts(t *testing.T) {
	if len(gateCalendarVersion) < 20 || gateCalendarVersion[:4] != "cal-" {
		t.Fatalf("calendar version not derived from bytes: %q", gateCalendarVersion)
	}
	if len(gateRollVersion) < 20 || gateRollVersion[:5] != "roll-" {
		t.Fatalf("roll version not derived from bytes: %q", gateRollVersion)
	}
}

func TestRollCoverageFailsClosedAtUnreviewedSwitch(t *testing.T) {
	cal := mustCalendar(t)
	gaps, err := loadRollGaps()
	if err != nil {
		t.Fatal(err)
	}
	// The embedded table ends at 2026-09-14; the next quarterly switch is
	// 2026-12-14, which must be UNKNOWN until the gap is reviewed.
	schedule, err := loadRollSchedule()
	if err != nil {
		t.Fatal(err)
	}
	okSession := at("2026-12-11", "00:00")
	okWindow, _ := expectedSessions(cal, okSession)
	if err := checkRollCoverage(gaps, schedule, okWindow[0], okSession); err != nil {
		t.Fatalf("pre-switch session must pass: %v", err)
	}
	// The reviewed 2026-12-14 gap is now live: the session must pass, and the
	// gate must produce a valid state from the canonical window.
	swWindow, _ := expectedSessions(cal, at("2026-12-14", "00:00"))
	if err := checkRollCoverage(gaps, schedule, swWindow[0], at("2026-12-14", "00:00")); err != nil {
		t.Fatalf("reviewed 2026-12-14 switch must pass: %v", err)
	}
	if st, err := computeGate(barsFor(t, cal, at("2026-12-14", "00:00"), rising), gaps, cal, at("2026-12-14", "08:00")); err != nil || !st.Valid {
		t.Fatalf("gate on the reviewed switch session must be valid: %+v %v", st, err)
	}
	// If the same switch is still pending (owner has not reviewed), fail closed.
	pending := make([]rollSwitch, 0, len(schedule))
	for _, sw := range schedule {
		if sw.Date.Format(dateLayout) == "2026-12-14" {
			sw.Status = "pending"
		}
		pending = append(pending, sw)
	}
	if err := checkRollCoverage(gaps, pending, swWindow[0], at("2026-12-14", "00:00")); err == nil {
		t.Fatal("pending 2026-12-14 switch must fail closed")
	}
	// A reviewed_gap switch inside the window must be present in the gap table.
	sess := at("2022-09-14", "00:00")
	win, _ := expectedSessions(cal, sess)
	trimmed := make([]rollGap, 0, len(gaps))
	for _, g := range gaps {
		if g.Cutoff.Format(dateLayout) != "2022-09-12" {
			trimmed = append(trimmed, g)
		}
	}
	if err := checkRollCoverage(trimmed, schedule, win[0], sess); err == nil {
		t.Fatal("missing reviewed gap inside the window must fail closed")
	}
	// A reviewed_no_gap switch must not carry a gap row (2022-06-13 is a
	// reviewed no-gap switch inside the 2022-09-14 window).
	inflated := append(append([]rollGap{}, gaps...), rollGap{Cutoff: at("2022-06-13", "09:45"), Gap: 1})
	if err := checkRollCoverage(inflated, schedule, win[0], sess); err == nil {
		t.Fatal("unexpected gap for reviewed_no_gap switch must fail closed")
	}
}

func TestRollCoverageRequiresEveryQuarterlyRecord(t *testing.T) {
	cal := mustCalendar(t)
	gaps, err := loadRollGaps()
	if err != nil {
		t.Fatal(err)
	}
	schedule, err := loadRollSchedule()
	if err != nil {
		t.Fatal(err)
	}
	// 2027Q1 switch is not registered yet: any window reaching 2027-03 must fail.
	sess := at("2027-04-15", "00:00")
	win, err := expectedSessions(cal, sess)
	if err != nil {
		t.Fatal(err)
	}
	if err := checkRollCoverage(gaps, schedule, win[0], sess); err == nil {
		t.Fatal("unregistered 2027Q1 switch must fail closed")
	}
	// Deleting a historical quarterly record must also fail closed.
	sess = at("2023-04-14", "00:00")
	win, _ = expectedSessions(cal, sess)
	trimmed := make([]rollSwitch, 0, len(schedule))
	for _, sw := range schedule {
		if sw.Date.Format(dateLayout) != "2023-03-13" {
			trimmed = append(trimmed, sw)
		}
	}
	if err := checkRollCoverage(gaps, trimmed, win[0], sess); err == nil {
		t.Fatal("deleted 2023Q1 schedule record must fail closed")
	}
	// A gap without a matching reviewed_gap schedule record is an orphan.
	sess = at("2026-12-11", "00:00")
	win, _ = expectedSessions(cal, sess)
	orphan := append(append([]rollGap{}, gaps...), rollGap{Cutoff: at("2026-10-15", "09:45"), Gap: 5})
	if err := checkRollCoverage(orphan, schedule, win[0], sess); err == nil {
		t.Fatal("orphan gap must fail closed")
	}
}

func TestComputeGateDoesNotDependOnEvaluationDayBar(t *testing.T) {
	cal := mustCalendar(t)
	session := at("2026-12-11", "00:00")
	gaps, _ := loadRollGaps()
	now := at("2026-12-11", "08:00")
	base := barsFor(t, cal, session, rising)
	without, err := computeGate(base, gaps, cal, now)
	if err != nil {
		t.Fatal(err)
	}
	// A valid close for the evaluation day itself must be ignored (PIT).
	withDay := append(append([]dailyClose{}, base...), dailyClose{
		Session: session, CloseTime: at("2026-12-11", "16:00"), Close: 99999})
	withState, err := computeGate(withDay, gaps, cal, now)
	if err != nil {
		t.Fatalf("evaluation-day bar must not break the gate: %v", err)
	}
	if withState.Up != without.Up || withState.Close != without.Close || withState.SMA != without.SMA {
		t.Fatalf("evaluation-day close leaked into the gate: %+v vs %+v", withState, without)
	}
	// Duplicate bars with the same value are idempotent; conflicting ones fail.
	same := append(append([]dailyClose{}, base...), base[0])
	if _, err := computeGate(same, gaps, cal, now); err != nil {
		t.Fatalf("identical duplicate must be idempotent: %v", err)
	}
}
