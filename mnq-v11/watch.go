package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"time"
)

// Section 9 of RULES_COMBO.md defines forward-observation elimination
// thresholds. Everything here is read-only: it never blocks or alters an order.
const (
	slipMedianStop   = 1.0 // points per side -> stop
	sharpeStop       = 0.0 // rolling 6-month Sharpe -> stop
	tradesLowReview  = 80  // entries per year -> review
	tradesHighReview = 140 // entries per year -> review
	// 单笔亏损上限（占权益 %）。3.0% 是按 1–2.5× 名义标定的；当前部署为 $50k/3 手，
	// 按今天价格约 3.29×，恒定 3.29× 口径下历史最差单笔 5.69%，因此阈值上调到 6.5%
	// （留约 14% 余量，触发时说明出现了超出历史记录的单笔亏损，而非正常止损）。
	// 用户于 2026-12-09 明确决定不降杠杆，此阈值随之重标定；降杠杆需同步改回。
	maxLossLeverageLimit = 6.5
	rollingWindow        = 126 // trading days, roughly 6 months
	slipWindow           = 100 // most recent fills used for the median
)

// Fill is one executed order side, kept so slippage can be measured after the
// fact. Ref is the quote the order was sent against.
type Fill struct {
	At       time.Time `json:"at"`
	Side     int       `json:"side"`
	Qty      int       `json:"qty"`
	Price    float64   `json:"price"`
	Ref      float64   `json:"ref"`
	Slip     float64   `json:"slip"`
	Rule     string    `json:"rule"`
	Remark   string    `json:"remark"`
	Overshot bool      `json:"exit_overshot,omitempty"`
}

type equityPoint struct {
	At  time.Time `json:"at"`
	USD float64   `json:"usd"`
}

type dayClose struct {
	Day   string  `json:"day"`
	Close float64 `json:"close"`
}

// WatchStatus is the §9 snapshot published in watch.json and health.json.
type WatchStatus struct {
	At            time.Time `json:"at"`
	Fills         int       `json:"fills"`
	SlipMedian    float64   `json:"slip_median_points"`
	SlipSamples   int       `json:"slip_samples"`
	Entries1y     int       `json:"entries_last_year"`
	MaxLossPct    float64   `json:"max_single_loss_pct_equity"`
	Trades        int       `json:"round_trips"`
	Sharpe6m      float64   `json:"rolling_6m_sharpe"`
	SharpeSamples int       `json:"sharpe_samples"`
	Equity        float64   `json:"equity_usd"`
	SPYRel2q      float64   `json:"two_quarter_excess_pct"`
	SPYSamples    int       `json:"spy_samples"`
	// 收益来源监控：隔夜漂移是 v1.1 的收益来源，转负即意味着策略地基消失。
	Status string   `json:"status"`
	Alerts []string `json:"alerts,omitempty"`
}

type Watcher struct {
	dir string

	mu     sync.Mutex
	fills  []Fill
	equity []equityPoint
	spy    []dayClose

	lastEquityWrite time.Time
	lastSPYFetch    time.Time
}

func newWatcher(dir string) *Watcher {
	w := &Watcher{dir: dir}
	w.fills = loadFills(filepath.Join(dir, "fills.jsonl"))
	w.equity = loadEquity(filepath.Join(dir, "equity.csv"))
	return w
}

func loadFills(path string) []Fill {
	f, err := os.Open(path)
	if err != nil {
		return nil
	}
	defer f.Close()
	var out []Fill
	s := bufio.NewScanner(f)
	s.Buffer(make([]byte, 0, 64*1024), 1024*1024)
	for s.Scan() {
		var r Fill
		if json.Unmarshal(s.Bytes(), &r) == nil {
			out = append(out, r)
		}
	}
	return out
}

func loadEquity(path string) []equityPoint {
	f, err := os.Open(path)
	if err != nil {
		return nil
	}
	defer f.Close()
	var out []equityPoint
	s := bufio.NewScanner(f)
	for s.Scan() {
		parts := strings.Split(strings.TrimSpace(s.Text()), ",")
		if len(parts) != 3 || parts[0] == "utc" {
			continue
		}
		at, err1 := time.Parse(time.RFC3339, parts[0])
		var usd float64
		_, err2 := fmt.Sscanf(parts[2], "%f", &usd)
		if err1 == nil && err2 == nil && usd > 0 {
			out = append(out, equityPoint{At: at, USD: usd})
		}
	}
	return out
}

// Observe consumes engine events. It never returns an error: monitoring must not
// interfere with trading.
func (w *Watcher) Observe(name string, value any) {
	if name != "order_terminal" {
		return
	}
	data, ok := value.(map[string]any)
	if !ok {
		return
	}
	order, ok := data["order"].(BrokerOrder)
	if !ok {
		return
	}
	intent, ok := data["intent"].(Intent)
	if !ok {
		return
	}
	if order.FillQty <= 0 || !positive(order.FillPrice) {
		return
	}
	overshot, _ := data["exit_overshot"].(bool)
	fill := Fill{
		At: order.Updated, Side: order.Side, Qty: int(math.Round(order.FillQty)),
		Price: order.FillPrice, Ref: intent.Ref, Rule: intent.Rule, Remark: order.Remark, Overshot: overshot,
	}
	if fill.At.IsZero() {
		fill.At = time.Now().In(eastern)
	}
	fill.Slip = slippage(fill.Side, fill.Price, fill.Ref, fill.Qty)

	w.mu.Lock()
	w.fills = append(w.fills, fill)
	w.mu.Unlock()
	w.appendJSONL("fills.jsonl", fill)
}

// slippage reports adverse points per contract. Buys are adverse above the
// reference, sells below it. Without a reference the fill is skipped.
func slippage(side int, fill, ref float64, qty int) float64 {
	if !positive(ref) || !positive(fill) || qty <= 0 {
		return 0
	}
	if side == sideBuy {
		return fill - ref
	}
	if side == sideSell {
		return ref - fill
	}
	return 0
}

func (w *Watcher) appendJSONL(name string, v any) {
	if w.dir == "" {
		return
	}
	f, err := os.OpenFile(filepath.Join(w.dir, name), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0600)
	if err != nil {
		return
	}
	defer f.Close()
	b, err := json.Marshal(v)
	if err != nil {
		return
	}
	_, _ = f.Write(append(b, '\n'))
}

func (w *Watcher) recordEquity(usd float64, at time.Time) {
	if !positive(usd) || math.IsInf(usd, 0) {
		return
	}
	w.mu.Lock()
	w.equity = append(w.equity, equityPoint{At: at, USD: usd})
	write := w.lastEquityWrite.IsZero() || at.Sub(w.lastEquityWrite) >= time.Minute
	if write {
		w.lastEquityWrite = at
	}
	w.mu.Unlock()
	if !write || w.dir == "" {
		return
	}
	f, err := os.OpenFile(filepath.Join(w.dir, "equity.csv"), os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0600)
	if err != nil {
		return
	}
	defer f.Close()
	if st, err := f.Stat(); err == nil && st.Size() == 0 {
		_, _ = f.WriteString("utc,et,usd\n")
	}
	_, _ = fmt.Fprintf(f, "%s,%s,%.2f\n", at.UTC().Format(time.RFC3339), at.Format("2006-01-02 15:04:05"), usd)
}

// setSPY replaces the benchmark series; the CLI returns oldest-first bars.
func (w *Watcher) setSPY(days []dayClose) {
	w.mu.Lock()
	w.spy = days
	w.lastSPYFetch = time.Now().In(eastern)
	w.mu.Unlock()
}

func (w *Watcher) spyDue(now time.Time) bool {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.lastSPYFetch.IsZero() {
		return true
	}
	// Without a series the next attempt is soon; a loaded one only refreshes
	// twice a day.
	interval := 6 * time.Hour
	if len(w.spy) == 0 {
		interval = 5 * time.Minute
	}
	return now.Sub(w.lastSPYFetch) >= interval
}

// Snapshot computes the §9 metrics. All failures degrade to "insufficient data"
// rather than an error, so a young journal still reports cleanly.
func (w *Watcher) Snapshot(now time.Time) WatchStatus {
	w.mu.Lock()
	fills := append([]Fill(nil), w.fills...)
	equity := append([]equityPoint(nil), w.equity...)
	spy := append([]dayClose(nil), w.spy...)
	w.mu.Unlock()

	st := WatchStatus{At: now, Fills: len(fills), Equity: lastEquity(equity)}
	st.SlipMedian, st.SlipSamples = medianSlip(fills)
	st.Entries1y = countEntries(fills, now)
	trips := roundTrips(fills)
	st.Trades = len(trips)
	st.MaxLossPct = maxLossPct(trips, equity)
	st.Sharpe6m, st.SharpeSamples = rollingSharpe(equity)
	st.SPYRel2q, st.SPYSamples = excessReturn(equity, spy)

	if st.SlipSamples >= 20 && st.SlipMedian > slipMedianStop {
		st.Alerts = append(st.Alerts, fmt.Sprintf("slippage %.2f pt/side exceeds %.1f", st.SlipMedian, slipMedianStop))
	}
	if st.SharpeSamples >= rollingWindow && st.Sharpe6m < sharpeStop {
		st.Alerts = append(st.Alerts, fmt.Sprintf("rolling 6m Sharpe %.2f is below zero", st.Sharpe6m))
	}
	if st.Entries1y > 0 && (st.Entries1y < tradesLowReview || st.Entries1y > tradesHighReview) {
		st.Alerts = append(st.Alerts, fmt.Sprintf("annual entries %d outside %d-%d", st.Entries1y, tradesLowReview, tradesHighReview))
	}
	if st.MaxLossPct > maxLossLeverageLimit {
		st.Alerts = append(st.Alerts, fmt.Sprintf("single loss %.2f%% of equity exceeds %.1f%%", st.MaxLossPct, maxLossLeverageLimit))
	}
	if st.SPYSamples >= rollingWindow && st.SPYRel2q < 0 {
		dd := maxDrawdown(equity)
		if dd > 8 {
			st.Alerts = append(st.Alerts, fmt.Sprintf("two quarters behind SPY (%.1f%%) with %.1f%% drawdown", st.SPYRel2q, dd))
		}
	}

	st.Status = "ok"
	for _, a := range st.Alerts {
		if strings.Contains(a, "slippage") || strings.Contains(a, "Sharpe") || strings.Contains(a, "single loss") {
			st.Status = "stop"
		} else if st.Status == "ok" {
			st.Status = "review"
		}
	}
	return st
}

func lastEquity(points []equityPoint) float64 {
	if len(points) == 0 {
		return 0
	}
	return points[len(points)-1].USD
}

// medianSlip uses the mean of the two middle values for even samples.
func medianSlip(fills []Fill) (float64, int) {
	var vals []float64
	for i := len(fills) - 1; i >= 0 && len(vals) < slipWindow; i-- {
		if !isBookkeeping(fills[i]) && positive(fills[i].Ref) {
			vals = append(vals, fills[i].Slip)
		}
	}
	if len(vals) == 0 {
		return 0, 0
	}
	sort.Float64s(vals)
	n := len(vals)
	if n%2 == 1 {
		return vals[n/2], n
	}
	return (vals[n/2-1] + vals[n/2]) / 2, n
}

// isBookkeeping reports fills that repair the account rather than express the
// strategy: an automatic short fix must never count as an entry or a round trip.
func isBookkeeping(f Fill) bool { return f.Rule == "short_fix" || f.Overshot }

func countEntries(fills []Fill, now time.Time) int {
	cutoff := now.AddDate(-1, 0, 0)
	n := 0
	for _, f := range fills {
		if isBookkeeping(f) {
			continue
		}
		if f.Side == sideBuy && f.At.After(cutoff) {
			n++
		}
	}
	return n
}

type roundTrip struct {
	EntryAt time.Time
	ExitAt  time.Time
	Qty     int
	Entry   float64
	Exit    float64
	PnL     float64
}

// roundTrips records one completed position, including all partial exits.
func roundTrips(fills []Fill) []roundTrip {
	var open *roundTrip
	var remaining int
	var exitValue float64
	var out []roundTrip
	for _, f := range fills {
		if isBookkeeping(f) || f.Qty <= 0 {
			continue
		}
		if f.Side == sideBuy {
			open = &roundTrip{EntryAt: f.At, Qty: f.Qty, Entry: f.Price}
			remaining, exitValue = f.Qty, 0
			continue
		}
		if f.Side != sideSell || open == nil {
			continue
		}
		if f.Qty > remaining {
			open = nil
			continue
		}
		remaining -= f.Qty
		exitValue += f.Price * float64(f.Qty)
		if remaining == 0 {
			open.ExitAt = f.At
			open.Exit = exitValue / float64(open.Qty)
			open.PnL = (exitValue - open.Entry*float64(open.Qty)) * 2
			out = append(out, *open)
			open = nil
		}
	}
	return out
}

// maxLossPct expresses the worst round-trip loss as a percentage of the equity
// observed at entry.
func maxLossPct(trips []roundTrip, equity []equityPoint) float64 {
	worst := 0.0
	for _, t := range trips {
		base := equityAt(equity, t.EntryAt)
		if !positive(base) {
			continue
		}
		pct := math.Abs(math.Min(t.PnL, 0)) / base * 100
		if pct > worst {
			worst = pct
		}
	}
	return worst
}

func equityAt(points []equityPoint, at time.Time) float64 {
	best := 0.0
	for _, p := range points {
		if p.At.After(at) {
			break
		}
		best = p.USD
	}
	return best
}

// dailyCloses keeps the last sample of each Eastern calendar day.
func dailyCloses(points []equityPoint) []equityPoint {
	byDay := map[string]equityPoint{}
	var order []string
	for _, p := range points {
		day := p.At.In(eastern).Format("2006-01-02")
		if _, ok := byDay[day]; !ok {
			order = append(order, day)
		}
		byDay[day] = p
	}
	sort.Strings(order)
	out := make([]equityPoint, 0, len(order))
	for _, d := range order {
		out = append(out, byDay[d])
	}
	return out
}

// rollingSharpe annualises the last 126 daily returns. It needs more than a few
// observations, so callers gate alerts on SharpeSamples.
func rollingSharpe(points []equityPoint) (float64, int) {
	daily := dailyCloses(points)
	if len(daily) < 3 {
		return 0, 0
	}
	var rets []float64
	for i := 1; i < len(daily); i++ {
		prev := daily[i-1].USD
		if !positive(prev) {
			continue
		}
		rets = append(rets, daily[i].USD/prev-1)
	}
	if len(rets) > rollingWindow {
		rets = rets[len(rets)-rollingWindow:]
	}
	if len(rets) < 2 {
		return 0, len(rets)
	}
	mean, sd := meanStd(rets)
	if sd == 0 {
		return 0, len(rets)
	}
	return mean / sd * math.Sqrt(252), len(rets)
}

func meanStd(xs []float64) (float64, float64) {
	var sum float64
	for _, x := range xs {
		sum += x
	}
	mean := sum / float64(len(xs))
	var sq float64
	for _, x := range xs {
		d := x - mean
		sq += d * d
	}
	return mean, math.Sqrt(sq / float64(len(xs)-1))
}

// excessReturn compares equity with SPY over the same rolling window of days.
func excessReturn(equity []equityPoint, spy []dayClose) (float64, int) {
	daily := dailyCloses(equity)
	if len(daily) < rollingWindow+1 || len(spy) < rollingWindow+1 {
		return 0, min(len(daily), len(spy))
	}
	start, end := daily[len(daily)-rollingWindow-1], daily[len(daily)-1]
	if !positive(start.USD) {
		return 0, 0
	}
	ours := (end.USD/start.USD - 1) * 100

	from, to := daily[len(daily)-rollingWindow-1].At.Format("2006-01-02"), end.At.Format("2006-01-02")
	var spyFrom, spyTo float64
	for _, d := range spy {
		if d.Day >= from && spyFrom == 0 {
			spyFrom = d.Close
		}
		if d.Day <= to {
			spyTo = d.Close
		}
	}
	if !positive(spyFrom) || !positive(spyTo) {
		return 0, 0
	}
	return ours - (spyTo/spyFrom-1)*100, rollingWindow
}

func maxDrawdown(points []equityPoint) float64 {
	peak, worst := 0.0, 0.0
	for _, p := range points {
		if p.USD > peak {
			peak = p.USD
		}
		if positive(peak) {
			if dd := (1 - p.USD/peak) * 100; dd > worst {
				worst = dd
			}
		}
	}
	return worst
}

func (w *Watcher) writeStatus(st WatchStatus) {
	if w.dir == "" {
		return
	}
	b, err := json.MarshalIndent(st, "", "  ")
	if err != nil {
		return
	}
	_ = os.WriteFile(filepath.Join(w.dir, "watch.json"), b, 0600)
}

// watchEquity samples the paper account on its own OpenD connection so it never
// competes with the trading socket.
func watchEquity(ctx context.Context, source OpenD, out chan<- equityPoint) {
	ticker := time.NewTicker(60 * time.Second)
	defer ticker.Stop()
	for {
		usd, err := source.usdEquity()
		if err != nil {
			// Drop the socket so the next attempt dials a fresh connection;
			// otherwise an OpenD restart would stop equity sampling for good.
			source.Close()
		}
		if err == nil && positive(usd) {
			select {
			case out <- equityPoint{At: time.Now().In(eastern), USD: usd}:
			case <-ctx.Done():
				source.Close()
				return
			}
		}
		select {
		case <-ctx.Done():
			source.Close()
			return
		case <-ticker.C:
		}
	}
}

var errNoSPY = errors.New("spy benchmark unavailable")

// fetchSPY pulls daily SPY closes through the App CLI.
func fetchSPY(path string) ([]dayClose, error) {
	app := App{Path: path, Contract: "US.SPY", Timeout: 20 * time.Second}
	var reply struct {
		List []struct {
			Time  string  `json:"time"`
			Close float64 `json:"close_price"`
		} `json:"kl_list"`
	}
	// request-history-kl needs no subscription; get-kline would require a live
	// KL_Day subscription that the service never makes.
	end := time.Now().In(eastern)
	begin := end.AddDate(0, 0, -420)
	if err := app.request(&reply, "request-history-kl",
		"--rehab-type", "0", "--kl-type", "2",
		"--begin-time", begin.Format("2006-01-02"),
		"--end-time", end.Format("2006-01-02"),
		"--max-ack-kl-num", "400"); err != nil {
		return nil, err
	}
	var out []dayClose
	for _, b := range reply.List {
		if positive(b.Close) && len(b.Time) >= 10 {
			out = append(out, dayClose{Day: b.Time[:10], Close: b.Close})
		}
	}
	if len(out) == 0 {
		return nil, errNoSPY
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Day < out[j].Day })
	return out, nil
}
