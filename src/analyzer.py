"""Module 2: Technical & Fundamental Analysis Engine."""

from __future__ import annotations

import numpy as np
import pandas as pd

from config import FA_THRESHOLDS, TA_PARAMS

try:
    import pandas_ta as ta  # type: ignore
except ImportError:  # pragma: no cover - pure pandas fallback used when pandas-ta is absent
    ta = None


class StockAnalyzer:
    """Computes technical indicators and evaluates fundamental health."""

    def __init__(
        self,
        ta_params: dict | None = None,
        fa_thresholds: dict | None = None,
    ) -> None:
        self.ta_params = ta_params or TA_PARAMS
        self.fa_thresholds = fa_thresholds or FA_THRESHOLDS

    @staticmethod
    def _compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
        delta = close.diff()
        gain = delta.clip(lower=0.0)
        loss = (-delta).clip(lower=0.0)
        avg_gain = gain.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0.0, np.nan)
        rsi = 100.0 - (100.0 / (1.0 + rs))
        # Handle edge cases where avg_loss == 0 (pure uptrend) or avg_gain == 0
        rsi = rsi.where(avg_loss != 0.0, 100.0)
        return rsi

    @staticmethod
    def _compute_atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
        prev_close = df["close"].shift(1)
        tr = pd.concat(
            [
                df["high"] - df["low"],
                (df["high"] - prev_close).abs(),
                (df["low"] - prev_close).abs(),
            ],
            axis=1,
        ).max(axis=1)
        return tr.ewm(alpha=1.0 / period, min_periods=period, adjust=False).mean()

    def compute_technical_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """Compute trend, momentum, volatility, volume indicators & signal flags."""
        if df.empty:
            return df.copy()

        out = df.sort_values("date").reset_index(drop=True).copy()
        p = self.ta_params

        close = out["close"].astype(float)
        volume = out["volume"].astype(float)

        # Trend
        out["SMA_20"] = close.rolling(p["sma_short"], min_periods=1).mean()
        out["SMA_50"] = close.rolling(p["sma_mid"], min_periods=1).mean()
        out["SMA_200"] = close.rolling(p["sma_long"], min_periods=1).mean()
        out["EMA_12"] = close.ewm(span=p["ema_fast"], adjust=False).mean()
        out["EMA_26"] = close.ewm(span=p["ema_slow"], adjust=False).mean()

        # Momentum: RSI(14) & MACD(12, 26, 9)
        if ta is not None and len(out) >= p["rsi_period"]:
            rsi_s = ta.rsi(close, length=p["rsi_period"])
            out["RSI_14"] = rsi_s if rsi_s is not None else self._compute_rsi(close, p["rsi_period"])
        else:
            out["RSI_14"] = self._compute_rsi(close, p["rsi_period"])

        ema_f = close.ewm(span=p["macd_fast"], adjust=False).mean()
        ema_s = close.ewm(span=p["macd_slow"], adjust=False).mean()
        out["MACD"] = ema_f - ema_s
        out["MACD_signal"] = out["MACD"].ewm(span=p["macd_signal"], adjust=False).mean()
        out["MACD_hist"] = out["MACD"] - out["MACD_signal"]

        # Volatility: Bollinger Bands(20, 2) & ATR(14)
        bb_mid = close.rolling(p["bb_period"], min_periods=1).mean()
        bb_std = close.rolling(p["bb_period"], min_periods=1).std(ddof=0).fillna(0.0)
        out["BB_middle"] = bb_mid
        out["BB_upper"] = bb_mid + p["bb_std"] * bb_std
        out["BB_lower"] = bb_mid - p["bb_std"] * bb_std

        if ta is not None and len(out) >= p["atr_period"]:
            atr_s = ta.atr(out["high"], out["low"], close, length=p["atr_period"])
            out["ATR_14"] = atr_s if atr_s is not None else self._compute_atr(out, p["atr_period"])
        else:
            out["ATR_14"] = self._compute_atr(out, p["atr_period"])

        # Volume & Support
        out["Vol_MA20"] = volume.rolling(p["vol_ma_period"], min_periods=1).mean()
        out["Vol_Ratio"] = (volume / out["Vol_MA20"].replace(0.0, np.nan)).fillna(1.0)
        out["Support_20d"] = out["low"].rolling(20, min_periods=1).min()

        # Event flags
        prev_macd = out["MACD"].shift(1)
        prev_sig = out["MACD_signal"].shift(1)
        cross_today = (out["MACD"] > out["MACD_signal"]) & (prev_macd <= prev_sig)
        out["macd_cross_up"] = cross_today.rolling(3, min_periods=1).max().fillna(0).astype(bool)

        # Simple bearish RSI divergence over 14-day window:
        # Price makes a 14-day high while RSI is below its 14-day peak by >= 3 points
        price_high_14 = close.rolling(14, min_periods=5).max()
        rsi_high_14 = out["RSI_14"].rolling(14, min_periods=5).max()
        out["rsi_bearish_divergence"] = (
            (close >= price_high_14 * 0.995)
            & (out["RSI_14"] < rsi_high_14 - 3.0)
            & (rsi_high_14 >= 60.0)
        ).fillna(False)

        return out

    def evaluate_fundamental(self, fund_df: pd.DataFrame) -> dict:
        """Evaluate latest 4 quarters of fundamental metrics against screening thresholds."""
        if fund_df.empty:
            return {
                "has_data": False,
                "pe": None,
                "pb": None,
                "roe": None,
                "roa": None,
                "eps": None,
                "avg_rev_growth_4q": None,
                "avg_profit_growth_4q": None,
                "is_profitable": False,
                "good_roe": False,
                "fair_valuation": False,
                "positive_growth": False,
            }

        df = fund_df.sort_values(["year", "quarter"], ascending=[False, False]).reset_index(drop=True)
        latest = df.iloc[0]
        recent_4q = df.head(4)

        def _val(col: str) -> float | None:
            v = latest.get(col)
            return None if v is None or pd.isna(v) else float(v)

        pe = _val("pe")
        pb = _val("pb")
        roe = _val("roe")
        roa = _val("roa")
        eps = _val("eps")
        net_profit = _val("net_profit")

        rev_g_series = recent_4q["rev_growth_yoy"].dropna() if "rev_growth_yoy" in recent_4q else pd.Series(dtype=float)
        prof_g_series = recent_4q["profit_growth_yoy"].dropna() if "profit_growth_yoy" in recent_4q else pd.Series(dtype=float)

        avg_rev_growth = float(rev_g_series.mean()) if not rev_g_series.empty else None
        avg_prof_growth = float(prof_g_series.mean()) if not prof_g_series.empty else None

        t = self.fa_thresholds
        is_profitable = (eps is not None and eps > 0) or (net_profit is not None and net_profit > 0)
        good_roe = roe is not None and roe >= t["min_roe"]
        fair_valuation = pe is not None and t["min_pe"] < pe <= t["max_pe"]
        positive_growth = (
            (avg_prof_growth is not None and avg_prof_growth > t["min_growth"])
            or (avg_rev_growth is not None and avg_rev_growth > t["min_growth"])
        )

        return {
            "has_data": True,
            "pe": pe,
            "pb": pb,
            "roe": roe,
            "roa": roa,
            "eps": eps,
            "avg_rev_growth_4q": avg_rev_growth,
            "avg_profit_growth_4q": avg_prof_growth,
            "is_profitable": bool(is_profitable),
            "good_roe": bool(good_roe),
            "fair_valuation": bool(fair_valuation),
            "positive_growth": bool(positive_growth),
        }
