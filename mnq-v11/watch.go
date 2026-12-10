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

// overnightDay 是某个 RTH 交易日的隔夜与日内价格变动（点）。
type overnightDay struct {
	Day       string  `json:"day"`
	Overnight float64 `json:"overnight"`
	Intraday  float64 `json:"intraday"`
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
	Overnight20Mean  float64  `json:"overnight_20d_mean_points"`
	Overnight20Share float64  `json:"overnight_20d_share_pct"`
	OvernightDays    int      `json:"overnight_days"`
	OvernightStreak  int      `json:"overnight_negative_streak"`
	Status           string   `json:"status"`
	Alerts           []string `json:"alerts,omitempty"`
}

type Watcher struct {
	dir string

	mu     sync.Mutex
	fills  []Fill
	equity []equityPoint
	spy    []dayClose

	overnight []overnightDay

	lastEquityWrite time.Time
	lastSPYFetch    time.Time
}

func newWatcher(dir string) *Watcher {
	w := &Watcher{dir: dir}
	w.fills = loadFills(filepath.Join(dir, "fills.jsonl"))
	w.equity = loadEquity(filepath.Join(dir, "equity.csv"))
	w.overnight = loadOvernight(filepath.Join(dir, "overnight.csv"))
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
	st.Overnight20Mean, st.Overnight20Share, st.OvernightDays, st.OvernightStreak = w.overnightStats()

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
	// 收益来源：隔夜漂移转负 → 策略地基消失，优先于其它告警
	if st.OvernightDays >= overnightWindow && st.Overnight20Mean < 0 {
		st.Alerts = append(st.Alerts, fmt.Sprintf("overnight drift %.1f pts (20d mean) is negative", st.Overnight20Mean))
	}
	if st.OvernightStreak >= overnightStreak {
		st.Alerts = append(st.Alerts, fmt.Sprintf("%d consecutive negative overnight sessions", st.OvernightStreak))
	}
	if st.SPYSamples >= rollingWindow && st.SPYRel2q < 0 {
		dd := maxDrawdown(equity)
		if dd > 8 {
			st.Alerts = append(st.Alerts, fmt.Sprintf("two quarters behind SPY (%.1f%%) with %.1f%% drawdown", st.SPYRel2q, dd))
		}
	}

	st.Status = "ok"
	for _, a := range st.Alerts {
		if strings.Contains(a, "slippage") || strings.Contains(a, "Sharpe") || strings.Contains(a, "single loss") ||
			strings.Contains(a, "overnight drift") || strings.Contains(a, "negative overnight") {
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

// ---------- 隔夜漂移监控 ----------
//
// v1.1 的收益几乎全部来自隔夜（16:00 → 次日 09:30）的多头漂移。漂移转负时
// 回测里的一切结论都不再成立，所以这个指标比盈亏更早、更直接地说明策略是否还活着。

const (
	overnightWindow = 20 // 滚动窗口（交易日）
	overnightStreak = 10 // 连续为负多少天后升级为 stop
)

func loadOvernight(path string) []overnightDay {
	f, err := os.Open(path)
	if err != nil {
		return nil
	}
	defer f.Close()
	var out []overnightDay
	s := bufio.NewScanner(f)
	for s.Scan() {
		parts := strings.Split(strings.TrimSpace(s.Text()), ",")
		if len(parts) != 3 || parts[0] == "day" {
			continue
		}
		var on, id float64
		if _, err1 := fmt.Sscanf(parts[1], "%f", &on); err1 != nil {
			continue
		}
		if _, err2 := fmt.Sscanf(parts[2], "%f", &id); err2 != nil {
			continue
		}
		out = append(out, overnightDay{Day: parts[0], Overnight: on, Intraday: id})
	}
	return out
}

// ObserveBars 从已获取的 15 分钟 bar 里重算逐日的隔夜/日内变动。
// 只在程序本来就要拉 bar 的时候调用（约每 15 分钟一次），不额外增加接口调用。
func (w *Watcher) ObserveBars(bars []Bar) {
	if len(bars) < 4 {
		return
	}
	type agg struct {
		open, close float64
		first, last time.Time
		count       int
	}
	byDay := map[string]*agg{}
	var order []string
	for _, b := range bars {
		hm := b.End.Format("15:04")
		// RTH 时钟窗口与研究口径一致：09:45 标签（含 09:30 开盘价）到 16:00
		if hm < "09:45" || hm > "16:00" || !positive(b.Close) || !positive(b.Open) {
			continue
		}
		day := b.End.Format("2006-01-02")
		a, ok := byDay[day]
		if !ok {
			byDay[day] = &agg{open: b.Open, close: b.Close, first: b.End, last: b.End, count: 1}
			order = append(order, day)
			continue
		}
		if b.End.Before(a.first) {
			a.first, a.open = b.End, b.Open
		}
		if b.End.After(a.last) {
			a.last, a.close = b.End, b.Close
		}
		a.count++
	}
	sort.Strings(order)
	if len(order) < 2 {
		return
	}
	// 只采用完整 RTH 交易日（26 根 bar），与研究口径 is_valid_day 一致。
	// 半天交易日没有 16:00 收盘，混进来会让"隔夜"变成"午后+夜间"，把指标口径搞乱。
	var series []overnightDay
	for i := 1; i < len(order); i++ {
		prev, cur := byDay[order[i-1]], byDay[order[i]]
		if prev.count != 26 || cur.count != 26 || sessions[order[i-1]] != "16:00" || sessions[order[i]] != "16:00" ||
			!prev.last.Equal(at(order[i-1], "16:00")) || !cur.first.Equal(at(order[i], "09:45")) || !cur.last.Equal(at(order[i], "16:00")) {
			continue
		}
		cashOpen, err := nextOpen(prev.last)
		if err != nil || dayKey(cashOpen) != order[i] {
			continue
		}
		series = append(series, overnightDay{
			Day:       order[i],
			Overnight: cur.open - prev.close,
			Intraday:  cur.close - cur.open,
		})
	}

	// 与已持久化的历史按日期合并：单次拉取的 bar 只有约 10 个交易日，
	// 直接覆盖会让 20 日窗口永远填不满。
	w.mu.Lock()
	merged := map[string]overnightDay{}
	for _, r := range w.overnight {
		// Replace the fully observable part of the window, including invalid
		// pairs. Preserve earlier rows and the current unfinished session.
		lastDay := order[len(order)-1]
		if r.Day <= order[0] || r.Day > lastDay || (r.Day == lastDay && byDay[lastDay].last.Format("15:04") != "16:00") {
			merged[r.Day] = r
		}
	}
	for _, r := range series {
		merged[r.Day] = r
	}
	days := make([]string, 0, len(merged))
	for d := range merged {
		days = append(days, d)
	}
	sort.Strings(days)
	out := make([]overnightDay, 0, len(days))
	for _, d := range days {
		out = append(out, merged[d])
	}
	w.overnight = out
	w.mu.Unlock()
	w.writeOvernight()
}

func (w *Watcher) writeOvernight() {
	if w.dir == "" {
		return
	}
	w.mu.Lock()
	rows := append([]overnightDay(nil), w.overnight...)
	w.mu.Unlock()
	var b strings.Builder
	b.WriteString("day,overnight_points,intraday_points\n")
	for _, r := range rows {
		fmt.Fprintf(&b, "%s,%.2f,%.2f\n", r.Day, r.Overnight, r.Intraday)
	}
	_ = os.WriteFile(filepath.Join(w.dir, "overnight.csv"), []byte(b.String()), 0600)
}

// overnightStats 返回最近 overnightWindow 日的隔夜均值（点）、隔夜占比（%）与连续为负天数。
func (w *Watcher) overnightStats() (mean, share float64, n, streak int) {
	w.mu.Lock()
	rows := append([]overnightDay(nil), w.overnight...)
	w.mu.Unlock()
	n = len(rows)
	if n == 0 {
		return 0, 0, 0, 0
	}
	start := 0
	if n > overnightWindow {
		start = n - overnightWindow
	}
	var onSum, idSum float64
	for _, r := range rows[start:] {
		onSum += r.Overnight
		idSum += r.Intraday
	}
	window := rows[start:]
	mean = onSum / float64(len(window))
	total := onSum + idSum
	if total != 0 {
		share = onSum / total * 100
	}
	for i := len(rows) - 1; i >= 0; i-- {
		if rows[i].Overnight < 0 {
			streak++
		} else {
			break
		}
	}
	return mean, share, n, streak
}
