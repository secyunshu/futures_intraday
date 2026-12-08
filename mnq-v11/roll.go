package main

import (
	"errors"
	"fmt"
	"time"
)

type RollPlan struct {
	From   string
	To     string
	On     string
	Cutoff string
}

func contractMonth(contract string) (time.Time, error) {
	if !validContract(contract) {
		return time.Time{}, errors.New("roll requires an explicit MNQ quarter")
	}
	return time.ParseInLocation("0601", contract[6:], eastern)
}

func rollDate(month time.Time) time.Time {
	thirdFriday := month.AddDate(0, 0, (int(time.Friday-month.Weekday())+7)%7+14)
	return thirdFriday.AddDate(0, 0, -4)
}

func makeRollPlan(from, to, on string) (RollPlan, error) {
	if to == "" && on == "" {
		return RollPlan{}, nil
	}
	old, err := contractMonth(from)
	if err != nil {
		return RollPlan{}, err
	}
	next, err := contractMonth(to)
	if err != nil || !next.Equal(old.AddDate(0, 3, 0)) || on != dayKey(rollDate(old)) {
		return RollPlan{}, errors.New("roll must point to the next quarter on the CME roll date")
	}
	nextRoll := rollDate(next)
	candidate := nextRoll.AddDate(0, 0, -1)
	for range 10 {
		if sessions[dayKey(candidate)] == "16:00" {
			exit, err := nextOpen(candidate)
			if err == nil && exit.Before(nextRoll) {
				return RollPlan{From: from, To: to, On: on, Cutoff: dayKey(candidate)}, nil
			}
		}
		candidate = candidate.AddDate(0, 0, -1)
	}
	return RollPlan{}, errors.New("next contract cutoff beyond the loaded sessions")
}

func (p RollPlan) due(contract string, now time.Time) bool {
	return p.To != "" && p.From == contract && !now.Before(at(p.On, "09:00"))
}

func (e *Engine) roll(plan RollPlan, now time.Time, warm func() error) (bool, error) {
	if !plan.due(e.State.Contract, now) || e.State.Position != nil || e.State.Pending != nil {
		return false, nil
	}
	if err := warm(); err != nil {
		return false, err
	}
	if _, err := e.reconcile(now, true); err != nil {
		return false, err
	}
	next := e.State
	next.Contract = plan.To
	next.LastBar, next.ExitRetry = time.Time{}, time.Time{}
	if err := e.commit(next); err != nil {
		return false, err
	}
	return true, nil
}

func (a App) readyForRoll(now time.Time) error {
	// Thin next-month contracts can take longer than the trading-path timeout to
	// answer the ticker query, so this prewarm gets its own budget.
	a.Timeout = 10 * time.Second
	if err := a.Subscribe(); err != nil {
		return err
	}
	ticks, err := a.Ticks()
	if err != nil {
		return err
	}
	// The next contract is thin until volume migrates, so prewarm uses a
	// looser freshness bound than the trading path.
	if _, err = freshWithin(ticks, time.Now(), rollQuoteMaxAge); err != nil {
		return err
	}
	bars, err := a.Bars()
	if err != nil {
		return err
	}
	previous := at(dayKey(now), "16:00")
	for range 10 {
		day := dayKey(previous)
		if sessions[day] == "16:00" && !previous.After(now) {
			_, err := evaluate(bars, previous)
			if err != nil {
				return fmt.Errorf("prewarm %s: %w", a.Contract, err)
			}
			return nil
		}
		previous = previous.AddDate(0, 0, -1)
	}
	return errors.New("no full historical session for next month")
}
