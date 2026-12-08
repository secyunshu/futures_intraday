package main

import (
	"context"
	"errors"
	"math"
	"time"
)

const (
	currencyUSD     = 2
	drawdownPercent = 15
	equityPoll      = 15 * time.Second
	maxEquityAge    = 30 * time.Second
)

var (
	errDrawdownHalted    = errors.New("portfolio drawdown breaker latched; opening disabled")
	errEquityUnavailable = errors.New("fresh USD account equity unavailable; opening disabled")
)

type EquityState struct {
	PeakUSD    float64   `json:"peak_usd"`
	LatestUSD  float64   `json:"latest_usd"`
	ObservedAt time.Time `json:"observed_at"`
	HaltedAt   time.Time `json:"halted_at,omitzero"`
}

func (e *Engine) recordEquity(usd float64, now time.Time) error {
	e.equityReady = false
	if math.IsNaN(usd) || math.IsInf(usd, 0) || math.Abs(usd) > 1e12 || now.IsZero() {
		return errors.New("invalid paper account equity sample")
	}
	usd = math.Round(usd*100) / 100
	next := e.State
	previous := e.State.Equity
	current := &EquityState{LatestUSD: usd, ObservedAt: now}
	if previous != nil {
		*current = *previous
		if !now.After(current.ObservedAt) {
			return errors.New("out-of-order paper account equity sample")
		}
		current.LatestUSD, current.ObservedAt = usd, now
	}
	current.PeakUSD = max(current.PeakUSD, usd)
	peak := int64(math.Round(current.PeakUSD * 100))
	value := int64(math.Round(usd * 100))
	tripped := current.HaltedAt.IsZero() && (value <= 0 || value*100 <= peak*(100-drawdownPercent))
	if tripped {
		current.HaltedAt = now
	}
	next.Equity = current
	if err := e.commit(next); err != nil {
		if tripped {
			// Keep the breach effective in memory even if its first fsync failed.
			e.State.Equity = current
		}
		return err
	}
	e.equityReady = true
	if tripped {
		e.Emit("drawdown_halted", current)
	}
	return nil
}

func (e *Engine) entryRisk(now time.Time) error {
	if !e.EquityGuard {
		return nil
	}
	eq := e.State.Equity
	if eq != nil && !eq.HaltedAt.IsZero() {
		return errDrawdownHalted
	}
	if !e.equityReady || eq == nil || now.Before(eq.ObservedAt) || now.Sub(eq.ObservedAt) > maxEquityAge {
		return errEquityUnavailable
	}
	return nil
}

func (b *OpenD) usdEquity() (float64, error) {
	if err := b.Connect(); err != nil {
		return 0, err
	}
	var reply struct {
		Header TradeHeader
		Funds  struct {
			Total    *float64 `json:"totalAssets"`
			Currency *int
		}
	}
	err := b.request(2101, map[string]any{"header": b.header, "refreshCache": true, "currency": currencyUSD}, &reply)
	if err != nil {
		return 0, err
	}
	if reply.Header != b.header || reply.Funds.Total == nil ||
		reply.Funds.Currency == nil || *reply.Funds.Currency != currencyUSD {
		return 0, errors.New("unverified USD equity response for the paper account")
	}
	return *reply.Funds.Total, nil
}

type equitySample struct {
	usd float64
	at  time.Time
	err error
}

func equityFeed(ctx context.Context, source OpenD) <-chan equitySample {
	out := make(chan equitySample)
	go func() {
		defer close(out)
		defer source.Close()
		for ctx.Err() == nil {
			usd, err := source.usdEquity()
			sample := equitySample{usd: usd, at: time.Now().In(eastern), err: err}
			select {
			case <-ctx.Done():
				return
			case out <- sample:
			}
			if !sleep(ctx, equityPoll) {
				return
			}
		}
	}()
	return out
}
