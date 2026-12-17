package main

import "time"

// halfFailReady reports whether the two most recent completed RTH bars after
// the ORB entry both closed strictly below the frozen range low. The second
// return value is false when the current bar end is not yet present, so the
// caller can retry inside the 3–15 second bar-close window instead of
// permanently marking a delayed bar as checked.
func halfFailReady(bars []Bar, end, opened time.Time, level float64) (ready bool, present bool) {
	if !positive(level) {
		return false, true
	}
	var kept []Bar
	for _, b := range bars {
		if b.End.After(end) || !b.End.After(opened) {
			continue
		}
		if dayKey(b.End) != dayKey(end) {
			continue
		}
		if b.End.Before(at(dayKey(b.End), "09:45")) || b.End.After(at(dayKey(b.End), "16:00")) {
			continue
		}
		kept = append(kept, b)
	}
	if len(kept) == 0 || !kept[len(kept)-1].End.Equal(end) {
		return false, false
	}
	if len(kept) < 2 {
		return false, true
	}
	last, prev := kept[len(kept)-1], kept[len(kept)-2]
	if last.End.Sub(prev.End) != barSpan {
		return false, true
	}
	return last.Close < level-1e-6 && prev.Close < level-1e-6, true
}

// reduceOnOrbFailure is called only from the managed-position branch after
// stop/exit checks. It submits at most one HALF_FAIL order at the next bar
// open and never reduces a position at or below its original stop.
func (m *Monitor) reduceOnOrbFailure(a App, e *Engine, now time.Time) (bool, error) {
	p := e.State.Position
	if p == nil || !e.HalfFail || !p.HalfFailEligible || p.HalfFailDone || p.Rule != "ORB" ||
		p.Reason != "" || !positive(p.HalfFailL) || dayKey(now) != dayKey(p.Opened) {
		return false, nil
	}
	end := entryBar(now)
	if end.IsZero() || !end.After(p.Opened) || end.Equal(p.LastHalfBar) {
		return false, nil
	}
	if !positive(m.lastTick.Price) || m.lastTick.Price <= p.Stop {
		return false, nil
	}
	bars, err := a.Bars()
	if err != nil {
		return false, err
	}
	ready, present := halfFailReady(bars, end, p.Opened, p.HalfFailL)
	if !present {
		return false, nil
	}
	if ready {
		if err := e.ReduceHalf(now); err != nil {
			return false, err
		}
		return true, nil
	}
	next := e.State
	pos := *next.Position
	pos.LastHalfBar = end
	next.Position = &pos
	return false, e.commit(next)
}
