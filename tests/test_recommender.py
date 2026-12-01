import unittest
import numpy as np
import pandas as pd

from src.analyzer import StockAnalyzer
from src.recommender import StockRecommender


class TestStockRecommender(unittest.TestCase):
    def setUp(self) -> None:
        self.analyzer = StockAnalyzer()
        self.recommender = StockRecommender()

    def test_scoring_bounds_and_rr_ratio(self) -> None:
        n = 260
        dates = pd.date_range("2024-01-01", periods=n, freq="B")
        close = 50.0 + np.arange(n) * 0.25
        df = pd.DataFrame(
            {
                "symbol": "FPT",
                "date": dates,
                "open": close - 0.3,
                "high": close + 0.5,
                "low": close - 0.5,
                "close": close,
                "volume": np.full(n, 1_000_000.0),
            }
        )
        df.loc[df.index[-1], "volume"] = 2_000_000.0  # Volume spike
        ta_df = self.analyzer.compute_technical_indicators(df)
        fa_eval = {
            "has_data": True,
            "pe": 14.0,
            "pb": 2.2,
            "roe": 23.0,
            "roa": 10.0,
            "eps": 5000.0,
            "avg_rev_growth_4q": 18.0,
            "avg_profit_growth_4q": 22.0,
            "is_profitable": True,
            "good_roe": True,
            "fair_valuation": True,
            "positive_growth": True,
        }
        rec = self.recommender.evaluate("FPT", ta_df, fa_eval)
        self.assertGreaterEqual(rec["total_score"], 0.0)
        self.assertLessEqual(rec["total_score"], 100.0)
        self.assertLess(rec["stop_loss"], rec["close"])
        self.assertGreater(rec["take_profit"], rec["close"])
        self.assertGreaterEqual(rec["rr_ratio"], 2.0)

    def test_sell_signal_on_high_volume_breakdown(self) -> None:
        n = 220
        dates = pd.date_range("2024-01-01", periods=n, freq="B")
        close = np.full(n, 80.0)
        close[-1] = 65.0  # Sharp breakdown below SMA20/SMA50
        df = pd.DataFrame(
            {
                "symbol": "HPG",
                "date": dates,
                "open": close + 1.0,
                "high": close + 1.5,
                "low": close - 1.0,
                "close": close,
                "volume": np.full(n, 1_000_000.0),
            }
        )
        df.loc[df.index[-1], "volume"] = 2_200_000.0
        ta_df = self.analyzer.compute_technical_indicators(df)
        rec = self.recommender.evaluate("HPG", ta_df, {"has_data": False})
        self.assertEqual(rec["signal"], "SELL")


if __name__ == "__main__":
    unittest.main()
