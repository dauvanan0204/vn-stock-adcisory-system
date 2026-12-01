"""Centralized configuration for Vietnam Stock Advisory & Quantitative Analysis System."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_SQLITE_PATH = DATA_DIR / "market_data.db"


def get_database_url() -> str:
    """Resolve database connection URL from env, Streamlit secrets, or local SQLite fallback."""
    url = os.getenv("DATABASE_URL", "").strip()

    if not url:
        try:
            import streamlit as st

            if "DATABASE_URL" in st.secrets:
                url = str(st.secrets["DATABASE_URL"]).strip()
        except Exception:
            pass

    if not url:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{DEFAULT_SQLITE_PATH.as_posix()}"

    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)

    return url


# Data Ingestion
DEFAULT_SOURCES = ("VCI", "TCBS")
DEFAULT_LOOKBACK_DAYS = 730  # ~2 years to support SMA200 + 1-year backtest
FUNDAMENTAL_REFRESH_DAYS = 7
API_SLEEP_SECONDS = 0.35

# Fallback VN30 list in case upstream listing endpoint is temporarily unavailable
VN30_FALLBACK = [
    "ACB", "BCM", "BID", "BVH", "CTG", "FPT", "GAS", "GVR", "HDB", "HPG",
    "MBB", "MSN", "MWG", "PLX", "POW", "SAB", "SHB", "SSB", "SSI", "STB",
    "TCB", "TPB", "VCB", "VHM", "VIB", "VIC", "VJC", "VNM", "VPB", "VRE",
]

# Technical Analysis Parameters
TA_PARAMS = {
    "sma_short": 20,
    "sma_mid": 50,
    "sma_long": 200,
    "ema_fast": 12,
    "ema_slow": 26,
    "rsi_period": 14,
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_signal": 9,
    "bb_period": 20,
    "bb_std": 2.0,
    "atr_period": 14,
    "vol_ma_period": 20,
}

# Fundamental Thresholds
FA_THRESHOLDS = {
    "min_roe": 15.0,          # %
    "max_pe": 20.0,
    "min_pe": 0.0,
    "min_roa": 5.0,           # %
    "min_growth": 0.0,        # % YoY
}

# Scoring Weights (Total = 100)
SCORE_WEIGHTS = {
    "fundamental_max": 40.0,
    "technical_max": 60.0,
}

# Risk Management
RISK_PARAMS = {
    "atr_sl_multiplier": 2.0,
    "max_sl_pct": 0.08,       # Cap stop-loss at -8% from entry
    "min_rr_ratio": 2.0,      # Minimum Risk:Reward 1:2
    "entry_band_pct": 0.015,  # +/- 1.5% around reference entry
}

# Backtesting Parameters (Vietnam Market Rules)
BACKTEST_PARAMS = {
    "initial_capital": 100_000_000.0,  # 100M VND
    "buy_fee_pct": 0.0015,             # 0.15% brokerage fee
    "sell_fee_pct": 0.0025,            # 0.15% brokerage + 0.10% PIT tax
    "min_holding_days": 2,             # T+2.5 settlement rule
    "risk_free_rate": 0.04,            # 4% annual risk-free rate
    "backtest_days": 365,              # 1 year
}
