package main

import (
	"errors"
	"math"
	"strconv"
)

type restProtectionOrder struct {
	Code        string `json:"code"`
	PositionID  string `json:"position_id"`
	Side        string `json:"side"`
	Qty         string `json:"qty"`
	OrderType   string `json:"order_type"`
	TimeInForce string `json:"time_in_force"`
	AuxPrice    string `json:"aux_price,omitempty"`
}

type restProtectionPlan struct {
	Submitted bool                `json:"submitted"`
	Status    string              `json:"status"`
	Stop      restProtectionOrder `json:"overnight_stop_candidate"`
	Exit      restProtectionOrder `json:"scheduled_exit_candidate"`
}

func protectionPlan(contract, positionID string, qty int, stop float64) (restProtectionPlan, error) {
	id, err := strconv.ParseUint(positionID, 10, 64)
	if err != nil || id == 0 || strconv.FormatUint(id, 10) != positionID {
		return restProtectionPlan{}, errors.New("an explicit REST position_id is required")
	}
	if !validContract(contract) || qty < 1 || !positive(stop) || stop > 1e7 ||
		math.Trunc(stop/tickSize) != stop/tickSize {
		return restProtectionPlan{}, errors.New("invalid MNQ month, open quantity or tick-aligned stop price")
	}
	exit := restProtectionOrder{Code: contract, PositionID: positionID, Side: "SELL",
		Qty: strconv.Itoa(qty), OrderType: "MARKET", TimeInForce: "DAY"}
	protect := exit
	protect.OrderType, protect.TimeInForce = "STOP", "GTC"
	protect.AuxPrice = strconv.FormatFloat(stop, 'f', 2, 64)
	return restProtectionPlan{Status: "offline_preview_unverified_live", Stop: protect, Exit: exit}, nil
}
