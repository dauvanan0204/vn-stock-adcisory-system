"""Module 4: Historical Backtesting Engine (T+2.5, VN Fees & VN-Index Benchmark)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from config import BACKTEST_PARAMS
from src.analyzer import StockAnalyzer
from src.recommender import StockRecommender


class StrategyBacktester:
    """Backtests the scoring & signal strategy over historical OHLCV data."""

    def __init__(
        self,
        analyzer: StockAnalyzer | None = None,
        recommender: StockRecommender | None = None,
        params: dict | None = None,
    ) -> None:
        self.analyzer = analyzer or StockAnalyzer()
        self.recommender = recommender or StockRecommender()
        self.params = params or BACKTEST_PARAMS

    def run_single(
        self,
        symbol: str,
        ohlcv_df: pd.DataFrame,
        vnindex_df: pd.DataFrame | None = None,
        fa_eval: dict | None = None,
        initial_capital: float | None = None,
    ) -> dict:
        """Backtest strategy on a single stock over the most recent 1-year window."""
        capital_init = float(initial_capital or self.params["initial_capital"])
        if ohlcv_df.empty or len(ohlcv_df) < 60:
            return self._empty_result(capital_init)

        ta_df = self.analyzer.compute_technical_indicators(ohlcv_df)
        ta_df["date"] = pd.to_datetime(ta_df["date"])

        cutoff_date = ta_df["date"].max() - pd.Timedelta(days=self.params["backtest_days"])
        # Keep index mapping into ta_df so SMA200 is already warmed up
        eval_indices = ta_df.index[ta_df["date"] >= cutoff_date].tolist()
        if len(eval_indices) < 10:
            eval_indices = list(range(max(0, len(ta_df) - 250), len(ta_df)))

        buy_fee = self.params["buy_fee_pct"]
        sell_fee = self.params["sell_fee_pct"]
        min_hold = self.params["min_holding_days"]

        cash = capital_init
        shares = 0.0
        entry_price = 0.0
        entry_date = None
        entry_idx = -1
        stop_loss = 0.0
        take_profit = 0.0

        trades: list[dict] = []
        equity_rows: list[dict] = []

        for pos, i in enumerate(eval_indices):
            row = ta_df.iloc[i]
            cur_date = row["date"]
            cur_open = float(row["open"])
            cur_high = float(row["high"])
            cur_low = float(row["low"])
            cur_close = float(row["close"])

            # Check exits on existing position (T+2.5 rule enforced)
            if shares > 0 and (i - entry_idx) >= min_hold:
                exit_price = None
                exit_reason = None

                if cur_low <= stop_loss:
                    exit_price = min(cur_open, stop_loss) if cur_open < stop_loss else stop_loss
                    exit_reason = "Stop-Loss"
                elif cur_high >= take_profit:
                    exit_price = max(cur_open, take_profit) if cur_open > take_profit else take_profit
                    exit_reason = "Take-Profit"
                elif i > eval_indices[0]:
                    prev_slice = ta_df.iloc[:i]
                    prev_rec = self.recommender.evaluate(symbol, prev_slice, fa_eval)
                    if prev_rec.get("signal") == "SELL":
                        exit_price = cur_open
                        exit_reason = "SELL Signal"

                if exit_price is not None:
                    gross_proceeds = shares * exit_price
                    net_proceeds = gross_proceeds * (1.0 - sell_fee)
                    cost_basis = shares * entry_price * (1.0 + buy_fee)
                    pnl = net_proceeds - cost_basis
                    pnl_pct = (pnl / cost_basis) * 100.0 if cost_basis > 0 else 0.0

                    cash += net_proceeds
                    trades.append(
                        {
                            "symbol": symbol,
                            "entry_date": entry_date.strftime("%Y-%m-%d"),
                            "entry_price": round(entry_price, 2),
                            "exit_date": cur_date.strftime("%Y-%m-%d"),
                            "exit_price": round(exit_price, 2),
                            "reason": exit_reason,
                            "pnl": round(pnl, 2),
                            "pnl_pct": round(pnl_pct, 2),
                        }
                    )
                    shares = 0.0
                    entry_price = 0.0
                    entry_date = None
                    entry_idx = -1

            # Check entry using previous day's signal -> execute at today's Open (no look-ahead)
            if shares == 0 and pos > 0:
                prev_slice = ta_df.iloc[:i]
                prev_rec = self.recommender.evaluate(symbol, prev_slice, fa_eval)
                if prev_rec.get("signal") in {"STRONG BUY", "BUY"} and cur_open > 0:
                    investable = cash / (1.0 + buy_fee)
                    shares = investable / cur_open
                    cash = 0.0
                    entry_price = cur_open
                    entry_date = cur_date
                    entry_idx = i
                    # Anchor SL/TP to actual fill price
                    sl_dist = max(prev_rec["close"] - prev_rec["stop_loss"], prev_rec["close"] * 0.02)
                    tp_dist = max(prev_rec["take_profit"] - prev_rec["close"], sl_dist * 2.0)
                    stop_loss = max(cur_open - sl_dist, cur_open * 0.92)
                    take_profit = cur_open + tp_dist

            equity = cash + shares * cur_close
            equity_rows.append({"date": cur_date, "strategy_equity": equity})

        # Close open position at last close for mark-to-market reporting
        if shares > 0:
            last_row = ta_df.iloc[eval_indices[-1]]
            last_close = float(last_row["close"])
            net_proceeds = shares * last_close * (1.0 - sell_fee)
            cost_basis = shares * entry_price * (1.0 + buy_fee)
            pnl = net_proceeds - cost_basis
            pnl_pct = (pnl / cost_basis) * 100.0 if cost_basis > 0 else 0.0
            trades.append(
                {
                    "symbol": symbol,
                    "entry_date": entry_date.strftime("%Y-%m-%d"),
                    "entry_price": round(entry_price, 2),
                    "exit_date": last_row["date"].strftime("%Y-%m-%d"),
                    "exit_price": round(last_close, 2),
                    "reason": "Mark-to-Market",
                    "pnl": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                }
            )

        eq_df = pd.DataFrame(equity_rows)
        eq_df = self._attach_benchmark(eq_df, vnindex_df, capital_init)
        metrics = self._compute_metrics(eq_df, trades, capital_init)
        return {
            "equity_curve": eq_df,
            "trades_history": pd.DataFrame(trades),
            "metrics": metrics,
        }

    def _attach_benchmark(
        self,
        eq_df: pd.DataFrame,
        vnindex_df: pd.DataFrame | None,
        capital_init: float,
    ) -> pd.DataFrame:
        if eq_df.empty:
            return eq_df
        out = eq_df.copy()
        if vnindex_df is not None and not vnindex_df.empty:
            vni = vnindex_df[["date", "close"]].copy()
            vni["date"] = pd.to_datetime(vni["date"])
            vni = vni.sort_values("date").rename(columns={"close": "vni_close"})
            out = out.merge(vni, on="date", how="left")
            out["vni_close"] = out["vni_close"].ffill().bfill()
            first_vni = float(out["vni_close"].iloc[0])
            if first_vni > 0:
                out["benchmark_equity"] = capital_init * (out["vni_close"] / first_vni)
            else:
                out["benchmark_equity"] = capital_init
            out = out.drop(columns=["vni_close"])
        else:
            out["benchmark_equity"] = capital_init

        rolling_peak = out["strategy_equity"].cummax()
        out["drawdown_pct"] = ((out["strategy_equity"] - rolling_peak) / rolling_peak) * 100.0
        return out

    def _compute_metrics(
        self,
        eq_df: pd.DataFrame,
        trades: list[dict],
        capital_init: float,
    ) -> dict:
        if eq_df.empty:
            return self._empty_metrics()

        final_eq = float(eq_df["strategy_equity"].iloc[-1])
        total_return = ((final_eq - capital_init) / capital_init) * 100.0

        final_bm = float(eq_df["benchmark_equity"].iloc[-1])
        bm_return = ((final_bm - capital_init) / capital_init) * 100.0

        max_dd = float(eq_df["drawdown_pct"].min()) if "drawdown_pct" in eq_df else 0.0

        daily_ret = eq_df["strategy_equity"].pct_change().dropna()
        if len(daily_ret) > 1 and daily_ret.std() > 0:
            rf_daily = self.params["risk_free_rate"] / 252.0
            sharpe = float(((daily_ret.mean() - rf_daily) / daily_ret.std()) * np.sqrt(252.0))
        else:
            sharpe = 0.0

        num_trades = len(trades)
        if num_trades > 0:
            wins = [t for t in trades if t["pnl"] > 0]
            losses = [t for t in trades if t["pnl"] <= 0]
            win_rate = (len(wins) / num_trades) * 100.0
            gross_profit = sum(t["pnl"] for t in wins)
            gross_loss = abs(sum(t["pnl"] for t in losses))
            profit_factor = (gross_profit / gross_loss) if gross_loss > 0 else (99.9 if gross_profit > 0 else 0.0)
        else:
            win_rate = 0.0
            profit_factor = 0.0

        return {
            "total_return_pct": round(total_return, 2),
            "benchmark_return_pct": round(bm_return, 2),
            "alpha_pct": round(total_return - bm_return, 2),
            "win_rate_pct": round(win_rate, 2),
            "max_drawdown_pct": round(max_dd, 2),
            "profit_factor": round(profit_factor, 2),
            "sharpe_ratio": round(sharpe, 2),
            "num_trades": num_trades,
        }

    @staticmethod
    def _empty_metrics() -> dict:
        return {
            "total_return_pct": 0.0,
            "benchmark_return_pct": 0.0,
            "alpha_pct": 0.0,
            "win_rate_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "profit_factor": 0.0,
            "sharpe_ratio": 0.0,
            "num_trades": 0,
        }

    def _empty_result(self, capital_init: float) -> dict:
        return {
            "equity_curve": pd.DataFrame(
                columns=["date", "strategy_equity", "benchmark_equity", "drawdown_pct"]
            ),
            "trades_history": pd.DataFrame(),
            "metrics": self._empty_metrics(),
        }
