from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from replay import load_prices, replay_digest, run_demo, run_history


class ReplayChecks(TestCase):
    def test_input_guard_rejects_malformed_ohlc_before_simulating(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.csv"
            path.write_text("dt,open,high,low,close,volume\n2026-01-05,10,9,8,10,100\n")
            with self.assertRaisesRegex(ValueError, "OHLC"):
                load_prices(path)

    def test_demo_uses_broker_trades_and_common_benchmark_dates(self) -> None:
        with TemporaryDirectory() as tmp:
            results = run_demo(Path(tmp))
        self.assertGreater(results.mnq_trades, 0)
        self.assertGreater(results.mnq_peak_lots, 0)
        self.assertEqual(results.mnq_days, results.qqq_days)

    def test_valid_but_different_prices_do_not_pass_the_frozen_input_gate(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / "mnq_raw.csv").write_text(
                "dt,open,high,low,close,volume\n2026-01-05,10,11,9,10,100\n"
            )
            with self.assertRaisesRegex(ValueError, "input mismatch"):
                run_history(path, path / "results", allow_input_drift=False)
            self.assertFalse((path / "results").exists())

    def test_volume_only_revision_can_match_the_replay_inputs(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bar.csv"
            path.write_text(
                "dt,open,high,low,close,volume\n2026-01-05,10,11,9,10,100\n"
            )
            frame = load_prices(path)
        self.assertEqual(
            replay_digest(frame), replay_digest(frame.assign(volume=102.0))
        )
        self.assertNotEqual(
            replay_digest(frame), replay_digest(frame.assign(volume=0.0))
        )
        self.assertNotEqual(
            replay_digest(frame), replay_digest(frame.assign(close=10.5))
        )
