package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os/exec"
	"sort"
	"strings"
	"sync"
	"time"
)

type Tape struct {
	mu    sync.Mutex
	items []Tick
	last  Tick
	err   error
	gap   bool
}

var errTapeGap = errors.New("App ticker continuity lost")

func epochTick(timestamp, price float64) (Tick, bool) {
	if !positive(timestamp) || !positive(price) {
		return Tick{}, false
	}
	sec, frac := math.Modf(timestamp)
	return Tick{time.Unix(int64(sec), int64(frac*1e9)).In(eastern), price}, true
}

func decodeTicker(line []byte, contract string) ([]Tick, error) {
	var msg struct {
		Proto int `json:"proto_id"`
		Error string
		Data  struct {
			Security struct {
				Code   string
				Market int
			}
			Tickers []struct {
				Timestamp float64
				Price     float64
			} `json:"tickerList"`
		} `json:"s2c"`
	}
	if err := json.Unmarshal(line, &msg); err != nil {
		return nil, err
	}
	if msg.Error != "" {
		return nil, errors.New(msg.Error)
	}
	if msg.Proto != 3011 {
		return nil, nil
	}
	if msg.Data.Security.Market != 11 || "US."+msg.Data.Security.Code != contract {
		return nil, errors.New("unexpected contract in streaming tape")
	}
	ticks := make([]Tick, 0, len(msg.Data.Tickers))
	for _, q := range msg.Data.Tickers {
		if tick, ok := epochTick(q.Timestamp, q.Price); ok {
			ticks = append(ticks, tick)
		}
	}
	return ticks, nil
}

func (t *Tape) start(ctx context.Context, a App) {
	go func() {
		for ctx.Err() == nil {
			err := t.listen(ctx, a)
			t.mu.Lock()
			t.err = err
			if !t.last.At.IsZero() {
				t.gap = true
			}
			t.mu.Unlock()
			if !sleep(ctx, 2*time.Second) {
				return
			}
		}
	}()
}

func (t *Tape) listen(ctx context.Context, a App) error {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	c := exec.CommandContext(ctx, a.Path, "listen", "--sub-type-list", "ticker", a.Contract)
	out, err := c.StdoutPipe()
	if err != nil {
		return err
	}
	if err = c.Start(); err != nil {
		return err
	}
	s := bufio.NewScanner(out)
	s.Buffer(make([]byte, 64*1024), 2*1024*1024)
	for s.Scan() {
		line := strings.TrimSpace(s.Text())
		if !strings.HasPrefix(line, "{") {
			continue
		}
		ticks, decodeErr := decodeTicker([]byte(line), a.Contract)
		if decodeErr != nil {
			err = decodeErr
			cancel()
			break
		}
		t.add(ticks)
	}
	if s.Err() != nil {
		cancel()
	}
	waitErr := c.Wait()
	if err == nil {
		err = errors.Join(s.Err(), waitErr)
	}
	if err == nil {
		err = errors.New("App ticker stream ended")
	}
	return fmt.Errorf("App ticker stream: %w", err)
}

func (t *Tape) add(ticks []Tick) {
	if len(ticks) == 0 {
		return
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	t.err = nil
	for _, q := range ticks {
		if !q.At.Before(t.last.At) {
			t.last = q
		}
	}
	t.items = append(t.items, ticks...)
	const cap = 16000
	if len(t.items) > cap {
		t.items = t.items[len(t.items)-cap:]
		t.gap = true
	}
}

func (t *Tape) read(drain bool) ([]Tick, Tick, error) {
	t.mu.Lock()
	var ticks []Tick
	last, err := t.last, t.err
	if t.gap {
		err = errors.Join(err, errTapeGap)
	}
	if drain {
		ticks, t.items = t.items, nil
		t.gap = false
	}
	t.mu.Unlock()
	sort.SliceStable(ticks, func(i, j int) bool { return ticks[i].At.Before(ticks[j].At) })
	return ticks, last, err
}
