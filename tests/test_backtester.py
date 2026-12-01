import unittest
import numpy as np
import pandas as pd

from src.backtester import StrategyBacktester


class TestStrategyBacktester(unittest.TestCase):
    def test_backtest_runs_and_respects_metrics(self) -> None:
        n = 300
        dates = pd.date_range("2024-01-01", periods=n, freq="B")
        # Sinusoidal uptrend to trigger entries and exits
        x = np.linspace(0, 6 * np.pi, n)
        close = 50.0 + np.arange(n) * 0.12 + 4.0 * np.sin(x)
        df = pd.DataFrame(
            {
                "symbol": "SSI",
                "date": dates,
                "open": close - 0.2,
                "high": close + 0.8,
                "low": close - 0.8,
                "close": close,
                "volume": np.full(n, 1_500_000.0),
            }
        )
        vni_df = pd.DataFrame(
            {
                "symbol": "VNINDEX",
                "date": dates,
                "close": 1200.0 + np.arange(n) * 0.5,
            }
        )
        bt = StrategyBacktester()
        res = bt.run_single("SSI", df, vnindex_df=vni_df, initial_capital=100_000_000.0)

        self.assertFalse(res["equity_curve"].empty)
        self.assertIn("total_return_pct", res["metrics"])
        self.assertIn("max_drawdown_pct", res["metrics"])
        self.assertLessEqual(res["metrics"]["max_drawdown_pct"], 0.0)
        self.assertGreaterEqual(res["metrics"]["win_rate_pct"], 0.0)
        self.assertLessEqual(res["metrics"]["win_rate_pct"], 100.0)


if __name__ == "__main__":
    unittest.main()
