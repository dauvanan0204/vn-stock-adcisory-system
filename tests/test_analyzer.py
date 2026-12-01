import unittest
import numpy as np
import pandas as pd

from src.analyzer import StockAnalyzer


def make_mock_ohlcv(n: int = 260, trend: float = 0.25) -> pd.DataFrame:
    dates = pd.date_range("2024-01-01", periods=n, freq="B")
    rng = np.random.default_rng(42)
    base = 50.0 + np.arange(n) * trend + rng.normal(0, 0.4, size=n)
    base = np.maximum(base, 5.0)
    return pd.DataFrame(
        {
            "symbol": "FPT",
            "date": dates,
            "open": base - 0.2,
            "high": base + 0.6,
            "low": base - 0.6,
            "close": base,
            "volume": rng.integers(800_000, 2_000_000, size=n).astype(float),
        }
    )


class TestStockAnalyzer(unittest.TestCase):
    def setUp(self) -> None:
        self.analyzer = StockAnalyzer()

    def test_technical_indicators_columns_and_bounds(self) -> None:
        df = make_mock_ohlcv(260)
        out = self.analyzer.compute_technical_indicators(df)
        expected_cols = {
            "SMA_20", "SMA_50", "SMA_200", "EMA_12", "EMA_26",
            "RSI_14", "MACD", "MACD_signal", "MACD_hist",
            "BB_upper", "BB_middle", "BB_lower", "ATR_14",
            "Vol_MA20", "Vol_Ratio", "Support_20d",
            "macd_cross_up", "rsi_bearish_divergence",
        }
        self.assertTrue(expected_cols.issubset(set(out.columns)))
        valid_rsi = out["RSI_14"].dropna()
        self.assertTrue((valid_rsi >= 0).all() and (valid_rsi <= 100).all())
        self.assertTrue((out["BB_upper"] >= out["BB_middle"]).all())
        self.assertTrue((out["BB_middle"] >= out["BB_lower"]).all())

    def test_evaluate_fundamental_passing(self) -> None:
        fund_df = pd.DataFrame(
            [
                {"year": 2026, "quarter": 3, "pe": 15.2, "pb": 2.4, "roe": 22.5, "roa": 9.1, "eps": 4500, "net_profit": 1200, "rev_growth_yoy": 18.0, "profit_growth_yoy": 21.0},
                {"year": 2026, "quarter": 2, "pe": 14.8, "pb": 2.3, "roe": 21.0, "roa": 8.9, "eps": 4300, "net_profit": 1100, "rev_growth_yoy": 15.0, "profit_growth_yoy": 19.0},
            ]
        )
        res = self.analyzer.evaluate_fundamental(fund_df)
        self.assertTrue(res["has_data"])
        self.assertTrue(res["is_profitable"])
        self.assertTrue(res["good_roe"])
        self.assertTrue(res["fair_valuation"])
        self.assertTrue(res["positive_growth"])


if __name__ == "__main__":
    unittest.main()
