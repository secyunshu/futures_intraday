package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"strings"
	"time"
)

type BrokerPosition struct {
	Qty      float64 `json:"quantity"`
	Sellable float64 `json:"sellable"`
	Cost     float64 `json:"cost,omitempty"`
}

type BrokerOrder struct {
	ID        string    `json:"order_id"`
	Remark    string    `json:"remark"`
	Side      int       `json:"side"`
	Status    int       `json:"status"`
	Qty       *float64  `json:"requested_quantity,omitempty"`
	FillQty   float64   `json:"fill_quantity"`
	FillPrice float64   `json:"fill_price"`
	Updated   time.Time `json:"updated"`
}

type BrokerSnapshot struct {
	Position BrokerPosition `json:"position"`
	Orders   []BrokerOrder  `json:"orders"`
}

type Broker interface {
	Snapshot() (BrokerSnapshot, error)
	Place(Intent) (string, error)
	Cancel(string) error
}

type freshBroker interface {
	FreshSnapshot() (BrokerSnapshot, error)
}

type historyBroker interface {
	FindOrder(Intent, time.Time) (*BrokerOrder, error)
}

type unsentOrder struct{ cause error }

func (e unsentOrder) Error() string { return e.cause.Error() }
func (e unsentOrder) Unwrap() error { return e.cause }

type Intent struct {
	Side    int       `json:"side"`
	Remark  string    `json:"remark"`
	ID      string    `json:"order_id,omitempty"`
	Rule    string    `json:"rule"`
	Stop    float64   `json:"stop,omitempty"`
	ProfitR float64   `json:"take_profit_r,omitempty"`
	ExitAt  time.Time `json:"exit_at"`
	Since   time.Time `json:"since"`
	Qty     int       `json:"quantity,omitempty"`
	// Ref is the quote the order was sent against; used only for slippage stats.
	Ref       float64    `json:"ref,omitempty"`
	EntryRisk *EntryPlan `json:"entry_risk,omitempty"`
	// HalfFailEligible marks an ORB position entered under v1.3. HalfFailL is
	// the frozen ORB range low used by the two-bar failure test.
	HalfFailEligible bool    `json:"half_fail_eligible,omitempty"`
	HalfFailL        float64 `json:"half_fail_l,omitempty"`
}

type PositionState struct {
	Entry            float64   `json:"entry_price"`
	Stop             float64   `json:"stop_price"`
	Target           float64   `json:"target_price,omitempty"`
	Opened           time.Time `json:"opened"`
	OpenedVerified   bool      `json:"opened_verified,omitempty"`
	Observed         time.Time `json:"first_observed_at,omitempty"`
	ExitAt           time.Time `json:"exit_at"`
	Rule             string    `json:"rule"`
	Reason           string    `json:"exit_reason,omitempty"`
	Qty              int       `json:"quantity,omitempty"`
	HalfFailEligible bool      `json:"half_fail_eligible,omitempty"`
	HalfFailDone     bool      `json:"half_fail_done,omitempty"`
	HalfFailL        float64   `json:"half_fail_l,omitempty"`
	LastHalfBar      time.Time `json:"last_half_bar,omitempty"`
}

type State struct {
	Account     string         `json:"paper_account"`
	Contract    string         `json:"contract"`
	LastDay     string         `json:"last_entry_day,omitempty"`
	LastBar     time.Time      `json:"last_processed_bar"`
	Pending     *Intent        `json:"pending,omitempty"`
	Position    *PositionState `json:"position,omitempty"`
	ExitRetry   time.Time      `json:"exit_retry_after"`
	RepairShort int            `json:"repair_short_quantity,omitempty"`
}

type Engine struct {
	Broker      Broker
	Store       string
	State       State
	Emit        func(string, any)
	EntryQty    int
	HalfFail    bool
	EntryBudget func(float64) (EntryBudget, error)
	EntryQuote  func() (Tick, error)
	// Quote is the latest tick price, recorded for slippage monitoring only.
	Quote float64
	// clock is injectable for integration tests; nil means the wall clock.
	clock func() time.Time
	// Watch records section-9 metrics; nil in tests and non-trading modes.
	Watch *Watcher
	// lastShortFix throttles automatic flattening of an unexpected short.
	lastShortFix time.Time
	lastCancel   time.Time
	historyAt    time.Time
}

func quantity(n int) int {
	// Older one-contract journals did not store a quantity.
	if n == 0 {
		return 1
	}
	return n
}

func loadState(path string) (State, error) {
	raw, err := os.ReadFile(path)
	var s State
	if err == nil {
		err = json.Unmarshal(raw, &s)
	}
	return s, err
}

func writeJSON(path string, value any) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".tmp-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	err = json.NewEncoder(f).Encode(value)
	if err == nil {
		err = f.Sync()
	}
	err = errors.Join(err, f.Close())
	if err == nil {
		err = os.Rename(f.Name(), path)
	}
	if err == nil {
		dir, openErr := os.Open(filepath.Dir(path))
		if openErr != nil {
			return openErr
		}
		err = errors.Join(dir.Sync(), dir.Close())
	}
	return err
}

func (e *Engine) clockNow() time.Time {
	if e.clock != nil {
		return e.clock()
	}
	return time.Now().In(eastern)
}

func (e *Engine) commit(next State) error {
	if err := writeJSON(e.Store, next); err != nil {
		return err
	}
	e.State = next
	return nil
}

func terminal(status int) bool {
	switch status {
	case 3, 11, 14, 15, 21, 22, 23, 24:
		return true
	}
	return false
}

func (e *Engine) Reconcile(now time.Time) error {
	_, err := e.reconcile(now, false)
	return err
}

func (e *Engine) snapshot(fresh bool) (BrokerSnapshot, error) {
	if b, ok := e.Broker.(freshBroker); ok && fresh {
		return b.FreshSnapshot()
	}
	return e.Broker.Snapshot()
}

func (e *Engine) reconcile(now time.Time, fresh bool) (BrokerSnapshot, error) {
	snap, err := e.snapshot(fresh)
	p := e.State.Pending
	if p != nil && p.Side == sideBuy && p.Rule != "short_fix" && snap.Position.Qty > 0 {
		if protectErr := e.observeEntry(*p, snap, now); protectErr != nil {
			return snap, errors.Join(err, protectErr)
		}
	}
	if err != nil {
		return snap, err
	}
	if p == nil && snap.Position.Qty < 0 {
		if snap.Position.Qty != -float64(e.State.RepairShort) {
			return snap, fmt.Errorf("unowned paper short %g; operator reconciliation required", snap.Position.Qty)
		}
		if !fresh {
			return e.reconcile(now, true)
		}
		// Never stack a second flattening order on top of a working one: after a
		// restart the first fix may still be live, and two fills would leave the
		// account long instead of flat.
		for _, o := range snap.Orders {
			if !terminal(o.Status) {
				return snap, fmt.Errorf("unexpected short %g; working MNQ order must settle before repair", snap.Position.Qty)
			}
		}
		if fixErr := e.fixShort(snap.Position, now); fixErr != nil {
			return snap, fixErr
		}
		return snap, fmt.Errorf("unexpected short %g detected; entry blocked until the account is flat", snap.Position.Qty)
	}
	var matching *BrokerOrder
	for _, o := range snap.Orders {
		if p != nil && (o.ID == p.ID && p.ID != "" || o.Remark == p.Remark) {
			if matching != nil || (p.ID != "" && o.ID != p.ID) ||
				(o.Side != 0 && o.Side != p.Side) || o.ID == "" {
				return snap, errors.New("ambiguous broker order identity")
			}
			match := o
			matching = &match
			continue
		}
		if !terminal(o.Status) {
			if strings.HasPrefix(o.Remark, shortFixPrefix) {
				return snap, errors.New("working short repair must settle before further orders")
			}
			return snap, fmt.Errorf("unowned working MNQ order %s (status %d)", o.ID, o.Status)
		}
	}
	if p == nil {
		want := 0
		if e.State.Position != nil {
			want = quantity(e.State.Position.Qty)
		}
		if snap.Position.Qty != float64(want) {
			return snap, fmt.Errorf("paper position %g differs from managed quantity %d", snap.Position.Qty, want)
		}
		if e.State.RepairShort != 0 && snap.Position.Qty == 0 {
			next := e.State
			next.RepairShort = 0
			return snap, e.commit(next)
		}
		return snap, nil
	}
	if matching == nil && now.Sub(p.Since) > 5*time.Second && now.Sub(e.historyAt) >= 12*time.Second {
		if b, ok := e.Broker.(historyBroker); ok {
			e.historyAt = now
			matching, err = b.FindOrder(*p, now)
			if err != nil {
				return snap, fmt.Errorf("order history reconciliation: %w", err)
			}
		}
	}
	if matching == nil {
		if now.Sub(p.Since) > 20*time.Second {
			return snap, fmt.Errorf("unconfirmed order %s; submit is blocked pending account reconciliation", p.Remark)
		}
		return snap, nil
	}
	o := *matching
	if o.ID == "" || (p.ID != "" && p.ID != o.ID) || (o.Side != 0 && o.Side != p.Side) {
		return snap, errors.New("ambiguous historical order identity")
	}
	requested := quantity(p.Qty)
	if o.Qty != nil && *o.Qty != float64(requested) {
		return snap, fmt.Errorf("broker order quantity %g disagrees with journal quantity %d", *o.Qty, requested)
	}
	if o.Status == 24 {
		o.FillQty = 0 // Rolled-back fills do not change the net position.
	}
	if o.FillQty < 0 || o.FillQty > float64(requested) || math.Trunc(o.FillQty) != o.FillQty {
		return snap, fmt.Errorf("unexpected paper fill quantity %g", o.FillQty)
	}
	if !terminal(o.Status) {
		cancelForExit := p.Side == sideBuy && e.State.Position != nil && e.State.Position.Reason != ""
		if (now.Sub(p.Since) > 15*time.Second || cancelForExit) && now.Sub(e.lastCancel) >= 6*time.Second &&
			o.Status != 12 && o.Status != 13 {
			e.lastCancel = now
			if err = e.Broker.Cancel(o.ID); err != nil {
				return snap, err
			}
			e.Emit("cancel_requested", o)
		}
		return snap, nil
	}
	if o.FillQty > 0 && !positive(o.FillPrice) {
		return snap, errors.New("filled order lacks its execution price")
	}
	next := e.State
	if p.Rule == "short_fix" {
		remaining := requested - int(o.FillQty)
		if snap.Position.Qty != -float64(remaining) {
			return snap, errors.New("terminal short repair and observed paper quantity disagree")
		}
		next.RepairShort = remaining
	} else if p.Side == sideBuy {
		if snap.Position.Qty != o.FillQty {
			return snap, errors.New("terminal buy and observed paper quantity disagree")
		}
		if o.FillQty == 0 {
			if next.Position != nil {
				return snap, errors.New("previously observed long disappeared before buy reconciliation")
			}
		} else {
			next.Position = entryPosition(*p, int(o.FillQty), o.FillPrice, firstFillTime(*p, o, now), now, next.Position)
		}
	} else {
		if next.Position == nil {
			return snap, errors.New("terminal sell disagrees with the managed position quantity")
		}
		current := quantity(next.Position.Qty)
		if requested > current || (requested < current && p.Rule != "half_fail") {
			return snap, errors.New("terminal sell disagrees with the managed position quantity")
		}
		remaining := current - int(o.FillQty)
		if snap.Position.Qty < 0 && -snap.Position.Qty <= o.FillQty {
			// Only a reconciled, strategy-owned exit can authorize short repair.
			next.Position = nil
			next.RepairShort = int(-snap.Position.Qty)
		} else if snap.Position.Qty != float64(remaining) {
			return snap, errors.New("terminal sell and observed paper quantity disagree")
		} else if remaining == 0 {
			next.Position = nil
		} else {
			rest := *next.Position
			rest.Qty = remaining
			next.Position = &rest
		}
	}
	next.Pending = nil
	if err = e.commit(next); err != nil {
		return snap, err
	}
	e.Emit("order_terminal", map[string]any{"intent": *p, "order": o, "managed_position": next.Position,
		"exit_overshot": p.Side == sideSell && next.RepairShort != 0})
	if p.EntryRisk != nil && p.Side == sideBuy && o.FillQty > 0 {
		plan := p.EntryRisk
		entryFees := plan.FeePerLot * o.FillQty
		equity := plan.Equity - entryFees
		if positive(equity) {
			leverage := o.FillQty * mnqMultiplier * o.FillPrice / equity
			e.Emit("entry_risk_fill", map[string]any{"quantity": o.FillQty, "fill_price": o.FillPrice,
				"estimated_fill_leverage": leverage, "opening_leverage_limit_exceeded": leverage > entryLeverageLimit,
				"estimated_margin_and_fee_share": (o.FillQty*plan.InitialMargin + entryFees) / plan.Equity})
		}
	}
	return snap, nil
}

func firstFillTime(p Intent, o BrokerOrder, now time.Time) time.Time {
	// A one-lot fill observed before any later order update identifies the
	// first execution. A batched fill or cancellation timestamp cannot.
	if (o.Status == 10 || o.Status == 11) && o.FillQty == 1 && !o.Updated.IsZero() &&
		!o.Updated.Before(p.Since) && !o.Updated.After(now) {
		return o.Updated
	}
	return time.Time{}
}

func entryPosition(p Intent, qty int, fill float64, firstFill, observed time.Time, prior *PositionState) *PositionState {
	pos := &PositionState{Entry: fill, Stop: p.Stop, Opened: p.Since, Observed: observed, ExitAt: p.ExitAt, Rule: p.Rule, Qty: qty,
		HalfFailEligible: p.HalfFailEligible, HalfFailL: p.HalfFailL}
	if positive(fill) {
		pos.Stop = min(p.Stop, fill-2*tickSize)
		if p.ProfitR > 0 {
			pos.Target = math.Ceil((fill+p.ProfitR*(fill-pos.Stop))/tickSize) * tickSize
		}
	}
	if prior != nil {
		pos.Opened = prior.Opened
		pos.OpenedVerified = prior.OpenedVerified
		if !prior.Observed.IsZero() {
			pos.Observed = prior.Observed
		}
		pos.Reason = prior.Reason
		if prior.HalfFailDone {
			pos.HalfFailDone = true
		}
		if !prior.LastHalfBar.IsZero() {
			pos.LastHalfBar = prior.LastHalfBar
		}
	}
	if !pos.OpenedVerified && !firstFill.IsZero() {
		pos.Opened, pos.OpenedVerified = firstFill, true
	}
	return pos
}

func (e *Engine) observeEntry(p Intent, snap BrokerSnapshot, now time.Time) error {
	broker := snap.Position
	if math.Trunc(broker.Qty) != broker.Qty || broker.Qty > float64(quantity(p.Qty)) ||
		p.Since.After(now) || !positive(p.Stop) || p.ExitAt.IsZero() {
		return errors.New("observed quantity cannot be attributed to the pending paper buy")
	}
	prior := e.State.Position
	if prior != nil && broker.Qty < float64(quantity(prior.Qty)) {
		return errors.New("pending buy position unexpectedly decreased")
	}
	var firstFill time.Time
	for _, order := range snap.Orders {
		if order.Side == sideBuy && order.Remark == p.Remark && order.ID != "" &&
			(p.ID == "" || order.ID == p.ID) && order.FillQty <= broker.Qty {
			firstFill = firstFillTime(p, order, now)
			break
		}
	}
	if prior != nil && broker.Qty == float64(quantity(prior.Qty)) && prior.Entry == broker.Cost &&
		(prior.OpenedVerified || firstFill.IsZero()) {
		return nil
	}
	next := e.State
	next.Position = entryPosition(p, int(broker.Qty), broker.Cost, firstFill, now, prior)
	if err := e.commit(next); err != nil {
		return err
	}
	e.Emit("pending_buy_position_observed", next.Position)
	return nil
}

func (e *Engine) Enter(rule string, stop, profitR float64, now time.Time) error {
	return e.enterBefore(rule, stop, profitR, now, time.Time{})
}

var errEntryWindowExpired = errors.New("entry window expired before order submission")

func (e *Engine) enterBefore(rule string, stop, profitR float64, now, deadline time.Time) error {
	started := time.Now()
	if e.State.Pending != nil || e.State.Position != nil || e.State.LastDay == dayKey(now) ||
		!positive(stop) || profitR < 0 || math.IsNaN(profitR) || math.IsInf(profitR, 0) {
		return errors.New("entry blocked by position, daily limit, pending order or invalid risk")
	}
	if _, err := e.reconcile(now, true); err != nil {
		return err
	}
	if !deadline.IsZero() && e.clockNow().After(deadline) {
		return errEntryWindowExpired
	}
	exitAt, err := nextOpen(now)
	if err != nil {
		return err
	}
	lot := e.EntryQty
	ref := e.Quote
	var risk *EntryPlan
	if rule == "smoke" {
		lot = 1
	} else if e.EntryBudget != nil {
		plan, planErr := e.dynamicEntryPlan(now.Add(time.Since(started)))
		if !deadline.IsZero() && e.clockNow().After(deadline) {
			return errEntryWindowExpired
		}
		if planErr != nil {
			return fmt.Errorf("%w: %w", errEntryRisk, planErr)
		}
		lot, ref, risk = plan.Qty, plan.Quote.Price, &plan
	}
	if !validWireQty(float64(lot)) {
		return fmt.Errorf("%w: no valid entry quantity", errEntryRisk)
	}
	intent := Intent{Side: sideBuy, Rule: rule, Stop: stop, ProfitR: profitR, ExitAt: exitAt, Since: now, Qty: lot, Ref: ref, EntryRisk: risk}
	if e.HalfFail && rule == "ORB" && positive(stop) {
		intent.HalfFailEligible = true
		intent.HalfFailL = stop
	}
	next := e.State
	next.LastDay = dayKey(now)
	return e.submit(next, intent, deadline)
}

func (e *Engine) Latch(reason string) error {
	if e.State.Position == nil || e.State.Position.Reason != "" {
		return nil
	}
	next := e.State
	position := *next.Position
	position.Reason = reason
	next.Position = &position
	if err := e.commit(next); err != nil {
		return err
	}
	e.Emit("exit_trigger", position)
	return nil
}

func (e *Engine) Exit(reason string, now time.Time, smoke bool) error {
	if e.State.Pending != nil || e.State.Position == nil || now.Before(e.State.ExitRetry) {
		return errors.New("exit already working, recently attempted, or no managed long")
	}
	if smoke != (e.State.Position.Rule == "smoke") {
		return errors.New("exit mode is inconsistent with position owner")
	}
	if err := e.Latch(reason); err != nil {
		return err
	}
	snap, err := e.reconcile(now, true)
	if err != nil {
		return err
	}
	qty := quantity(e.State.Position.Qty)
	if snap.Position.Qty != float64(qty) || snap.Position.Sellable != float64(qty) {
		return fmt.Errorf("cannot close: broker reports %g sellable", snap.Position.Sellable)
	}
	next := e.State
	next.ExitRetry = now.Add(6 * time.Second)
	return e.submit(next, Intent{Side: sideSell, Rule: next.Position.Reason, Since: now, Qty: qty, Ref: e.Quote}, time.Time{})
}

// ReduceHalf submits the v1.3 HALF_FAIL partial exit: only ORB positions that
// were opened under v1.3, only once, and never at or below the original stop.
// The remaining position keeps its original stop and next-session exit.
func (e *Engine) ReduceHalf(now time.Time) error {
	if !e.HalfFail || e.State.Pending != nil || e.State.Position == nil {
		return errors.New("half-fail reduction blocked by option, pending order or no position")
	}
	p := e.State.Position
	if p.Rule != "ORB" || !p.HalfFailEligible || p.HalfFailDone || p.Reason != "" ||
		!positive(p.HalfFailL) {
		return errors.New("half-fail reduction is not available for this position")
	}
	// The research rule gives the original stop priority over the reduction:
	// a next-bar open at or through the stop is a full stop, never a half exit.
	if !positive(e.Quote) || e.Quote <= p.Stop {
		return errors.New("half-fail reduction blocked by stop priority")
	}
	qty := quantity(p.Qty)
	if qty < 2 {
		next := e.State
		pos := *next.Position
		pos.HalfFailDone = true
		next.Position = &pos
		return e.commit(next)
	}
	snap, err := e.reconcile(now, true)
	if err != nil {
		return err
	}
	half := qty / 2
	if snap := e.State.Position; snap == nil || snap.HalfFailDone ||
		snap.Qty != qty {
		return errors.New("half-fail reduction state changed during reconciliation")
	}
	if snap.Position.Qty != float64(qty) || snap.Position.Sellable < float64(half) {
		return fmt.Errorf("cannot reduce half: broker reports qty=%g sellable=%g", snap.Position.Qty, snap.Position.Sellable)
	}
	next := e.State
	pos := *next.Position
	pos.HalfFailDone = true
	next.Position = &pos
	return e.submit(next, Intent{Side: sideSell, Rule: "half_fail", Since: now, Qty: half, Ref: e.Quote}, time.Time{})
}

func (e *Engine) submit(next State, i Intent, deadline time.Time) error {
	if i.Remark == "" {
		i.Remark = fmt.Sprintf("mnq11-%d-%d", i.Side, i.Since.UnixNano())
	}
	next.Pending = &i
	prior := e.State
	if err := e.commit(next); err != nil {
		return err
	}
	if i.Side == sideBuy && !deadline.IsZero() && e.clockNow().After(deadline) {
		return errors.Join(errEntryWindowExpired, e.commit(prior))
	}
	e.Emit("order_intent", i)
	id, err := e.Broker.Place(i)
	if err != nil {
		var unsent unsentOrder
		if errors.As(err, &unsent) {
			next.Pending = nil
			if commitErr := e.commit(next); commitErr != nil {
				return errors.Join(err, commitErr)
			}
			e.Emit("order_not_sent", i)
			return err
		}
		return fmt.Errorf("order acknowledgement unconfirmed for %s: %w", i.Remark, err)
	}
	i.ID = id
	next.Pending = &i
	if err = e.commit(next); err != nil {
		return err
	}
	e.Emit("order_ack", i)
	return nil
}

// shortFixPrefix marks the automatic buy that closes an unexpected short.
const shortFixPrefix = "mnq11-fix-"

// fixShort journals the correction separately from strategy-entry accounting.
func (e *Engine) fixShort(pos BrokerPosition, now time.Time) error {
	if !validWireQty(-pos.Qty) {
		return fmt.Errorf("short quantity %g is outside the automated paper repair bounds", pos.Qty)
	}
	qty := int(-pos.Qty)
	// Emit at most once per cooldown: reconcile runs about once a second and an
	// unthrottled event would flood the journal while the fix is working.
	if now.Sub(e.lastShortFix) < 30*time.Second {
		return nil
	}
	e.Emit("unexpected_short", map[string]any{"broker_quantity": pos.Qty, "fix_quantity": qty})
	e.lastShortFix = now
	intent := Intent{Side: sideBuy, Rule: "short_fix", Since: now, Qty: qty, Ref: e.Quote,
		Remark: fmt.Sprintf("%s%d", shortFixPrefix, now.UnixNano())}
	if err := e.submit(e.State, intent, time.Time{}); err != nil {
		return fmt.Errorf("flattening short: %w", err)
	}
	e.Emit("short_fix_submitted", intent)
	return nil
}
