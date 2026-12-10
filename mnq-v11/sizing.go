package main

import (
	"errors"
	"fmt"
	"math"
	"time"
)

const (
	mnqMultiplier      = 2.0
	entryLeverageLimit = 3.5
	entryMarginBudget  = 0.50
	paperOpeningFee    = 1.25      // USD per contract, the locked research assumption.
	maxExactOpenDQty   = 1<<53 - 1 // OpenD represents quantities as doubles.
)

var errEntryRisk = errors.New("entry risk check failed")

type EntryBudget struct {
	Equity        float64 `json:"equity_usd"`
	BuyingPower   float64 `json:"buying_power_usd"`
	InitialMargin float64 `json:"initial_margin_per_contract_usd"`
}

type EntryPlan struct {
	EntryBudget
	Quote       Tick    `json:"quote"`
	Qty         int     `json:"quantity"`
	FeePerLot   float64 `json:"opening_fee_per_contract_usd"`
	Leverage    float64 `json:"estimated_leverage"`
	MarginShare float64 `json:"estimated_margin_and_fee_share"`
}

func validWireQty(qty float64) bool {
	return qty >= 1 && qty <= maxExactOpenDQty && qty == math.Trunc(qty)
}

func planEntry(quote Tick, budget EntryBudget) (EntryPlan, error) {
	if !positive(quote.Price) || !positive(budget.Equity) || !positive(budget.InitialMargin) ||
		!positive(budget.BuyingPower) {
		return EntryPlan{}, errors.New("invalid quote or USD entry budget")
	}
	perLot := budget.InitialMargin + paperOpeningFee
	available := min(entryMarginBudget*budget.Equity, budget.BuyingPower)
	notional := mnqMultiplier * quote.Price
	if !positive(notional) || !positive(perLot) {
		return EntryPlan{}, errors.New("invalid per-contract notional or margin with commission")
	}
	lots := math.Floor(min(entryLeverageLimit*budget.Equity/notional, available/perLot))
	if lots != 0 && !validWireQty(lots) {
		return EntryPlan{}, errors.New("computed quantity cannot be represented by OpenD")
	}
	return EntryPlan{EntryBudget: budget, Quote: quote, Qty: int(lots), FeePerLot: paperOpeningFee,
		Leverage: lots * notional / budget.Equity, MarginShare: lots * perLot / budget.Equity}, nil
}

func (e *Engine) dynamicEntryPlan(now time.Time) (EntryPlan, error) {
	if e.EntryQuote == nil {
		return EntryPlan{}, errors.New("entry quote source unavailable")
	}
	start := time.Now()
	read := func() (Tick, error) {
		q, err := e.EntryQuote()
		if err != nil {
			return Tick{}, err
		}
		return fresh([]Tick{q}, now.Add(time.Since(start)))
	}
	quote, err := read()
	if err != nil {
		return EntryPlan{}, err
	}
	budget, err := e.EntryBudget(quote.Price)
	if err != nil {
		return EntryPlan{}, err
	}
	quote, err = read()
	if err != nil {
		return EntryPlan{}, err
	}
	plan, err := planEntry(quote, budget)
	if err != nil {
		return EntryPlan{}, err
	}
	if plan.Qty == 0 {
		return EntryPlan{}, fmt.Errorf("%s budgets do not permit one contract", e.State.Contract)
	}
	return plan, nil
}
