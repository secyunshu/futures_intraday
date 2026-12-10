package main

import (
	"bytes"
	"crypto/sha1"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net"
	"strconv"
	"strings"
	"time"
)

const (
	paperEnvironment = 0
	usPaperFutures   = 11
	futuresAccount   = 3
	futuresCategory  = 2
	usTradeSecMarket = 2
	orderMarket      = 2
	sideBuy          = 1
	sideSell         = 2
)

type TradeHeader struct {
	Env     int    `json:"trdEnv"`
	Account string `json:"accID"`
	Market  int    `json:"trdMarket"`
}

type wireOrder struct {
	ID        string `json:"orderIDEx"`
	Code      string
	Side      int `json:"trdSide"`
	Remark    string
	Status    int `json:"orderStatus"`
	Qty       *float64
	FillQty   float64 `json:"fillQty"`
	FillPrice float64 `json:"fillAvgPrice"`
	Updated   float64 `json:"updateTimestamp"`
}

type wireOrders struct {
	Header TradeHeader
	List   []wireOrder `json:"orderList"`
}

func (o wireOrder) local() BrokerOrder {
	updated := time.Time{}
	if o.Updated > 0 {
		updated = time.UnixMilli(int64(o.Updated * 1000))
	}
	return BrokerOrder{ID: o.ID, Remark: o.Remark, Side: o.Side, Status: o.Status, Qty: o.Qty,
		FillQty: o.FillQty, FillPrice: o.FillPrice, Updated: updated}
}

type OpenD struct {
	Address   string
	Contract  string
	Expected  string
	conn      net.Conn
	connID    string
	serial    uint32
	orderSeq  uint32
	header    TradeHeader
	refreshAt time.Time
}

type remoteError struct {
	Proto   uint32
	Type    int
	Code    int
	Message string
}

func (e remoteError) Error() string {
	return fmt.Sprintf("OpenD %d failed (result %d, code %d): %s", e.Proto, e.Type, e.Code, e.Message)
}

func (b *OpenD) Close() {
	if b.conn != nil {
		_ = b.conn.Close()
		b.conn = nil
	}
}

func (b *OpenD) Connect() error {
	if b.conn != nil {
		return nil
	}
	host, _, err := net.SplitHostPort(b.Address)
	if err != nil || host != "127.0.0.1" || !validContract(b.Contract) {
		return fmt.Errorf("OpenD must be loopback with an explicit MNQ month")
	}
	if b.conn, err = net.DialTimeout("tcp", b.Address, 2*time.Second); err != nil {
		return err
	}
	var init struct {
		User string `json:"loginUserID"`
		Conn string `json:"connID"`
	}
	err = b.request(1001, map[string]any{
		"clientVer": 100, "clientID": "mnq-v11-go", "recvNotify": false, "pushProtoFmt": 1,
	}, &init)
	if err == nil {
		err = b.identify(init.User)
	}
	if err != nil {
		b.Close()
		return err
	}
	b.connID = init.Conn
	b.refreshAt = time.Time{}
	return nil
}

func (b *OpenD) identify(user string) error {
	if n, _ := strconv.ParseUint(user, 10, 64); n == 0 {
		return fmt.Errorf("OpenD is missing a logged-in user")
	}
	var reply struct {
		Accounts []struct {
			ID     string `json:"accID"`
			Env    *int   `json:"trdEnv"`
			Type   int    `json:"simAccType"`
			Status int    `json:"accStatus"`
			Auth   []int  `json:"trdMarketAuthList"`
		} `json:"accList"`
	}
	if err := b.request(2001, map[string]any{"userID": user, "trdCategory": futuresCategory}, &reply); err != nil {
		return err
	}
	eligible := make([]string, 0, 1)
	for _, a := range reply.Accounts {
		account, err := strconv.ParseUint(a.ID, 10, 64)
		if err != nil || account == 0 || a.Env == nil || *a.Env != paperEnvironment ||
			a.Type != futuresAccount || a.Status != 0 {
			continue
		}
		for _, market := range a.Auth {
			if market == usPaperFutures && (b.Expected == "" || b.Expected == a.ID) {
				eligible = append(eligible, a.ID)
			}
		}
	}
	if len(eligible) != 1 {
		return fmt.Errorf("expected one verified US futures paper account, found %d", len(eligible))
	}
	b.Expected = eligible[0]
	b.header = TradeHeader{paperEnvironment, eligible[0], usPaperFutures}
	return nil
}

func (b *OpenD) request(proto uint32, params any, out any) error {
	body, err := json.Marshal(struct {
		Params any `json:"c2s"`
	}{params})
	if err != nil {
		return err
	}
	b.serial++
	packet := make([]byte, 44+len(body))
	copy(packet, "FT")
	binary.LittleEndian.PutUint32(packet[2:6], proto)
	packet[6] = 1
	binary.LittleEndian.PutUint32(packet[8:12], b.serial)
	binary.LittleEndian.PutUint32(packet[12:16], uint32(len(body)))
	digest := sha1.Sum(body)
	copy(packet[16:36], digest[:])
	copy(packet[44:], body)
	if err = b.conn.SetDeadline(time.Now().Add(3 * time.Second)); err == nil {
		_, err = io.Copy(b.conn, bytes.NewReader(packet))
	}
	if err != nil {
		b.Close()
		return err
	}
	for range 16 {
		h := make([]byte, 44)
		if _, err = io.ReadFull(b.conn, h); err != nil {
			break
		}
		size := binary.LittleEndian.Uint32(h[12:16])
		if string(h[:2]) != "FT" || size > 8<<20 {
			err = fmt.Errorf("invalid OpenD frame")
			break
		}
		raw := make([]byte, int(size))
		if _, err = io.ReadFull(b.conn, raw); err != nil {
			break
		}
		digest = sha1.Sum(raw)
		if !bytes.Equal(h[16:36], digest[:]) {
			err = fmt.Errorf("OpenD response digest mismatch")
			break
		}
		if binary.LittleEndian.Uint32(h[8:12]) != b.serial ||
			binary.LittleEndian.Uint32(h[2:6]) != proto {
			continue
		}
		if h[6] != 1 {
			err = fmt.Errorf("OpenD response format is %d, expected JSON", h[6])
			break
		}
		var r struct {
			Type *int            `json:"retType"`
			Code int             `json:"errCode"`
			Msg  string          `json:"retMsg"`
			Data json.RawMessage `json:"s2c"`
		}
		if err = json.Unmarshal(raw, &r); err != nil {
			break
		}
		if r.Type == nil {
			err = fmt.Errorf("OpenD response has no retType")
			break
		}
		if *r.Type != 0 {
			return remoteError{Proto: proto, Type: *r.Type, Code: r.Code, Message: r.Msg}
		}
		if out == nil {
			return nil
		}
		return json.Unmarshal(r.Data, out)
	}
	b.Close()
	if err == nil {
		err = fmt.Errorf("OpenD matching reply not received")
	}
	return err
}

func (b *OpenD) Snapshot() (BrokerSnapshot, error) {
	return b.snapshot(false)
}

func (b *OpenD) FreshSnapshot() (BrokerSnapshot, error) {
	return b.snapshot(true)
}

func (b *OpenD) snapshot(force bool) (BrokerSnapshot, error) {
	var state BrokerSnapshot
	if err := b.Connect(); err != nil {
		return state, err
	}
	refresh := force || time.Since(b.refreshAt) >= 8*time.Second
	if refresh {
		b.refreshAt = time.Now()
	}
	params := map[string]any{"header": b.header, "refreshCache": refresh}
	var pos struct {
		Header TradeHeader
		List   []struct {
			Code     string
			Qty      float64
			Sellable float64 `json:"canSellQty"`
			Side     *int    `json:"positionSide"`
			Avg      float64 `json:"averageCostPrice"`
			Cost     float64 `json:"costPrice"`
		} `json:"positionList"`
	}
	if err := b.request(2102, params, &pos); err != nil {
		return state, err
	}
	if pos.Header != b.header {
		return state, fmt.Errorf("unexpected position account in response")
	}
	contract := strings.TrimPrefix(b.Contract, "US.")
	for _, p := range pos.List {
		if !strings.HasPrefix(p.Code, "MNQ") || p.Qty == 0 {
			continue
		}
		qty := math.Abs(p.Qty)
		if p.Code != contract || p.Side == nil || !validWireQty(qty) || state.Position.Qty != 0 {
			return state, fmt.Errorf("unexpected MNQ position in paper account: %s quantity %g", p.Code, qty)
		}
		if *p.Side == 1 && math.Abs(p.Sellable) <= qty && math.Trunc(p.Sellable) == p.Sellable {
			state.Position = BrokerPosition{Qty: -qty}
			continue
		}
		if *p.Side != 0 || p.Qty < 0 || !(p.Sellable >= 0 && p.Sellable <= qty) || math.Trunc(p.Sellable) != p.Sellable {
			return state, fmt.Errorf("invalid MNQ position direction or available quantity for %s", p.Code)
		}
		cost := p.Avg
		if !positive(cost) {
			cost = p.Cost
		}
		state.Position = BrokerPosition{Qty: p.Qty, Sellable: p.Sellable, Cost: cost}
	}
	var orders wireOrders
	if err := b.request(2201, params, &orders); err != nil {
		return state, err
	}
	if orders.Header != b.header {
		return state, fmt.Errorf("unexpected order account in response")
	}
	for _, o := range orders.List {
		if !strings.HasPrefix(o.Code, "MNQ") {
			continue
		}
		if o.Code != contract {
			if !terminal(o.Status) {
				return state, fmt.Errorf("working order on another MNQ contract")
			}
			continue
		}
		state.Orders = append(state.Orders, o.local())
	}
	return state, nil
}

func (b *OpenD) FindOrder(i Intent, now time.Time) (*BrokerOrder, error) {
	if err := b.Connect(); err != nil {
		return nil, err
	}
	var reply wireOrders
	// The OpenD futures time zone is configurable. Pad the dates around the
	// intent to cover time-zone boundaries, then match only the durable identity.
	begin := i.Since.Add(-24 * time.Hour)
	end := minTime(now, i.Since.Add(48*time.Hour)).Add(24 * time.Hour)
	const layout = "2006-01-02 15:04:05"
	err := b.request(2221, map[string]any{
		"header": b.header, "filterConditions": map[string]any{
			"codeList":  []string{strings.TrimPrefix(b.Contract, "US.")},
			"beginTime": begin.UTC().Format(layout), "endTime": end.UTC().Format(layout),
		},
	}, &reply)
	if err != nil {
		return nil, err
	}
	if reply.Header != b.header {
		return nil, fmt.Errorf("unexpected historical order account")
	}
	var match *BrokerOrder
	for _, o := range reply.List {
		if o.Code != strings.TrimPrefix(b.Contract, "US.") ||
			!(i.ID != "" && i.ID == o.ID || i.Remark != "" && i.Remark == o.Remark) {
			continue
		}
		if match != nil {
			return nil, fmt.Errorf("more than one historical order matches the intent")
		}
		m := o.local()
		match = &m
	}
	return match, nil
}

func minTime(a, b time.Time) time.Time {
	if a.Before(b) {
		return a
	}
	return b
}

func (b *OpenD) packetID() map[string]any {
	b.orderSeq++
	return map[string]any{"connID": b.connID, "serialNo": b.orderSeq}
}

func (b *OpenD) Place(i Intent) (string, error) {
	lot := i.Qty
	if (i.Side != sideBuy && i.Side != sideSell) || !validWireQty(float64(lot)) {
		return "", unsentOrder{fmt.Errorf("invalid paper order side or quantity")}
	}
	if err := b.Connect(); err != nil {
		return "", unsentOrder{err}
	}
	if b.header.Env != paperEnvironment || b.header.Market != usPaperFutures || b.header.Account != b.Expected {
		return "", unsentOrder{fmt.Errorf("unverified paper account")}
	}
	var reply struct {
		Header TradeHeader
		ID     string `json:"orderIDEx"`
	}
	err := b.request(2202, map[string]any{
		"packetID": b.packetID(), "header": b.header, "trdSide": i.Side, "orderType": orderMarket,
		"code": strings.TrimPrefix(b.Contract, "US."), "qty": lot, "price": 0, "secMarket": usTradeSecMarket,
		"timeInForce": 0, "remark": i.Remark,
	}, &reply)
	var remote remoteError
	if errors.As(err, &remote) && remote.Proto == 2202 && remote.Type == -1 {
		// OpenD distinguishes failure from timeout and unknown outcome.
		return "", unsentOrder{err}
	}
	if err == nil && (reply.Header != b.header || reply.ID == "") {
		err = fmt.Errorf("paper acknowledgement missing account or order ID")
	}
	return reply.ID, err
}

func (b *OpenD) Cancel(id string) error {
	if id == "" {
		return fmt.Errorf("cannot cancel an unidentified order")
	}
	if err := b.Connect(); err != nil {
		return err
	}
	var reply struct {
		Header TradeHeader
		ID     string `json:"orderIDEx"`
	}
	err := b.request(2205, map[string]any{
		"packetID": b.packetID(), "header": b.header, "orderID": "0",
		"orderIDEx": id, "modifyOrderOp": 2, "forAll": false,
	}, &reply)
	if err == nil && (reply.Header != b.header || reply.ID != id) {
		err = fmt.Errorf("unverified cancellation response")
	}
	return err
}
