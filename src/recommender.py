"""Module 3: Stock Scoring (0-100), Signal Generation & Risk Management Engine."""

from __future__ import annotations

import pandas as pd

from config import RISK_PARAMS


class StockRecommender:
    """Scores stocks (40% Fundamental + 60% Technical), generates signals & Entry/SL/TP."""

    def __init__(self, risk_params: dict | None = None) -> None:
        self.risk_params = risk_params or RISK_PARAMS

    def score_fundamental(self, fa: dict) -> float:
        """Compute Fundamental Score on a 0 - 40 scale."""
        if not fa or not fa.get("has_data"):
            return 15.0  # Neutral baseline when BCTC is unavailable (e.g. missing quarter)

        score = 0.0
        roe = fa.get("roe")
        pe = fa.get("pe")
        roa = fa.get("roa")
        rev_g = fa.get("avg_rev_growth_4q")
        prof_g = fa.get("avg_profit_growth_4q")

        # 1. ROE (max 12 pts)
        if roe is not None:
            if roe >= 20.0:
                score += 12.0
            elif roe >= 15.0:
                score += 9.0
            elif roe >= 10.0:
                score += 5.0

        # 2. Valuation P/E (max 10 pts)
        if pe is not None:
            if 0 < pe <= 12.0:
                score += 10.0
            elif 12.0 < pe <= 20.0:
                score += 7.0
            elif pe > 20.0:
                score += 2.0

        # 3. 4-Quarter Growth (max 12 pts)
        if prof_g is not None and rev_g is not None:
            if prof_g >= 15.0 and rev_g >= 10.0:
                score += 12.0
            elif prof_g > 0 and rev_g > 0:
                score += 8.0
            elif prof_g > 0 or rev_g > 0:
                score += 4.0
        elif prof_g is not None and prof_g > 0:
            score += 6.0

        # 4. Profitability & ROA (max 6 pts)
        if fa.get("is_profitable"):
            score += 3.0
        if roa is not None and roa >= 5.0:
            score += 3.0

        return round(min(40.0, max(0.0, score)), 2)

    def score_technical(self, row: pd.Series) -> float:
        """Compute Technical Score on a 0 - 60 scale."""
        score = 0.0
        close = float(row["close"])
        sma20 = float(row.get("SMA_20", close))
        sma50 = float(row.get("SMA_50", close))
        sma200 = float(row.get("SMA_200", close))
        rsi = float(row.get("RSI_14", 50.0))
        macd = float(row.get("MACD", 0.0))
        macd_sig = float(row.get("MACD_signal", 0.0))
        macd_hist = float(row.get("MACD_hist", 0.0))
        vol_ratio = float(row.get("Vol_Ratio", 1.0))
        open_p = float(row.get("open", close))

        # 1. Trend structure (max 20 pts)
        if close > sma50 > sma200:
            score += 20.0
        elif close > sma50 and close > sma20:
            score += 13.0
        elif close > sma50 or close > sma200:
            score += 8.0

        # 2. RSI Momentum (max 15 pts)
        if 45.0 <= rsi <= 65.0:
            score += 15.0
        elif (40.0 <= rsi < 45.0) or (65.0 < rsi <= 70.0):
            score += 8.0
        elif rsi > 70.0:
            score += 3.0  # Overbought penalty

        # 3. MACD Signal (max 15 pts)
        if bool(row.get("macd_cross_up", False)) or (macd > macd_sig and macd_hist > 0):
            score += 15.0
        elif macd > macd_sig:
            score += 10.0
        elif macd > 0:
            score += 5.0

        # 4. Money Flow / Volume (max 10 pts)
        is_green = close >= open_p
        if vol_ratio >= 1.5 and is_green:
            score += 10.0
        elif vol_ratio >= 1.1 and is_green:
            score += 6.0
        elif vol_ratio >= 1.0:
            score += 3.0

        return round(min(60.0, max(0.0, score)), 2)

    def calculate_risk_levels(self, row: pd.Series) -> dict:
        """Calculate Entry Zone, Stop-Loss (ATR & Support), and Take-Profit (R:R >= 1:2)."""
        close = float(row["close"])
        atr = float(row.get("ATR_14", close * 0.02))
        if pd.isna(atr) or atr <= 0:
            atr = close * 0.02

        support_20d = float(row.get("Support_20d", close * 0.94))
        if pd.isna(support_20d) or support_20d <= 0:
            support_20d = close * 0.94

        rp = self.risk_params
        entry_low = round(close * (1.0 - rp["entry_band_pct"]), 2)
        entry_high = round(close * (1.0 + rp["entry_band_pct"] * 0.67), 2)

        sl_atr = close - rp["atr_sl_multiplier"] * atr
        sl_support = support_20d * 0.985
        sl_cap = close * (1.0 - rp["max_sl_pct"])

        candidates = [sl_atr, sl_cap]
        if sl_support < close * 0.99:
            candidates.append(sl_support)

        stop_loss = round(max(candidates), 2)
        if stop_loss >= close:
            stop_loss = round(close * (1.0 - rp["max_sl_pct"]), 2)

        risk = max(close - stop_loss, close * 0.01)
        take_profit = round(close + rp["min_rr_ratio"] * risk, 2)
        rr_ratio = round((take_profit - close) / risk, 2)

        return {
            "entry_low": entry_low,
            "entry_high": entry_high,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "rr_ratio": rr_ratio,
        }

    def evaluate(
        self,
        symbol: str,
        ta_df: pd.DataFrame,
        fa_eval: dict | None = None,
    ) -> dict:
        """Produce complete scoring, signal, and risk management output for a stock."""
        if ta_df.empty:
            return {}

        row = ta_df.iloc[-1]
        prev_row = ta_df.iloc[-2] if len(ta_df) >= 2 else row

        fa = fa_eval or {"has_data": False}
        f_score = self.score_fundamental(fa)
        t_score = self.score_technical(row)
        total_score = round(f_score + t_score, 2)

        close = float(row["close"])
        sma20 = float(row.get("SMA_20", close))
        sma50 = float(row.get("SMA_50", close))
        sma200 = float(row.get("SMA_200", close))
        rsi = float(row.get("RSI_14", 50.0))
        macd = float(row.get("MACD", 0.0))
        macd_sig = float(row.get("MACD_signal", 0.0))
        vol_ratio = float(row.get("Vol_Ratio", 1.0))
        bearish_div = bool(row.get("rsi_bearish_divergence", False))

        prev_close = float(prev_row["close"])
        prev_sma20 = float(prev_row.get("SMA_20", prev_close))
        broke_sma20 = (prev_close >= prev_sma20) and (close < sma20)
        broke_support_high_vol = ((close < sma50) or broke_sma20) and (vol_ratio >= 1.3)

        # Signal Generation
        if broke_support_high_vol:
            signal = "SELL"
        elif bearish_div or (close < sma20 and rsi < 45.0):
            signal = "WARNING"
        elif (
            total_score >= 80.0
            and close > sma50 > sma200
            and 45.0 <= rsi <= 65.0
            and macd > macd_sig
            and vol_ratio >= 1.5
            and (not fa.get("has_data") or (fa.get("good_roe") and fa.get("fair_valuation")))
        ):
            signal = "STRONG BUY"
        elif total_score >= 65.0 and close > sma50 and rsi <= 70.0:
            signal = "BUY"
        elif close > sma50 and rsi > 70.0:
            signal = "HOLD"
        elif total_score >= 50.0:
            signal = "HOLD"
        else:
            signal = "WARNING"

        risk_levels = self.calculate_risk_levels(row)
        date_val = row["date"]
        date_str = date_val.strftime("%Y-%m-%d") if hasattr(date_val, "strftime") else str(date_val)[:10]

        return {
            "symbol": symbol,
            "date": date_str,
            "close": round(close, 2),
            "fundamental_score": f_score,
            "technical_score": t_score,
            "total_score": total_score,
            "signal": signal,
            **risk_levels,
            "rsi_14": round(rsi, 2),
            "vol_ratio": round(vol_ratio, 2),
        }

    @staticmethod
    def generate_narrative(
        symbol: str,
        ta_df: pd.DataFrame,
        fa_eval: dict,
        rec: dict,
    ) -> str:
        """Generate a human-readable Vietnamese investment commentary."""
        if ta_df.empty or not rec:
            return f"Chưa đủ dữ liệu để phân tích mã **{symbol}**."

        row = ta_df.iloc[-1]
        close = float(row["close"])
        sma20 = float(row.get("SMA_20", close))
        sma50 = float(row.get("SMA_50", close))
        sma200 = float(row.get("SMA_200", close))
        rsi = float(row.get("RSI_14", 50.0))
        macd = float(row.get("MACD", 0.0))
        macd_sig = float(row.get("MACD_signal", 0.0))
        vol_ratio = float(row.get("Vol_Ratio", 1.0))

        # Trend description
        if close > sma50 > sma200:
            trend_txt = "đang duy trì **xu hướng tăng trung-dài hạn vững chắc** (Giá > SMA50 > SMA200)"
        elif close > sma50:
            trend_txt = "đang ở **nhịp tăng ngắn-trung hạn** (Giá > SMA50)"
        elif close < sma20 and close < sma50:
            trend_txt = "đang trong **xu hướng suy yếu** (Giá nằm dưới cả SMA20 và SMA50)"
        else:
            trend_txt = "đang **đi ngang tích lũy** quanh các đường trung bình động"

        # Momentum & Money flow
        if rsi > 70:
            rsi_txt = f"RSI(14) đạt **{rsi:.1f}** (vùng quá mua, cần thận trọng rủi ro điều chỉnh ngắn hạn)"
        elif 45 <= rsi <= 65:
            rsi_txt = f"RSI(14) ở mức **{rsi:.1f}** (vùng động lượng tích cực, còn dư địa tăng)"
        else:
            rsi_txt = f"RSI(14) ở mức **{rsi:.1f}** (động lượng yếu/trung tính)"

        macd_txt = "MACD nằm trên Signal (tín hiệu tích cực)" if macd > macd_sig else "MACD nằm dưới Signal (chưa xác nhận đảo chiều tăng)"
        vol_txt = (
            f"Dòng tiền đột biến với khối lượng gấp **{vol_ratio:.2f}x** trung bình 20 phiên"
            if vol_ratio >= 1.5
            else f"Thanh khoản ở mức **{vol_ratio:.2f}x** trung bình 20 phiên"
        )

        # Fundamental
        if fa_eval.get("has_data"):
            pe = fa_eval.get("pe")
            roe = fa_eval.get("roe")
            prof_g = fa_eval.get("avg_profit_growth_4q")
            pe_str = f"{pe:.1f}" if pe is not None else "N/A"
            roe_str = f"{roe:.1f}%" if roe is not None else "N/A"
            pg_str = f"{prof_g:+.1f}%" if prof_g is not None else "N/A"
            fa_txt = (
                f"Về cơ bản, doanh nghiệp có **P/E = {pe_str}**, **ROE = {roe_str}**, "
                f"tăng trưởng LNST bình quân 4 quý đạt **{pg_str}**."
            )
        else:
            fa_txt = "Chưa có đầy đủ dữ liệu BCTC quý gần nhất để đánh giá định giá cơ bản."

        action_txt = (
            f"Khuyến nghị **{rec['signal']}** (Tổng điểm **{rec['total_score']}/100**). "
            f"Vùng mua tham khảo: **{rec['entry_low']:,.2f} – {rec['entry_high']:,.2f}**, "
            f"Cắt lỗ (SL): **{rec['stop_loss']:,.2f}**, "
            f"Chốt lời (TP): **{rec['take_profit']:,.2f}** (R:R = **1:{rec['rr_ratio']:.1f}**)."
        )

        return (
            f"- **Xu hướng kỹ thuật:** `{symbol}` {trend_txt}.\n"
            f"- **Động lượng & Dòng tiền:** {rsi_txt}; {macd_txt}. {vol_txt}.\n"
            f"- **Nền tảng cơ bản:** {fa_txt}\n"
            f"- **Hành động gợi ý:** {action_txt}"
        )
