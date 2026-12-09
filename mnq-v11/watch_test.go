package main

import (
	"math"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func fillsFrom(rows [][4]float64) []Fill {
	var out []Fill
	base := time.Date(2026, 12, 8, 9, 45, 0, 0, eastern)
	for i, r := range rows {
		out = append(out, Fill{
			At: base.Add(time.Duration(i) * time.Hour), Side: int(r[0]), Qty: 1,
			Price: r[1], Ref: r[2], Slip: slippage(int(r[0]), r[1], r[2], 1),
		})
	}
	return out
}

func TestSlippageSignFollowsDirection(t *testing.T) {
	// Buy filled above reference and sell filled below it are both adverse.
	if got := slippage(sideBuy, 100.5, 100, 1); math.Abs(got-0.5) > 1e-9 {
		t.Fatalf("buy slippage = %v, want 0.5", got)
	}
	if got := slippage(sideSell, 99.5, 100, 1); math.Abs(got-0.5) > 1e-9 {
		t.Fatalf("sell slippage = %v, want 0.5", got)
	}
	// Filling better than the reference is not adverse.
	if got := slippage(sideBuy, 99.5, 100, 1); math.Abs(got+0.5) > 1e-9 {
		t.Fatalf("favourable buy slippage = %v, want -0.5", got)
	}
	// A missing reference must not be counted as zero-cost execution.
	if got := slippage(sideBuy, 100.5, 0, 1); got != 0 {
		t.Fatalf("missing reference should yield 0, got %v", got)
	}
	if _, n := medianSlip([]Fill{{Side: sideBuy, Price: 1, Ref: 0}}); n != 0 {
		t.Fatalf("fills without a reference must not enter the median")
	}
}

func TestMedianSlipHandlesOddAndEvenSamples(t *testing.T) {
	odd := fillsFrom([][4]float64{
		{sideBuy, 100.25, 100, 0},
		{sideBuy, 100.50, 100, 0},
		{sideBuy, 101.00, 100, 0},
	})
	if got, n := medianSlip(odd); math.Abs(got-0.5) > 1e-9 || n != 3 {
		t.Fatalf("odd median = %v (n=%d), want 0.5 (n=3)", got, n)
	}
	even := fillsFrom([][4]float64{
		{sideBuy, 100.25, 100, 0},
		{sideBuy, 100.75, 100, 0},
	})
	if got, n := medianSlip(even); math.Abs(got-0.5) > 1e-9 || n != 2 {
		t.Fatalf("even median = %v (n=%d), want 0.5 (n=2)", got, n)
	}
}

func TestRoundTripsPairAndMeasureLoss(t *testing.T) {
	fills := fillsFrom([][4]float64{
		{sideBuy, 26600, 26600, 0},
		{sideSell, 26500, 26500, 0},
		{sideBuy, 26700, 26700, 0},
		{sideSell, 26720, 26720, 0},
	})
	trips := roundTrips(fills)
	if len(trips) != 2 {
		t.Fatalf("round trips = %d, want 2", len(trips))
	}
	if trips[0].PnL != -200 {
		t.Fatalf("first trip PnL = %v, want -200 (100 points x $2)", trips[0].PnL)
	}
	if trips[1].PnL != 40 {
		t.Fatalf("second trip PnL = %v, want 40", trips[1].PnL)
	}
}

func TestMaxLossPctUsesEquityAtEntry(t *testing.T) {
	base := time.Date(2026, 12, 8, 9, 45, 0, 0, eastern)
	fills := fillsFrom([][4]float64{
		{sideBuy, 26600, 26600, 0},
		{sideSell, 26500, 26500, 0},
	})
	eq := []equityPoint{{At: base.Add(-time.Hour), USD: 50000}}
	got := maxLossPct(roundTrips(fills), eq)
	if math.Abs(got-0.4) > 1e-9 {
		t.Fatalf("max loss = %v%%, want 0.4%% (-$200 on $50k)", got)
	}
}

func TestRollingSharpeOfFlatEquityIsZero(t *testing.T) {
	base := time.Date(2026, 1, 5, 16, 0, 0, 0, eastern)
	var pts []equityPoint
	for i := 0; i < 20; i++ {
		pts = append(pts, equityPoint{At: base.AddDate(0, 0, i), USD: 50000})
	}
	sharpe, n := rollingSharpe(pts)
	if sharpe != 0 || n < 2 {
		t.Fatalf("flat equity sharpe = %v (n=%d), want 0", sharpe, n)
	}
}

func TestRollingSharpeIsPositiveForSteadyGrowth(t *testing.T) {
	base := time.Date(2026, 1, 5, 16, 0, 0, 0, eastern)
	var pts []equityPoint
	usd := 50000.0
	// Alternating returns keep the volatility non-zero so Sharpe is defined.
	for i := 0; i < 40; i++ {
		if i%2 == 0 {
			usd *= 1.002
		} else {
			usd *= 1.0005
		}
		pts = append(pts, equityPoint{At: base.AddDate(0, 0, i), USD: usd})
	}
	sharpe, n := rollingSharpe(pts)
	if n < 2 || sharpe <= 0 {
		t.Fatalf("growing equity sharpe = %v (n=%d), want positive", sharpe, n)
	}
}

func TestSnapshotRaisesStopAlertOnSlippage(t *testing.T) {
	w := newWatcher(t.TempDir())
	var pts []Fill
	base := time.Date(2026, 12, 8, 9, 45, 0, 0, eastern)
	for i := 0; i < 30; i++ {
		pts = append(pts, Fill{At: base.Add(time.Duration(i) * time.Minute), Side: sideBuy,
			Qty: 1, Price: 100.5 + float64(i), Ref: 99 + float64(i), Slip: 1.5})
	}
	w.fills = pts
	st := w.Snapshot(base)
	if st.Status != "stop" || len(st.Alerts) == 0 {
		t.Fatalf("1.5pt slippage should stop: status=%s alerts=%v", st.Status, st.Alerts)
	}
}

func TestSnapshotIsOKWithoutHistory(t *testing.T) {
	w := newWatcher(t.TempDir())
	st := w.Snapshot(time.Date(2026, 12, 8, 10, 0, 0, 0, eastern))
	if st.Status != "ok" || len(st.Alerts) != 0 {
		t.Fatalf("empty watcher should be ok: %+v", st)
	}
}

func TestCountEntriesWindow(t *testing.T) {
	now := time.Date(2026, 12, 8, 10, 0, 0, 0, eastern)
	fills := []Fill{
		{At: now.AddDate(-2, 0, 0), Side: sideBuy},
		{At: now.AddDate(0, 0, -10), Side: sideBuy},
		{At: now.AddDate(0, 0, -5), Side: sideSell},
	}
	if got := countEntries(fills, now); got != 1 {
		t.Fatalf("entries in last year = %d, want 1", got)
	}
}

// The engine emits order_terminal as map[string]any holding typed values; a
// silent type-assertion failure here would disable slippage tracking entirely.
func TestObserveRecordsFilledOrder(t *testing.T) {
	dir := t.TempDir()
	w := newWatcher(dir)
	at := time.Date(2026, 12, 8, 9, 45, 3, 0, eastern)
	w.Observe("order_terminal", map[string]any{
		"intent": Intent{Side: sideBuy, Rule: "B", Qty: 1, Ref: 26690},
		"order": BrokerOrder{ID: "1", Side: sideBuy, Status: 3, FillQty: 1,
			FillPrice: 26691.5, Updated: at},
	})
	if len(w.fills) != 1 {
		t.Fatalf("fills = %d, want 1", len(w.fills))
	}
	if got := w.fills[0].Slip; math.Abs(got-1.5) > 1e-9 {
		t.Fatalf("slip = %v, want 1.5", got)
	}
	if loaded := loadFills(filepath.Join(dir, "fills.jsonl")); len(loaded) != 1 {
		t.Fatalf("persisted fills = %d, want 1", len(loaded))
	}
}

func TestObserveIgnoresUnfilledOrForeignEvents(t *testing.T) {
	w := newWatcher(t.TempDir())
	w.Observe("order_intent", map[string]any{"side": sideBuy})
	w.Observe("order_terminal", map[string]any{
		"intent": Intent{Side: sideBuy, Ref: 26690},
		"order":  BrokerOrder{Side: sideBuy, FillQty: 0},
	})
	if len(w.fills) != 0 {
		t.Fatalf("unfilled orders must not be recorded, got %d", len(w.fills))
	}
}

func TestSPYRetriesSoonWhenSeriesIsMissing(t *testing.T) {
	w := newWatcher(t.TempDir())
	now := time.Date(2026, 12, 8, 12, 0, 0, 0, eastern)
	if !w.spyDue(now) {
		t.Fatal("first fetch must be due")
	}
	w.mu.Lock()
	w.lastSPYFetch = now.Add(-10 * time.Minute) // failed earlier, series still empty
	w.mu.Unlock()
	if !w.spyDue(now) {
		t.Fatal("a failed fetch must retry within minutes, not hours")
	}
	w.setSPY([]dayClose{{Day: "2026-12-05", Close: 700}})
	w.mu.Lock()
	w.lastSPYFetch = now.Add(-10 * time.Minute)
	w.mu.Unlock()
	if w.spyDue(now) {
		t.Fatal("a loaded series must not refetch every ten minutes")
	}
}

// An automatic short fix is account repair, not a strategy entry: pairing it
// with the next sell would shift every later round trip.
func TestShortFixFillsAreExcludedFromTradeStats(t *testing.T) {
	base := time.Date(2026, 12, 8, 9, 45, 0, 0, eastern)
	fills := []Fill{
		{At: base, Side: sideBuy, Qty: 1, Price: 26600, Ref: 26600, Rule: "short_fix"},
		{At: base.Add(time.Hour), Side: sideBuy, Qty: 1, Price: 26610, Ref: 26610, Rule: "B"},
		{At: base.Add(2 * time.Hour), Side: sideSell, Qty: 1, Price: 26650, Ref: 26650, Rule: "exit_at"},
	}
	trips := roundTrips(fills)
	if len(trips) != 1 {
		t.Fatalf("round trips = %d, want 1", len(trips))
	}
	if trips[0].Entry != 26610 {
		t.Fatalf("pairing started at %v, want the real entry 26610", trips[0].Entry)
	}
	if got := countEntries(fills, base.Add(3*time.Hour)); got != 1 {
		t.Fatalf("entries = %d, want 1", got)
	}
}

// 隔夜漂移是 v1.1 的收益来源，转负必须报出来，且比其它指标优先。
func TestOvernightDriftTurnsStatusToStop(t *testing.T) {
	w := newWatcher(t.TempDir())
	base := time.Date(2026, 1, 5, 16, 0, 0, 0, eastern)
	for i := 0; i < 25; i++ {
		w.overnight = append(w.overnight, overnightDay{
			Day:       base.AddDate(0, 0, i).Format("2006-01-02"),
			Overnight: -12, Intraday: +20,
		})
	}
	st := w.Snapshot(base.AddDate(0, 0, 30))
	if st.Status != "stop" {
		t.Fatalf("negative overnight drift must stop the run, got %s", st.Status)
	}
	if st.Overnight20Mean >= 0 || len(st.Alerts) == 0 {
		t.Fatalf("expected negative mean and alerts, got %+v", st)
	}
}

func TestOvernightStatsFromBars(t *testing.T) {
	w := newWatcher(t.TempDir())
	day1 := time.Date(2026, 3, 2, 0, 0, 0, 0, eastern)
	day2 := day1.AddDate(0, 0, 1)
	var bars []Bar
	// 每天恰好 26 根 RTH bar：首根 open 为 o，末根 close 为 c，中间线性过渡。
	add := func(d time.Time, o, c float64) {
		for k := 0; k < 26; k++ {
			ts := d.Add(9*time.Hour + 45*time.Minute + time.Duration(k)*15*time.Minute)
			p0 := o + (c-o)*float64(k)/26
			p1 := o + (c-o)*float64(k+1)/26
			lo, hi := min(p0, p1), max(p0, p1)
			bars = append(bars, Bar{End: ts, Open: p0, High: hi, Low: lo, Close: p1, Volume: 1})
		}
	}
	// 第一天收盘 110；第二天开盘 112（隔夜 +2），收盘 118（日内 +6）
	add(day1, 100, 110)
	add(day2, 112, 118)
	w.ObserveBars(bars)
	mean, share, n, streak := w.overnightStats()
	if n != 1 {
		t.Fatalf("expected 1 overnight row, got %d", n)
	}
	if mean != 2 || streak != 0 {
		t.Fatalf("overnight mean = %v streak = %d, want 2 / 0", mean, streak)
	}
	if share < 24 || share > 26 { // 2 / (2+6) = 25%
		t.Fatalf("overnight share = %v, want ~25", share)
	}
}

// 单次拉取的 bar 只有约 10 个交易日；必须先与历史合并，否则 20 日窗口永远填不满、
// 漂移告警永远不会触发。
func TestOvernightSeriesMergesWithHistory(t *testing.T) {
	w := newWatcher(t.TempDir())
	base := time.Date(2026, 2, 2, 16, 0, 0, 0, eastern)
	for i := 0; i < 15; i++ {
		w.overnight = append(w.overnight, overnightDay{
			Day: base.AddDate(0, 0, i).Format("2006-01-02"), Overnight: -1, Intraday: 1,
		})
	}
	// 再观察一批只含最近几天的 bar（日期取零点，否则时间分量会溢出到次日）
	d := time.Date(2026, 2, 17, 0, 0, 0, 0, eastern)
	var bars []Bar
	for k := 0; k < 3; k++ {
		dd := d.AddDate(0, 0, k)
		for j := 0; j < 26; j++ {
			ts := dd.Add(9*time.Hour + 45*time.Minute + time.Duration(j)*15*time.Minute)
			bars = append(bars, Bar{End: ts, Open: 100, High: 101, Low: 99, Close: 100, Volume: 1})
		}
	}
	w.ObserveBars(bars)
	_, _, n, _ := w.overnightStats()
	if n < 17 {
		t.Fatalf("history must be merged, got %d days", n)
	}
}

// 半天交易日（无 16:00 收盘）不能计入隔夜序列：否则"隔夜"会变成"午后+夜间"，
// 与研究口径的 26 根完整交易日不一致。
func TestOvernightIgnoresHalfDays(t *testing.T) {
	w := newWatcher(t.TempDir())
	d0 := time.Date(2026, 11, 25, 0, 0, 0, 0, eastern)
	d1 := d0.AddDate(0, 0, 1) // 半天：只有 3 根，没有 16:00
	d2 := d0.AddDate(0, 0, 2)
	var bars []Bar
	for k := 0; k < 26; k++ {
		ts := d0.Add(9*time.Hour + 45*time.Minute + time.Duration(k)*15*time.Minute)
		bars = append(bars, Bar{End: ts, Open: 100 + float64(k), High: 101 + float64(k), Low: 99 + float64(k), Close: 100 + float64(k), Volume: 1})
	}
	for _, h := range []time.Duration{945, 1000, 1015} {
		ts := d1.Add(h/100*time.Hour + (h%100)*time.Minute)
		bars = append(bars, Bar{End: ts, Open: 200, High: 201, Low: 199, Close: 200, Volume: 1})
	}
	for k := 0; k < 26; k++ {
		ts := d2.Add(9*time.Hour + 45*time.Minute + time.Duration(k)*15*time.Minute)
		bars = append(bars, Bar{End: ts, Open: 300 + float64(k), High: 301 + float64(k), Low: 299 + float64(k), Close: 300 + float64(k), Volume: 1})
	}
	w.ObserveBars(bars)
	_, _, n, _ := w.overnightStats()
	// 只有 d0→d1 与 d1→d2 之间被半天污染，应当没有可用的相邻完整日对
	if n != 0 {
		t.Fatalf("half day must be excluded, got %d overnight rows", n)
	}
}

// 阈值必须与部署杠杆匹配：3% 是按 1–2.5× 标定的，在 3.29× 下历史最差单笔就有 5.69%，
// 沿用 3% 会让告警从第一天起就一直亮着、等于失效。
func TestMaxLossThresholdMatchesLeverage(t *testing.T) {
	if maxLossLeverageLimit < 5.69 {
		t.Fatalf("threshold %.2f%% is below the historical worst trade at 3.29x (5.69%%), it would always fire", maxLossLeverageLimit)
	}
	w := newWatcher(t.TempDir())
	w.fills = append(w.fills, Fill{At: time.Now(), Side: -1, Qty: 3, Price: 3000, Ref: 2900})
	st := w.Snapshot(time.Now())
	for _, a := range st.Alerts {
		if strings.Contains(a, "single loss") {
			t.Fatalf("a 5.7%%-scale loss should not alert at the current leverage: %s", a)
		}
	}
}
