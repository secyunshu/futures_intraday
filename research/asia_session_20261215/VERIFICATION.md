# Independent verification report (asia_session_20261215)

- Plan SHA-256: `e982675cce0a5ae3b87c7da7cfb106ee761aa78f4140ead293914f6915c6ab73`
- Result: **PASS**; 1362 checks, 0 failed.
- Command: `python futures_intraday/research/asia_session_20261215/src/verify.py` (exit 0)
- Raw verification (authoritative): `.research_cache/asia_session_20261215/results/verification.json`; copy: `results/verification.json`; markdown: `VERIFICATION.md` (cache + research copy).

## Key verified facts

- A: 600/849/466,610.86; daily max diff 0.00; entry/exit fills exact (see A_BASELINE.md).
- Raw 15m schedule rebuilt independently from local CASH calendars (XTKS/XHKG/XSHG) + bars: cash holidays, announced half-days, roll proxy, zero-volume/alignment, r/q, signal, entry/exit availability and target ET times match. Old eligible=False/trade_ok=True dates are cash holidays and now excluded; exit-bar absence does not change signal/entry; cash holidays are not in q.
- Native account ending equity reconciled from fills (gross + commission + extra stress slip, OSE PIT USDJPY, MHI 7.8, CN USD) within $0.01 for M/P/A/P_* arms.
- P/M attribution: P−M = Asia net + MNQ net change; P_NOASIA == M.
- Shock entry/exit timestamps, open±1-tick fills and $3/side commissions match raw schedule; one Asia entry per Beijing date; zero MNQ/Asia overlap; zero Asia cross-day residual; zero squeezed MNQ entries; exposure caps verified; funnel/stress protection/centered-p/Holm independently recomputed.
- B upper bound 583 dates / 216 review/555 2022-26; expansion actual counts checked; A/B/C/D artifacts present.
- cbb_ci independently recomputed for 5/20/60: Sharpe difference annualized sqrt(252), drawdown paths include initial equity 1.0, CAGR difference uses actual sample span (1805 days / 4.9418 years); arithmetic mean*252 reported separately and labelled as arithmetic, not CAGR.
- Gate `all_pass` is false (economic failure); no promotion/forward/paper is asserted.

## Failed checks

- None.
