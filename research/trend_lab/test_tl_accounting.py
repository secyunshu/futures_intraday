import math
import unittest

import numpy as np
import pandas as pd

import tl_engine as engine


class TradeAccountingTest(unittest.TestCase):
    def test_trade_net_matches_native_account_at_each_commission(self):
        prices = pd.DataFrame(
            {
                "dt": pd.date_range("2024-01-03 10:45", periods=3, freq="15min"),
                "open": [100, 100, 100],
                "high": [101, 102, 101],
                "low": [99, 98, 99],
                "close": [100, 100, 100],
                "volume": 100,
                "is_rth": True,
                "bar_no": [4, 5, 6],
                "bars_today": 26,
                "sig": [1, 0, 0],
                "atr": 2,
                "stop_px": [99, np.nan, np.nan],
            }
        )
        for fee in (0, 1.25, 3):
            with self.subTest(fee=fee):
                result = engine.run_backtest(
                    prices, slippage=0.25, commission=fee,
                    stop_mode="ref", exit_mode="stop", eod_flat=False,
                )
                self.assertEqual(len(result["trades"]), 1)
                trade = result["trades"].iloc[0]
                self.assertTrue(math.isclose(trade.pnl_net, result["final"] - 100000))
                self.assertEqual(trade.pnl - trade.pnl_net, 2 * fee)
