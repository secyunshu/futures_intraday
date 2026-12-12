package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"math"
	"os/exec"
	"sort"
	"strings"
	"time"
)

const appCLI = "/Applications/富途牛牛.app/Contents/Frameworks/futuapp-cli.app/Contents/MacOS/futuapp-cli"

type App struct {
	Path     string
	Contract string
	// Timeout overrides the default CLI call timeout. The roll prewarm queries a
	// thin next-month contract and needs more headroom than the trading path.
	Timeout time.Duration
}

type Tick struct {
	At    time.Time `json:"time"`
	Price float64   `json:"price"`
}

type security struct {
	Code   string `json:"code"`
	Market string `json:"market"`
}

func (a App) check(s security) error {
	if s.Market+"."+s.Code != a.Contract {
		return fmt.Errorf("quote identity mismatch: %s.%s", s.Market, s.Code)
	}
	return nil
}

func (a App) request(out any, args ...string) error {
	timeout := a.Timeout
	if timeout <= 0 {
		timeout = 3 * time.Second
	}
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	c := exec.CommandContext(ctx, a.Path, append(args, a.Contract)...)
	buf, err := c.Output()
	if err != nil {
		return fmt.Errorf("app %s: %w", args[0], err)
	}
	line := bytes.TrimSpace(buf)
	if i := bytes.LastIndexByte(line, '\n'); i >= 0 {
		line = line[i+1:]
	}
	var ack struct{ Error string }
	if err = json.Unmarshal(line, &ack); err != nil {
		return fmt.Errorf("app %s invalid response: %w", args[0], err)
	}
	if ack.Error != "" {
		return fmt.Errorf("app %s: %s", args[0], ack.Error)
	}
	return json.Unmarshal(line, out)
}

// requestHistory runs a history call. Unlike request(), the contract is passed
// explicitly inside the arguments (--symbol) instead of being appended.
func (a App) requestHistory(ctx context.Context, out any, args ...string) error {
	timeout := a.Timeout
	if timeout <= 0 {
		timeout = 8 * time.Second
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	c := exec.CommandContext(ctx, a.Path, args...)
	buf, err := c.CombinedOutput()
	if err != nil && len(bytes.TrimSpace(buf)) == 0 {
		return fmt.Errorf("app %s: %w", args[0], err)
	}
	line := bytes.TrimSpace(buf)
	if i := bytes.LastIndexByte(line, '\n'); i >= 0 {
		line = line[i+1:]
	}
	var ack struct{ Error string }
	if err = json.Unmarshal(line, &ack); err != nil {
		return fmt.Errorf("app %s invalid response: %w", args[0], err)
	}
	if ack.Error != "" {
		return fmt.Errorf("app %s: %s", args[0], ack.Error)
	}
	return json.Unmarshal(line, out)
}

func (a App) Subscribe() error {
	var ack struct{}
	return a.request(&ack, "subscribe", "--sub-type-list", "basic,kl_15min,ticker", "--is-sub-or-un-sub")
}

func (a App) Bars() ([]Bar, error) {
	var reply struct {
		Security security
		List     []struct {
			Time   string
			Open   float64 `json:"open_price"`
			High   float64 `json:"high_price"`
			Low    float64 `json:"low_price"`
			Close  float64 `json:"close_price"`
			Volume float64
			Blank  bool `json:"is_blank"`
		} `json:"kl_list"`
	}
	if err := a.request(&reply, "get-kline", "--rehab-type", "0", "--kl-type", "7", "--req-num", "1000"); err != nil {
		return nil, err
	}
	if err := a.check(reply.Security); err != nil {
		return nil, err
	}
	bars := make([]Bar, 0, len(reply.List))
	for _, b := range reply.List {
		if b.Blank || b.Volume <= 0 {
			continue
		}
		end, err := time.ParseInLocation("2006-01-02 15:04:05", b.Time, eastern)
		if err != nil || b.Low <= 0 || b.High < max(b.Open, b.Close, b.Low) || b.Low > min(b.Open, b.Close) {
			return nil, fmt.Errorf("invalid OHLC or timestamp at %q", b.Time)
		}
		bars = append(bars, Bar{end, b.Open, b.High, b.Low, b.Close, b.Volume})
	}
	return bars, nil
}

func (a App) Ticks() ([]Tick, error) {
	var reply struct {
		Security security
		List     []struct {
			Timestamp float64
			Price     float64
		} `json:"ticker_list"`
	}
	if err := a.request(&reply, "get-ticker", "--max-ret-num", "100"); err != nil {
		return nil, err
	}
	if err := a.check(reply.Security); err != nil {
		return nil, err
	}
	ticks := make([]Tick, 0, len(reply.List))
	for _, v := range reply.List {
		if tick, ok := epochTick(v.Timestamp, v.Price); ok {
			ticks = append(ticks, tick)
		}
	}
	sort.SliceStable(ticks, func(i, j int) bool { return ticks[i].At.Before(ticks[j].At) })
	return ticks, nil
}

func positive(v float64) bool { return v > 0 && !math.IsInf(v, 0) }

// quoteMaxAge bounds how old the last trade may be for the trading path. The
// front contract prints several times a second, so anything older than this
// means the stream or the session is not live.
const quoteMaxAge = 10 * time.Second

// rollQuoteMaxAge bounds the prewarm check for the next contract. The next
// quarter trades every 30-90 seconds in thin hours, so the trading threshold
// would reject a perfectly usable contract; two minutes still proves the
// subscription delivers live prints.
const rollQuoteMaxAge = 2 * time.Minute

func fresh(ticks []Tick, now time.Time) (Tick, error) {
	return freshWithin(ticks, now, quoteMaxAge)
}

func freshWithin(ticks []Tick, now time.Time, maxAge time.Duration) (Tick, error) {
	if len(ticks) == 0 {
		return Tick{}, fmt.Errorf("no recent trades")
	}
	t := ticks[len(ticks)-1]
	if t.At.IsZero() || !positive(t.Price) {
		return Tick{}, fmt.Errorf("no recent trades")
	}
	if age := now.Sub(t.At); age > maxAge || age < -time.Second {
		return Tick{}, fmt.Errorf("stale or future quote: %s", age.Round(time.Millisecond))
	}
	return t, nil
}

func validContract(s string) bool {
	if !strings.HasPrefix(s, "US.MNQ") || len(s) != 10 {
		return false
	}
	for _, c := range s[6:] {
		if c < '0' || c > '9' {
			return false
		}
	}
	switch s[8:] {
	case "03", "06", "09", "12":
		return true
	}
	return false
}
