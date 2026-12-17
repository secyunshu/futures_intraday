# Owner adoption record — 2026-12-17

- The repository owner instructed direct promotion of the frozen `HALF_FAIL` candidate in `research/mnq_r8_20261214` to the PAPER standard default.
- Direct promotion bypasses the R8 forward-observation protocol. This is an owner decision, not an independent out-of-sample validation.
- New version: **MNQ v1.3 PAPER** = v1.2 (v1.1 long + daily SMA200 gate) + ORB HALF_FAIL.
- Specification: `docs/trend_lab/RULES_V1_3.md`.
- Go default: `mnq-v11` `run --paper` now defaults to `--half-fail=true`; `--half-fail=false` retains the legacy v1.2 path for comparison.
- Evidence status remains **WEAK_EVIDENCE / PAPER_ONLY**. No live-readiness claim, no service restart or deployment was performed by this change.
- R8 `FORWARD_PROTOCOL.md` / `forward_observation_protocol.json` remain historical protocol documents; they were not launched.
