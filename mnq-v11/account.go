package main

import (
	"errors"
	"math"
)

const currencyUSD = 2

// usdEquity reads the paper account's USD net value. It is used only as a
// read-only preflight in doctor; no drawdown logic depends on it.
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
	if math.IsNaN(*reply.Funds.Total) || math.IsInf(*reply.Funds.Total, 0) {
		return 0, errors.New("invalid USD equity value")
	}
	return *reply.Funds.Total, nil
}
