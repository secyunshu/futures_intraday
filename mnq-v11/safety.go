package main

// Execution-safety snapshot (WP4). It is observability plus a defence-in-depth
// entry interlock: it never cancels, moves or blocks an existing position's
// protective stop or exit path.

import (
	"fmt"
	"runtime/debug"
	"time"
)

const (
	strategyID      = "mnq-v1.2"
	softwareVersion = "mnq-v1.2-paper"
	pendingWarnAge  = 60 * time.Second
)

type safetyState struct {
	CheckedAt         time.Time `json:"checked_at"`
	Strategy          string    `json:"strategy"`
	Version           string    `json:"version"`
	GitSHA            string    `json:"git_sha"`
	RunID             string    `json:"run_id,omitempty"`
	Blocked           bool      `json:"blocked"`
	Reasons           []string  `json:"reasons,omitempty"`
	GateEnabled       bool      `json:"gate_enabled"`
	GateValid         bool      `json:"gate_valid"`
	GateUp            bool      `json:"gate_up"`
	GateSession       string    `json:"gate_session,omitempty"`
	GateReason        string    `json:"gate_reason,omitempty"`
	PositionQty       int       `json:"position_qty"`
	ProtectionQty     int       `json:"protection_qty"`
	LocalProtection   bool      `json:"local_protection"`
	BrokerProtection  string    `json:"broker_protection"`
	PendingSide       int       `json:"pending_side,omitempty"`
	PendingAgeSeconds float64   `json:"pending_age_seconds,omitempty"`
}

func gitRevision() string {
	if bi, ok := debug.ReadBuildInfo(); ok {
		for _, s := range bi.Settings {
			if s.Key == "vcs.revision" {
				if len(s.Value) > 12 {
					return s.Value[:12]
				}
				return s.Value
			}
		}
	}
	return "unknown"
}

// buildSafety derives the entry permission reasons from durable state and the
// gate snapshot. Empty reasons == a new entry is allowed by this interlock.
func buildSafety(now time.Time, e *Engine, runID string, gateEnabled bool, gate gateState, protected bool) safetyState {
	st := safetyState{
		CheckedAt:        now,
		Strategy:         strategyID,
		Version:          softwareVersion,
		GitSHA:           gitRevision(),
		RunID:            runID,
		GateEnabled:      gateEnabled,
		GateValid:        gate.Valid,
		GateUp:           gate.Up,
		GateSession:      gate.Session,
		GateReason:       gate.Reason,
		LocalProtection:  protected,
		BrokerProtection: "none (paper; local structural stop only)",
	}
	if e != nil {
		if p := e.State.Position; p != nil {
			st.PositionQty = p.Qty
			if p.Stop > 0 {
				st.ProtectionQty = p.Qty
			}
		}
		if p := e.State.Pending; p != nil {
			st.PendingSide = p.Side
			if !p.Since.IsZero() {
				st.PendingAgeSeconds = now.Sub(p.Since).Seconds()
			}
		}
	}
	if gateEnabled {
		switch {
		case !gate.Valid:
			st.Reasons = append(st.Reasons, "trend_gate_unknown: "+gate.Reason)
		case !gate.Up:
			st.Reasons = append(st.Reasons, "trend_gate_down")
		case !gateAllows(gate, now):
			st.Reasons = append(st.Reasons, "trend_gate_stale: "+gate.Session)
		}
	}
	if st.PendingSide != 0 {
		st.Reasons = append(st.Reasons, fmt.Sprintf("pending_order side=%d age=%.0fs", st.PendingSide, st.PendingAgeSeconds))
	}
	if st.PositionQty != 0 {
		st.Reasons = append(st.Reasons, fmt.Sprintf("position_open qty=%d", st.PositionQty))
		if st.ProtectionQty != st.PositionQty {
			st.Reasons = append(st.Reasons, "protection_missing")
		}
	}
	st.Blocked = len(st.Reasons) > 0
	return st
}
