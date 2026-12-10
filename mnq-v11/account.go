package main

import (
	"errors"
	"math"
	"strings"
)

const currencyUSD = 2

func (b *OpenD) usdEquity() (float64, error) {
	budget, err := b.usdFunds()
	return budget.Equity, err
}

func (b *OpenD) usdFunds() (EntryBudget, error) {
	if err := b.Connect(); err != nil {
		return EntryBudget{}, err
	}
	var reply struct {
		Header TradeHeader
		Funds  struct {
			Total    *float64 `json:"totalAssets"`
			Currency *int
			Power    *float64
		}
	}
	err := b.request(2101, map[string]any{"header": b.header, "refreshCache": true, "currency": currencyUSD}, &reply)
	if err != nil {
		return EntryBudget{}, err
	}
	if reply.Header != b.header || reply.Funds.Total == nil ||
		reply.Funds.Currency == nil || *reply.Funds.Currency != currencyUSD {
		return EntryBudget{}, errors.New("unverified USD equity response for the paper account")
	}
	if math.IsNaN(*reply.Funds.Total) || math.IsInf(*reply.Funds.Total, 0) {
		return EntryBudget{}, errors.New("invalid USD equity value")
	}
	budget := EntryBudget{Equity: *reply.Funds.Total}
	if reply.Funds.Power != nil {
		budget.BuyingPower = *reply.Funds.Power
	}
	return budget, nil
}

func (b *OpenD) paperEntryBudget(price float64) (EntryBudget, error) {
	if !positive(price) {
		return EntryBudget{}, errors.New("invalid MNQ margin query quote")
	}
	budget, err := b.usdFunds()
	if err != nil {
		return EntryBudget{}, err
	}
	if !positive(budget.Equity) || !positive(budget.BuyingPower) {
		return EntryBudget{}, errors.New("positive USD equity and buying power required")
	}
	var reply struct {
		Header     TradeHeader
		MaxTrdQtys struct {
			LongRequiredIM *float64
		}
	}
	if err := b.request(2111, map[string]any{"header": b.header, "orderType": orderMarket,
		"code": strings.TrimPrefix(b.Contract, "US."), "price": price, "secMarket": usTradeSecMarket}, &reply); err != nil {
		return EntryBudget{}, err
	}
	if reply.Header != b.header || reply.MaxTrdQtys.LongRequiredIM == nil || !positive(*reply.MaxTrdQtys.LongRequiredIM) {
		return EntryBudget{}, errors.New("unverified opening initial margin for the paper contract")
	}
	budget.InitialMargin = *reply.MaxTrdQtys.LongRequiredIM
	return budget, nil
}
