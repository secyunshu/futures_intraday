package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"math"
	"os"
	"os/signal"
	"path/filepath"
	"sort"
	"syscall"
	"time"
)

type Options struct {
	Mode       string
	Dir        string
	Contract   string
	EntryUntil string
	Paper      bool
	ProfitR    float64
	OpenD      string
	App        string
	Contracts  int
	Roll       RollPlan
	PositionID string
	StopPrice  float64
	TrendGate  bool
	HalfFail   bool
}

type Event struct {
	At       time.Time `json:"at"`
	Level    string    `json:"level"`
	Event    string    `json:"event"`
	Strategy string    `json:"strategy"`
	Contract string    `json:"contract,omitempty"`
	Data     any       `json:"data,omitempty"`
}

type Health struct {
	At              time.Time    `json:"at"`
	PID             int          `json:"pid"`
	Strategy        string       `json:"strategy,omitempty"`
	Version         string       `json:"version,omitempty"`
	GitSHA          string       `json:"git_sha,omitempty"`
	RunID           string       `json:"run_id,omitempty"`
	Status          string       `json:"status"`
	Mode            string       `json:"mode"`
	Contract        string       `json:"contract"`
	Paper           bool         `json:"paper"`
	Position        float64      `json:"managed_quantity"`
	Pending         bool         `json:"pending_order"`
	LastBar         time.Time    `json:"last_processed_bar"`
	LastTick        Tick         `json:"last_tick"`
	Tape            string       `json:"ticker_feed"`
	LocalProtection bool         `json:"local_protection_active"`
	TrendGate       *gateState   `json:"trend_gate,omitempty"`
	Safety          *safetyState `json:"safety,omitempty"`
	Watch           *WatchStatus `json:"watch,omitempty"`
	Error           string       `json:"error,omitempty"`
}

func emit(level, name, contract string, data any) {
	_ = json.NewEncoder(os.Stdout).Encode(Event{time.Now().In(eastern), level, name, strategyID, contract, data})
}

func parse() (Options, error) {
	if len(os.Args) < 2 {
		return Options{}, errors.New("usage: mnq-v11 doctor | run | smoke | status | protection-plan [flags]")
	}
	opts := Options{Mode: os.Args[1]}
	var rollTo, rollOn string
	f := flag.NewFlagSet(opts.Mode, flag.ContinueOnError)
	f.StringVar(&opts.Dir, "dir", "./runtime", "state and health directory")
	f.StringVar(&opts.Contract, "contract", "US.MNQ2612", "explicit US.MNQyymm month")
	f.StringVar(&opts.EntryUntil, "entry-until", "2026-12-10", "last entry date in New York")
	f.StringVar(&opts.OpenD, "opend", "127.0.0.1:11112", "loopback OpenD TCP address")
	f.StringVar(&opts.App, "app", appCLI, "Futu desktop app CLI path")
	f.StringVar(&rollTo, "roll-to", "", "next quarterly MNQ contract")
	f.StringVar(&rollOn, "roll-on", "", "official CME roll date in New York")
	f.BoolVar(&opts.Paper, "paper", false, "enable orders on verified US futures paper account")
	f.BoolVar(&opts.TrendGate, "trend-gate", true, "require the MNQ daily SMA200 trend gate for new entries")
	f.BoolVar(&opts.HalfFail, "half-fail", true, "enable v1.3 ORB failure half reduction")
	if opts.Mode == "protection-plan" {
		f.IntVar(&opts.Contracts, "contracts", 1, "quantity for the offline protection preview")
		f.StringVar(&opts.PositionID, "position-id", "", "existing broker position ID for offline preview")
		f.Float64Var(&opts.StopPrice, "stop-price", 0, "tick-aligned fixed stop for offline preview")
	}
	f.Float64Var(&opts.ProfitR, "take-profit-r", 0, "optional profit target in units of initial risk; zero follows v1.1")
	if err := f.Parse(os.Args[2:]); err != nil {
		return opts, err
	}
	if f.NArg() != 0 || !validContract(opts.Contract) || opts.ProfitR < 0 || math.IsNaN(opts.ProfitR) ||
		math.IsInf(opts.ProfitR, 0) || opts.ProfitR > 100 {
		return opts, errors.New("invalid arguments, contract or profit target")
	}
	if opts.Mode == "protection-plan" {
		return opts, nil
	}
	if err := validateCutoff(opts.Contract, opts.EntryUntil); err != nil {
		return opts, err
	}
	roll, err := makeRollPlan(opts.Contract, rollTo, rollOn)
	if err != nil {
		return opts, err
	}
	opts.Roll = roll
	switch opts.Mode {
	case "doctor", "run", "status":
	case "smoke":
		if !opts.Paper {
			return opts, errors.New("smoke requires --paper")
		}
	default:
		return opts, fmt.Errorf("unknown command %q", opts.Mode)
	}
	return opts, nil
}

func validateCutoff(contract, until string) error {
	cutoff, err := time.ParseInLocation(dateLayout, until, eastern)
	expMonth, monthErr := contractMonth(contract)
	if err != nil || monthErr != nil || sessions[until] != "16:00" {
		return errors.New("entry cutoff must be a full session in the embedded calendar")
	}
	roll := rollDate(expMonth)
	exit, err := nextOpen(cutoff)
	if err != nil || !exit.Before(roll) {
		return errors.New("last entry must leave a next cash open before the scheduled roll")
	}
	return nil
}

func acquire(path string) (*os.File, error) {
	f, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return nil, err
	}
	if err = syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		_ = f.Close()
		return nil, fmt.Errorf("another MNQ process holds the execution lock: %w", err)
	}
	return f, nil
}

func main() {
	opts, err := parse()
	if err == nil {
		err = execute(opts)
	}
	if err != nil {
		if errors.Is(err, flag.ErrHelp) {
			return
		}
		emit("error", "command_failed", opts.Contract, err.Error())
		os.Exit(1)
	}
}

func execute(o Options) error {
	if o.Mode == "protection-plan" {
		plan, err := protectionPlan(o.Contract, o.PositionID, o.Contracts, o.StopPrice)
		if err != nil {
			return err
		}
		emit("info", "protection_plan", o.Contract, plan)
		return nil
	}
	quote := App{Path: o.App, Contract: o.Contract}
	broker := &OpenD{Address: o.OpenD, Contract: o.Contract}
	defer broker.Close()
	if o.Mode == "status" {
		var state Health
		raw, err := os.ReadFile(filepath.Join(o.Dir, "health.json"))
		if err != nil {
			return err
		}
		if err := json.Unmarshal(raw, &state); err != nil {
			return err
		}
		if err := json.NewEncoder(os.Stdout).Encode(state); err != nil {
			return err
		}
		if time.Since(state.At) > 12*time.Second {
			return errors.New("heartbeat is stale")
		}
		if state.Error != "" {
			return errors.New(state.Error)
		}
		return nil
	}
	if o.Mode == "doctor" {
		return doctor(quote, broker, o.TrendGate)
	}
	if err := os.MkdirAll(o.Dir, 0700); err != nil {
		return err
	}
	lock, err := acquire("/tmp/mnq_trade.lock")
	if err != nil {
		return err
	}
	defer lock.Close()
	if err := broker.Connect(); err != nil {
		return err
	}
	store := "state.json"
	if o.Mode == "smoke" {
		store = "smoke.json"
		if _, err := os.Stat(filepath.Join(o.Dir, "state.json")); err == nil {
			state, err := loadState(filepath.Join(o.Dir, "state.json"))
			if err != nil || state.Position != nil || state.Pending != nil || state.RepairShort != 0 {
				return errors.New("smoke blocked while strategy state owns an order or position")
			}
		} else if !os.IsNotExist(err) {
			return err
		}
	} else {
		if state, err := loadState(filepath.Join(o.Dir, "smoke.json")); err == nil {
			if state.Position != nil || state.Pending != nil || state.RepairShort != 0 {
				return errors.New("smoke state is unresolved; resume smoke first")
			}
		} else if !os.IsNotExist(err) {
			return err
		}
	}
	var watcher *Watcher
	if o.Mode == "run" {
		watcher = newWatcher(o.Dir)
	}
	e, err := setupEngine(o, broker, filepath.Join(o.Dir, store), watcher)
	if err != nil {
		return err
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if o.Mode == "smoke" {
		return smoke(ctx, o, e, quote)
	}
	return loop(ctx, o, e, quote, broker)
}

func setupEngine(o Options, broker *OpenD, path string, watcher *Watcher) (*Engine, error) {
	s, err := loadState(path)
	if os.IsNotExist(err) {
		s = State{Account: broker.Expected, Contract: o.Contract}
		err = writeJSON(path, s)
	}
	if err != nil {
		return nil, err
	}
	rolled := o.Mode == "run" && o.Roll.To != "" && s.Contract == o.Roll.To
	if s.Account != broker.Expected || (s.Contract != o.Contract && !rolled) {
		return nil, errors.New("state is pinned to a different account or contract")
	}
	if (s.RepairShort != 0 && (!validWireQty(float64(s.RepairShort)) || s.Position != nil)) ||
		(s.Position != nil && (!positive(s.Position.Stop) || s.Position.Opened.IsZero() || !validWireQty(float64(quantity(s.Position.Qty))) ||
			s.Position.ExitAt.IsZero() ||
			(s.Position.HalfFailEligible && (s.Position.Rule != "ORB" || !positive(s.Position.HalfFailL))))) ||
		(s.Pending != nil && (s.Pending.Remark == "" || s.Pending.Since.IsZero() || !validWireQty(float64(quantity(s.Pending.Qty))) ||
			(s.Pending.Side != sideBuy && s.Pending.Side != sideSell))) {
		return nil, errors.New("managed state contains incomplete order or protection data")
	}
	if !o.Paper && (s.Pending != nil || s.Position != nil || s.RepairShort != 0) {
		return nil, errors.New("existing paper orders or positions require --paper for management")
	}
	e := &Engine{Broker: broker, Store: path, State: s, Watch: watcher, HalfFail: o.HalfFail}
	if o.Mode == "run" {
		e.EntryBudget = broker.paperEntryBudget
	}
	e.Emit = func(name string, value any) {
		emit("info", name, e.State.Contract, value)
		if watcher != nil {
			watcher.Observe(name, value)
		}
	}
	return e, nil
}

func doctor(a App, b *OpenD, trendGate bool) error {
	snap, err := b.Snapshot()
	if err != nil {
		return err
	}
	if snap.Position.Qty != 0 {
		return fmt.Errorf("paper start preflight requires a flat MNQ account; %s reports quantity %g", b.Contract, snap.Position.Qty)
	}
	for _, order := range snap.Orders {
		if !terminal(order.Status) {
			return errors.New("paper start preflight found a working MNQ order")
		}
	}
	if err := a.Subscribe(); err != nil {
		return err
	}
	bars, err := a.Bars()
	if err != nil {
		return err
	}
	if len(bars) == 0 {
		return errors.New("App returned no valid bars")
	}
	ticks, err := a.Ticks()
	if err != nil {
		return err
	}
	t, err := fresh(ticks, time.Now())
	if err != nil {
		return err
	}
	budget, err := b.paperEntryBudget(t.Price)
	if err != nil {
		return fmt.Errorf("dynamic entry budget preflight failed: %w", err)
	}
	if _, err = fresh([]Tick{t}, time.Now()); err != nil {
		return fmt.Errorf("dynamic entry quote aged during preflight: %w", err)
	}
	plan, err := planEntry(t, budget)
	if err != nil {
		return err
	}
	if plan.Qty == 0 {
		return errors.New("entry budget preflight does not permit one MNQ contract")
	}
	gateInfo := any(nil)
	if trendGate {
		g := newGateWorker("", a.RTHDailyCloses)
		st, ok := g.RefreshOnce(context.Background())
		if !ok {
			return fmt.Errorf("trend gate preflight failed: %s", st.Reason)
		}
		gateInfo = st
	}
	emit("info", "doctor_pass", a.Contract, map[string]any{
		"account_kind": "US_FUTURES_SIMULATE", "positions": snap.Position, "orders": len(snap.Orders),
		"bars": len(bars), "last_bar": bars[len(bars)-1].End, "last_tick": t,
		"next_cash_open": nextOpenText(time.Now()), "native_protection": false,
		"entry_sizing": plan, "trend_gate": gateInfo,
	})
	return nil
}

func nextOpenText(now time.Time) string {
	t, err := nextOpen(now)
	if err != nil {
		return ""
	}
	return t.Format(time.RFC3339)
}

func sleep(ctx context.Context, d time.Duration) bool {
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-timer.C:
		return true
	}
}

func smoke(ctx context.Context, o Options, e *Engine, a App) error {
	if err := a.Subscribe(); err != nil {
		return err
	}
	if e.State.LastDay != "" && e.State.Pending == nil && e.State.Position == nil {
		return errors.New("a smoke order already reached terminal state; inspect smoke.json and event log")
	}
	deadline := time.Now().Add(90 * time.Second)
	started, bought := e.State.Pending != nil || e.State.Position != nil, e.State.Position != nil
	for time.Now().Before(deadline) {
		now := time.Now().In(eastern)
		if err := e.Reconcile(now); err != nil {
			emit("error", "smoke_reconcile", o.Contract, err.Error())
		} else if !started {
			ticks, err := a.Ticks()
			if err != nil {
				return err
			}
			tick, err := fresh(ticks, time.Now())
			if err != nil {
				return err
			}
			err = e.Enter("smoke", tick.Price-100, 0, time.Now().In(eastern))
			started = e.State.Pending != nil
			if err != nil {
				if !started {
					return err
				}
				emit("error", "smoke_buy_pending", o.Contract, err.Error())
			}
		} else if e.State.Position != nil {
			bought = true
			if e.State.Pending == nil && !now.Before(e.State.ExitRetry) {
				if err := e.Exit("smoke_round_trip", now, true); err != nil {
					emit("error", "smoke_sell_pending", o.Contract, err.Error())
				}
			}
		} else if e.State.Pending == nil {
			if !bought {
				return errors.New("smoke buy completed without a fill")
			}
			emit("info", "smoke_pass", o.Contract, map[string]any{"entry_and_exit_filled": true, "paper_position": 0})
			return nil
		}
		if !sleep(ctx, time.Second) {
			return errors.New("smoke interrupted; inspect state and broker")
		}
	}
	return errors.New("smoke timed out; inspect pending order and resume smoke if still unresolved")
}

type Monitor struct {
	lastSub        time.Time
	lastTick       Tick
	tape           Tape
	via            string
	recoveredEntry bool
	// clock is injectable for integration tests; nil means the wall clock.
	clock func() time.Time
}

func (m *Monitor) clockNow() time.Time {
	if m.clock != nil {
		return m.clock()
	}
	return time.Now().In(eastern)
}

func (m *Monitor) tick(a App) ([]Tick, error) {
	ticks, err := a.Ticks()
	if err != nil && time.Since(m.lastSub) >= 15*time.Second {
		m.lastSub = time.Now()
		if err := a.Subscribe(); err != nil {
			return nil, err
		}
		ticks, err = a.Ticks()
	}
	if len(ticks) > 0 && !ticks[len(ticks)-1].At.Before(m.lastTick.At) {
		m.lastTick = ticks[len(ticks)-1]
	}
	return ticks, err
}

func startMonitor(ctx context.Context, a App) (*Monitor, context.CancelFunc) {
	feed, cancel := context.WithCancel(ctx)
	m := &Monitor{}
	m.tape.start(feed, a)
	return m, cancel
}

func loop(ctx context.Context, o Options, e *Engine, a App, b *OpenD) error {
	if e.State.Contract == o.Roll.To {
		o.Contract, o.EntryUntil = o.Roll.To, o.Roll.Cutoff
	}
	a.Contract, b.Contract = o.Contract, o.Contract
	if err := a.Subscribe(); err != nil {
		emit("error", "subscription_pending", o.Contract, err.Error())
	}
	m, cancelFeed := startMonitor(ctx, a)
	defer func() { cancelFeed() }()
	if e.State.Position != nil {
		if err := e.Latch("restart_unverified_tape"); err != nil {
			return err
		}
	} else if e.State.Pending != nil && e.State.Pending.Side == sideBuy {
		m.recoveredEntry = true
	}
	emit("info", "started", o.Contract, map[string]any{
		"paper_orders": o.Paper, "entry_leverage_limit": entryLeverageLimit,
		"entry_margin_budget": entryMarginBudget, "entry_until": o.EntryUntil,
		"take_profit_r": o.ProfitR, "half_fail": o.HalfFail, "native_stop": false, "roll": o.Roll,
	})
	runID := fmt.Sprintf("%s-%d", time.Now().In(eastern).Format("20060102T150405"), os.Getpid())
	lastSafetyBlocked := false
	var lastStatus, lastError string
	var lastPulse time.Time
	var rollChecked time.Time
	var rollErr error
	var watchStatus *WatchStatus
	var watchAt time.Time
	var equityCh <-chan equityPoint
	spyCh := make(chan []dayClose, 1)
	spyBusy := false
	var gate *gateWorker
	if o.TrendGate {
		gate = newGateWorker(o.Dir, a.RTHDailyCloses)
		gate.Start(ctx)
	}
	if watch := e.Watch; watch != nil {
		ch := make(chan equityPoint, 8)
		// A separate OpenD connection keeps equity polling off the trading socket.
		go watchEquity(ctx, OpenD{Address: b.Address, Contract: b.Contract, Expected: b.Expected}, ch)
		equityCh = ch
	}
	for {
		now := time.Now().In(eastern)
		if watch := e.Watch; watch != nil {
		drain:
			for {
				select {
				case p := <-equityCh:
					watch.recordEquity(p.USD, p.At)
				default:
					break drain
				}
			}
			select {
			case days := <-spyCh:
				spyBusy = false
				if days != nil {
					watch.setSPY(days)
				}
			default:
			}
			if watch.spyDue(now) && !spyBusy {
				spyBusy = true
				path := a.Path
				go func() {
					days, err := fetchSPY(path)
					if err != nil {
						days = nil
					}
					spyCh <- days
				}()
			}
			if now.Sub(watchAt) >= time.Minute {
				st := watch.Snapshot(now)
				watch.writeStatus(st)
				watchStatus = &st
				watchAt = now
			}
		}
		if o.Roll.due(o.Contract, now) && now.Sub(rollChecked) >= 20*time.Second {
			rollChecked = now
			nextQuote := App{Path: a.Path, Contract: o.Roll.To}
			switched, err := e.roll(o.Roll, now, func() error { return nextQuote.readyForRoll(now) })
			rollErr = err
			if switched {
				emit("info", "contract_rolled", e.State.Contract, o.Roll)
				o.Contract, o.EntryUntil = o.Roll.To, o.Roll.Cutoff
				a, b.Contract = nextQuote, nextQuote.Contract
				cancelFeed()
				m, cancelFeed = startMonitor(ctx, a)
			}
		}
		var gateInfo *gateState
		if gate != nil {
			st := gate.Snapshot()
			gateInfo = &st
		}
		status, protected, err := m.cycle(o, e, a, now, gate)
		if status == "entry_cutoff" && rollErr != nil {
			status, err = "rollover_blocked", rollErr
		}
		gateSnap := gateState{Valid: false, Reason: "trend gate disabled"}
		if gate != nil {
			gateSnap = gate.Snapshot()
		}
		safety := buildSafety(now, e, runID, o.TrendGate, gateSnap, protected)
		if safety.Blocked != lastSafetyBlocked {
			lastSafetyBlocked = safety.Blocked
			level := "info"
			if safety.Blocked {
				level = "warn"
			}
			emit(level, "safety_state", o.Contract, safety)
		}
		h := Health{At: time.Now().In(eastern), PID: os.Getpid(), Strategy: strategyID, Version: softwareVersion,
			GitSHA: gitRevision(), RunID: runID, Mode: o.Mode, Status: status,
			Contract: o.Contract, Paper: o.Paper, Pending: e.State.Pending != nil, LastTick: m.lastTick,
			LastBar: e.State.LastBar, Tape: m.via, LocalProtection: protected, TrendGate: gateInfo,
			Safety: &safety, Watch: watchStatus}
		if e.State.Position != nil {
			h.Position = float64(quantity(e.State.Position.Qty))
		}
		if err != nil {
			h.Error = err.Error()
		}
		if err = writeJSON(filepath.Join(o.Dir, "health.json"), h); err != nil {
			emit("error", "heartbeat_write_failed", o.Contract, err.Error())
		}
		if status != lastStatus || h.Error != lastError || now.Sub(lastPulse) >= time.Minute {
			level := "info"
			if h.Error != "" {
				level = "error"
			}
			emit(level, "health", o.Contract, h)
			lastStatus, lastError, lastPulse = status, h.Error, now
		}
		if !sleep(ctx, time.Second) {
			emit("info", "stopped", o.Contract, map[string]any{"paper_position": h.Position, "pending": h.Pending})
			return nil
		}
	}
}

func (m *Monitor) cycle(o Options, e *Engine, a App, now time.Time, gates ...*gateWorker) (string, bool, error) {
	var gate *gateWorker
	if len(gates) > 0 {
		gate = gates[0]
	}
	started := time.Now()
	holding := e.State.Position != nil
	_, last, streamErr := m.tape.read(false)
	if !last.At.IsZero() {
		m.lastTick = last
	}
	e.Quote = m.lastTick.Price
	_, stale := fresh([]Tick{last}, now)
	tapeOK := streamErr == nil && stale == nil
	m.via = "stream"
	if !tapeOK {
		m.via = "stream_unavailable"
	}
	reconcileErr := e.Reconcile(now)
	if p := e.State.Position; p != nil {
		ticks, last, continuity := m.tape.read(true)
		if !last.At.Before(m.lastTick.At) {
			m.lastTick = last
		}
		var err error
		if !tapeOK || !holding {
			// The snapshot also covers the brief interval before the buy fill was read back.
			fallback, fallbackErr := m.tick(a)
			ticks = append(ticks, fallback...)
			sort.SliceStable(ticks, func(i, j int) bool { return ticks[i].At.Before(ticks[j].At) })
			if !tapeOK {
				m.via = "polling_fallback"
				err = fallbackErr
			}
		}
		asOf := now.Add(time.Since(started))
		reason := exitReason(*p, ticks, asOf)
		if reason == "" && m.recoveredEntry {
			reason = "restart_unverified_tape"
		}
		if reason == "" && errors.Is(continuity, errTapeGap) {
			reason = "quote_gap"
		}
		if reason != "" {
			if latchErr := e.Latch(reason); latchErr != nil {
				return "exit_latch_failed", false, latchErr
			}
		}
		m.recoveredEntry = false
		if reconcileErr != nil {
			return "broker_reconcile_blocked", false, reconcileErr
		}
		if e.State.Pending != nil {
			if e.State.Position.Reason != "" {
				return "exit_waiting_for_reconciliation", false, fmt.Errorf(
					"%s is latched while order %s remains pending", e.State.Position.Reason, e.State.Pending.Remark)
			}
			return "position_with_order_pending", false, nil
		}
		_, lastErr := fresh([]Tick{m.lastTick}, asOf)
		quoteErr := errors.Join(err, lastErr)
		if reason := e.State.Position.Reason; reason != "" && !asOf.Before(e.State.ExitRetry) &&
			(quoteErr == nil || reason == "stop_loss" || reason == "uncertain_entry_stop" || cashSessionOpen(asOf)) {
			e.Quote = 0
			if lastErr == nil {
				e.Quote = m.lastTick.Price
			}
			return "closing", false, e.Exit(reason, asOf, false)
		}
		if quoteErr != nil {
			return "quote_unavailable_with_position", false, quoteErr
		}
		if !tapeOK {
			return "position_monitored_polling", e.State.Position.Reason == "", nil
		}
		if half, err := m.reduceOnOrbFailure(a, e, now); err != nil {
			return "half_fail_blocked", false, err
		} else if half {
			if e.State.Pending != nil {
				return "half_fail_submitted", false, nil
			}
			return "half_fail_done", false, nil
		}
		return "position_monitored", e.State.Position.Reason == "", nil
	}
	if reconcileErr != nil {
		return "broker_reconcile_blocked", false, reconcileErr
	}
	if e.State.Pending != nil {
		return "order_pending", false, nil
	}
	m.recoveredEntry = false
	m.tape.read(true)
	if dayKey(now) > o.EntryUntil {
		return "entry_cutoff", false, nil
	}
	if dayKey(now) == e.State.LastDay {
		return "daily_limit", false, nil
	}
	end := entryBar(now)
	if end.IsZero() || !end.After(e.State.LastBar) {
		closed := latestEntryBar(now)
		if !closed.IsZero() && closed.After(e.State.LastBar) && now.Sub(closed) > 15*time.Second {
			return "entry_window_missed", false, fmt.Errorf("no decision for %s before its entry window expired", closed.Format(time.RFC3339))
		}
		return "waiting_for_bar", false, nil
	}
	if !tapeOK {
		return "quote_unavailable", false, errors.Join(streamErr, stale)
	}
	bars, err := a.Bars()
	if err != nil {
		return "bars_unavailable", false, err
	}
	d, err := evaluate(bars, end)
	if err != nil {
		return "awaiting_final_bar", false, err
	}
	next := e.State
	next.LastBar = end
	if err := e.commit(next); err != nil {
		return "signal_persist_failed", false, err
	}
	e.Emit("signal_evaluated", d)
	if d.Rule == "" || !o.Paper {
		return "bar_evaluated", false, nil
	}
	if gate != nil {
		st := gate.Snapshot()
		if !st.Valid {
			return "trend_gate_unknown", false, nil
		}
		if !st.Up {
			return "trend_gate_blocked", false, nil
		}
		if !gateAllows(st, now) {
			return "trend_gate_stale", false, nil
		}
		if sn := buildSafety(now, e, "", true, st, e.State.Position != nil); sn.Blocked {
			// Defence in depth: the same snapshot that health.json exposes must
			// refuse new entries. Position/exit handling already ran above.
			return "entry_interlocked", false, nil
		}
	}
	now = m.clockNow()
	if !entryBar(now).Equal(end) {
		return "entry_window_expired", false, errEntryWindowExpired
	}
	e.EntryQuote = func() (Tick, error) {
		_, tick, err := m.tape.read(false)
		return tick, err
	}
	err = e.enterBefore(d.Rule, d.Stop, o.ProfitR, now, end.Add(15*time.Second))
	if errors.Is(err, errEntryWindowExpired) {
		return "entry_window_expired", false, err
	}
	if errors.Is(err, errEntryRisk) {
		return "entry_risk_blocked", false, err
	}
	return "opening", false, err
}
