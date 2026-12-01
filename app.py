"""Module 5: Interactive Streamlit Dashboard for Vietnam Stock Advisory & Quant Analysis."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

from config import BACKTEST_PARAMS, VN30_FALLBACK
from src.analyzer import StockAnalyzer
from src.backtester import StrategyBacktester
from src.data_loader import VnStockDataLoader
from src.database import DatabaseManager
from src.recommender import StockRecommender

st.set_page_config(
    page_title="VN Stock Advisory & Quant System",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource
def get_services():
    db = DatabaseManager()
    analyzer = StockAnalyzer()
    recommender = StockRecommender()
    backtester = StrategyBacktester(analyzer=analyzer, recommender=recommender)
    return db, analyzer, recommender, backtester


db, analyzer, recommender, backtester = get_services()


@st.cache_data(ttl=300, show_spinner=False)
def compute_universe_rankings(universe: str) -> tuple[pd.DataFrame, dict]:
    """Compute latest TA/FA scores and signals for selected universe."""
    stocks_df = db.get_stocks(vn30_only=(universe == "VN30"))
    symbols = stocks_df["symbol"].tolist() if not stocks_df.empty else VN30_FALLBACK

    results = []
    for sym in symbols:
        ohlcv = db.get_ohlcv(sym)
        if ohlcv.empty or len(ohlcv) < 30:
            continue
        ta_df = analyzer.compute_technical_indicators(ohlcv)
        fund_df = db.get_fundamentals(sym, limit=8)
        fa_eval = analyzer.evaluate_fundamental(fund_df)
        rec = recommender.evaluate(sym, ta_df, fa_eval)
        if rec:
            rec["pe"] = fa_eval.get("pe")
            rec["roe"] = fa_eval.get("roe")
            results.append(rec)

    vni_df = db.get_ohlcv("VNINDEX")
    vni_info = {"close": None, "change_pct": 0.0, "date": None}
    if not vni_df.empty:
        last_close = float(vni_df["close"].iloc[-1])
        prev_close = float(vni_df["close"].iloc[-2]) if len(vni_df) >= 2 else last_close
        chg_pct = ((last_close - prev_close) / prev_close) * 100.0 if prev_close else 0.0
        vni_info = {
            "close": round(last_close, 2),
            "change_pct": round(chg_pct, 2),
            "date": vni_df["date"].iloc[-1].strftime("%Y-%m-%d"),
        }

    if not results:
        return pd.DataFrame(), vni_info

    df_res = pd.DataFrame(results).sort_values("total_score", ascending=False).reset_index(drop=True)
    return df_res, vni_info


def _signal_color(val: str) -> str:
    colors = {
        "STRONG BUY": "background-color: #064e3b; color: #34d399; font-weight: bold",
        "BUY": "background-color: #14532d; color: #86efac; font-weight: bold",
        "HOLD": "background-color: #78350f; color: #fde68a; font-weight: bold",
        "WARNING": "background-color: #7c2d12; color: #fdba74; font-weight: bold",
        "SELL": "background-color: #7f1d1d; color: #fca5a5; font-weight: bold",
    }
    return colors.get(val, "")


def _plot_deep_dive_chart(symbol: str, ta_df: pd.DataFrame, rec: dict) -> go.Figure:
    fig = make_subplots(
        rows=4,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.03,
        row_heights=[0.50, 0.16, 0.17, 0.17],
        subplot_titles=(
            f"{symbol} — Giá, SMA (20/50/200) & Bollinger Bands",
            "Khối lượng (Volume & MA20)",
            "RSI (14)",
            "MACD (12, 26, 9)",
        ),
    )

    # Row 1: Candlestick + MAs + BB
    fig.add_trace(
        go.Candlestick(
            x=ta_df["date"],
            open=ta_df["open"],
            high=ta_df["high"],
            low=ta_df["low"],
            close=ta_df["close"],
            name="OHLC",
            increasing_line_color="#00C805",
            decreasing_line_color="#FF4B4B",
        ),
        row=1,
        col=1,
    )
    for col_name, color, dash in [
        ("SMA_20", "#FACC15", "solid"),
        ("SMA_50", "#38BDF8", "solid"),
        ("SMA_200", "#C084FC", "dash"),
    ]:
        fig.add_trace(
            go.Scatter(
                x=ta_df["date"],
                y=ta_df[col_name],
                name=col_name,
                line=dict(color=color, width=1.4, dash=dash),
            ),
            row=1,
            col=1,
        )

    fig.add_trace(
        go.Scatter(
            x=ta_df["date"],
            y=ta_df["BB_upper"],
            name="BB Upper",
            line=dict(color="rgba(148,163,184,0.45)", width=1, dash="dot"),
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=ta_df["date"],
            y=ta_df["BB_lower"],
            name="BB Lower",
            line=dict(color="rgba(148,163,184,0.45)", width=1, dash="dot"),
            fill="tonexty",
            fillcolor="rgba(148,163,184,0.08)",
        ),
        row=1,
        col=1,
    )

    if rec and rec.get("signal") in {"STRONG BUY", "BUY"}:
        fig.add_hline(y=rec["stop_loss"], line_dash="dash", line_color="#EF4444", annotation_text="SL", row=1, col=1)
        fig.add_hline(y=rec["take_profit"], line_dash="dash", line_color="#10B981", annotation_text="TP", row=1, col=1)

    # Row 2: Volume
    vol_colors = [
        "#00C805" if c >= o else "#FF4B4B"
        for c, o in zip(ta_df["close"], ta_df["open"])
    ]
    fig.add_trace(
        go.Bar(x=ta_df["date"], y=ta_df["volume"], name="Volume", marker_color=vol_colors, opacity=0.75),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(x=ta_df["date"], y=ta_df["Vol_MA20"], name="Vol MA20", line=dict(color="#F59E0B", width=1.3)),
        row=2,
        col=1,
    )

    # Row 3: RSI
    fig.add_trace(
        go.Scatter(x=ta_df["date"], y=ta_df["RSI_14"], name="RSI(14)", line=dict(color="#38BDF8", width=1.5)),
        row=3,
        col=1,
    )
    fig.add_hline(y=70, line_dash="dot", line_color="#EF4444", row=3, col=1)
    fig.add_hline(y=30, line_dash="dot", line_color="#10B981", row=3, col=1)

    # Row 4: MACD
    hist_colors = ["#10B981" if v >= 0 else "#EF4444" for v in ta_df["MACD_hist"]]
    fig.add_trace(
        go.Bar(x=ta_df["date"], y=ta_df["MACD_hist"], name="Histogram", marker_color=hist_colors, opacity=0.7),
        row=4,
        col=1,
    )
    fig.add_trace(
        go.Scatter(x=ta_df["date"], y=ta_df["MACD"], name="MACD", line=dict(color="#38BDF8", width=1.4)),
        row=4,
        col=1,
    )
    fig.add_trace(
        go.Scatter(x=ta_df["date"], y=ta_df["MACD_signal"], name="Signal", line=dict(color="#F59E0B", width=1.4)),
        row=4,
        col=1,
    )

    fig.update_layout(
        height=820,
        template="plotly_dark",
        xaxis_rangeslider_visible=False,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=60, b=20),
    )
    return fig


# ======================== SIDEBAR ========================
with st.sidebar:
    st.title("📈 VN Quant Advisory")
    st.caption("Hệ thống Phân tích & Gợi ý Đầu tư CKVN")

    universe = st.radio("Phạm vi quét cổ phiếu", ["VN30", "Toàn thị trường"], index=0)
    min_score_filter = st.slider("Điểm tổng hợp tối thiểu", 0, 100, 0, step=5)
    signal_filter = st.multiselect(
        "Lọc theo Tín hiệu",
        ["STRONG BUY", "BUY", "HOLD", "WARNING", "SELL"],
        default=["STRONG BUY", "BUY", "HOLD", "WARNING", "SELL"],
    )

    st.divider()
    st.subheader("🔄 Cập nhật dữ liệu")
    if st.button("Cập nhật dữ liệu mới nhất", use_container_width=True):
        loader = VnStockDataLoader(db=db)
        with st.spinner("Đang đồng bộ danh mục mã..."):
            vn30_syms = loader.sync_stock_list()
        if universe == "VN30":
            target_syms = vn30_syms
        else:
            all_df = db.get_stocks(vn30_only=False)
            target_syms = all_df["symbol"].tolist()[:100]  # Batch cap for interactive UI

        prog = st.progress(0.0, text="Đang tải dữ liệu giá OHLCV...")
        loader.update_daily_prices(
            target_syms,
            progress_callback=lambda i, n, s: prog.progress(i / n, text=f"OHLCV: {s} ({i}/{n})"),
        )
        prog.progress(0.0, text="Đang cập nhật BCTC...")
        loader.update_fundamentals(
            target_syms,
            progress_callback=lambda i, n, s: prog.progress(i / n, text=f"BCTC: {s} ({i}/{n})"),
        )
        prog.empty()
        compute_universe_rankings.clear()
        st.success("Đã cập nhật dữ liệu thành công!")
        st.rerun()


# ======================== MAIN TABS ========================
rankings_df, vni_info = compute_universe_rankings(universe)

tab1, tab2, tab3 = st.tabs(
    [
        "🏆 Market Overview & Top Picks",
        "🔍 Deep-Dive Stock Analysis",
        "🧪 Backtest Results",
    ]
)

# ---------------- TAB 1: MARKET OVERVIEW ----------------
with tab1:
    st.header("Tổng quan Thị trường & Xếp hạng Cổ phiếu")

    if rankings_df.empty:
        st.info(
            "Chưa có dữ liệu trong Database. Hãy bấm nút **'Cập nhật dữ liệu mới nhất'** ở thanh bên trái "
            "hoặc chạy GitHub Actions workflow `Daily Market Data Update` để nạp dữ liệu lần đầu."
        )
    else:
        c1, c2, c3, c4 = st.columns(4)
        vni_val = f"{vni_info['close']:,.2f}" if vni_info["close"] else "N/A"
        vni_delta = f"{vni_info['change_pct']:+.2f}%" if vni_info["close"] else None
        c1.metric("VN-Index", vni_val, vni_delta)
        c2.metric("Tổng mã đã phân tích", len(rankings_df))
        buy_cnt = int(rankings_df["signal"].isin(["STRONG BUY", "BUY"]).sum())
        c3.metric("Tín hiệu MUA / MUA MẠNH", buy_cnt)
        warn_cnt = int(rankings_df["signal"].isin(["SELL", "WARNING"]).sum())
        c4.metric("Cảnh báo / BÁN", warn_cnt)

        filtered = rankings_df[
            (rankings_df["total_score"] >= min_score_filter)
            & (rankings_df["signal"].isin(signal_filter))
        ].copy()

        display_cols = [
            "symbol",
            "date",
            "close",
            "fundamental_score",
            "technical_score",
            "total_score",
            "signal",
            "entry_low",
            "entry_high",
            "stop_loss",
            "take_profit",
            "rr_ratio",
            "pe",
            "roe",
        ]
        show_df = filtered[[c for c in display_cols if c in filtered.columns]].rename(
            columns={
                "symbol": "Mã CK",
                "date": "Ngày",
                "close": "Giá đóng cửa",
                "fundamental_score": "Điểm CB (/40)",
                "technical_score": "Điểm KT (/60)",
                "total_score": "Tổng điểm (/100)",
                "signal": "Tín hiệu",
                "entry_low": "Mua từ",
                "entry_high": "Mua đến",
                "stop_loss": "Cắt lỗ (SL)",
                "take_profit": "Chốt lời (TP)",
                "rr_ratio": "R:R",
                "pe": "P/E",
                "roe": "ROE (%)",
            }
        )

        styled = show_df.style.map(_signal_color, subset=["Tín hiệu"]).format(
            precision=2, na_rep="-"
        )
        st.dataframe(styled, use_container_width=True, height=520)

# ---------------- TAB 2: DEEP-DIVE ----------------
with tab2:
    st.header("Phân tích Chuyên sâu Cổ phiếu")

    available_syms = (
        rankings_df["symbol"].tolist() if not rankings_df.empty else VN30_FALLBACK
    )
    col_sym, col_tf = st.columns([2, 1])
    with col_sym:
        selected_sym = st.selectbox(
            "Chọn hoặc nhập mã cổ phiếu",
            options=available_syms,
            index=available_syms.index("FPT") if "FPT" in available_syms else 0,
        )
    with col_tf:
        tf_map = {"3 Tháng": 90, "6 Tháng": 180, "1 Năm": 365, "2 Năm": 730}
        tf_label = st.selectbox("Khung thời gian hiển thị", list(tf_map.keys()), index=2)

    raw_ohlcv = db.get_ohlcv(selected_sym)
    if raw_ohlcv.empty:
        st.warning(f"Chưa có dữ liệu giá cho mã **{selected_sym}**.")
    else:
        ta_full = analyzer.compute_technical_indicators(raw_ohlcv)
        fund_df = db.get_fundamentals(selected_sym, limit=8)
        fa_eval = analyzer.evaluate_fundamental(fund_df)
        rec = recommender.evaluate(selected_sym, ta_full, fa_eval)

        cutoff = ta_full["date"].max() - pd.Timedelta(days=tf_map[tf_label])
        ta_plot = ta_full[ta_full["date"] >= cutoff].copy()

        # Summary Metrics
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Giá hiện tại", f"{rec['close']:,.2f}")
        m2.metric("Tổng điểm", f"{rec['total_score']}/100")
        m3.metric("Tín hiệu", rec["signal"])
        m4.metric("Cắt lỗ (SL)", f"{rec['stop_loss']:,.2f}")
        m5.metric("Chốt lời (TP)", f"{rec['take_profit']:,.2f}", f"R:R 1:{rec['rr_ratio']:.1f}")

        st.plotly_chart(_plot_deep_dive_chart(selected_sym, ta_plot, rec), use_container_width=True)

        col_left, col_right = st.columns([1.1, 1])
        with col_left:
            st.subheader("📝 Nhận định Chi tiết (AI / Rule-based)")
            st.markdown(recommender.generate_narrative(selected_sym, ta_full, fa_eval, rec))
        with col_right:
            st.subheader("📊 Chỉ số Tài chính 4 Quý gần nhất")
            if fund_df.empty:
                st.info("Chưa có dữ liệu BCTC cho mã này.")
            else:
                f_show = fund_df.head(4)[
                    ["year", "quarter", "pe", "pb", "roe", "roa", "eps", "rev_growth_yoy", "profit_growth_yoy"]
                ].rename(
                    columns={
                        "year": "Năm",
                        "quarter": "Quý",
                        "pe": "P/E",
                        "pb": "P/B",
                        "roe": "ROE (%)",
                        "roa": "ROA (%)",
                        "eps": "EPS",
                        "rev_growth_yoy": "TT DT YoY (%)",
                        "profit_growth_yoy": "TT LNST YoY (%)",
                    }
                )
                st.dataframe(f_show.style.format(precision=2, na_rep="-"), use_container_width=True)

# ---------------- TAB 3: BACKTEST ----------------
with tab3:
    st.header("Kiểm thử Chiến lược (Backtest 1 Năm vs VN-Index)")

    bt_col1, bt_col2, bt_col3 = st.columns([2, 1.5, 1])
    with bt_col1:
        bt_sym = st.selectbox(
            "Chọn mã cổ phiếu kiểm thử",
            options=available_syms,
            index=available_syms.index("FPT") if "FPT" in available_syms else 0,
            key="bt_symbol",
        )
    with bt_col2:
        init_cap = st.number_input(
            "Vốn ban đầu (VND)",
            min_value=10_000_000,
            max_value=10_000_000_000,
            value=int(BACKTEST_PARAMS["initial_capital"]),
            step=10_000_000,
        )
    with bt_col3:
        st.write("")
        st.write("")
        run_bt = st.button("▶ Chạy Backtest", type="primary", use_container_width=True)

    bt_ohlcv = db.get_ohlcv(bt_sym)
    vni_ohlcv = db.get_ohlcv("VNINDEX")

    if bt_ohlcv.empty or len(bt_ohlcv) < 60:
        st.warning(f"Chưa đủ dữ liệu lịch sử (cần >= 60 phiên) để backtest mã **{bt_sym}**.")
    elif run_bt or "last_bt_result" not in st.session_state or st.session_state.get("last_bt_sym") != bt_sym:
        bt_fund = db.get_fundamentals(bt_sym, limit=8)
        bt_fa = analyzer.evaluate_fundamental(bt_fund)
        res = backtester.run_single(
            symbol=bt_sym,
            ohlcv_df=bt_ohlcv,
            vnindex_df=vni_ohlcv,
            fa_eval=bt_fa,
            initial_capital=float(init_cap),
        )
        st.session_state["last_bt_result"] = res
        st.session_state["last_bt_sym"] = bt_sym

    if "last_bt_result" in st.session_state and st.session_state.get("last_bt_sym") == bt_sym:
        res = st.session_state["last_bt_result"]
        metrics = res["metrics"]
        eq_df = res["equity_curve"]
        trades_df = res["trades_history"]

        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Tổng lợi nhuận Chiến lược", f"{metrics['total_return_pct']:+.2f}%", f"Alpha: {metrics['alpha_pct']:+.2f}%")
        k2.metric("VN-Index cùng kỳ", f"{metrics['benchmark_return_pct']:+.2f}%")
        k3.metric("Win Rate", f"{metrics['win_rate_pct']:.1f}%", f"{metrics['num_trades']} lệnh")
        k4.metric("Max Drawdown", f"{metrics['max_drawdown_pct']:.2f}%")
        k5.metric("Sharpe / Profit Factor", f"{metrics['sharpe_ratio']:.2f} / {metrics['profit_factor']:.2f}")

        if not eq_df.empty:
            fig_eq = make_subplots(
                rows=2,
                cols=1,
                shared_xaxes=True,
                vertical_spacing=0.06,
                row_heights=[0.7, 0.3],
                subplot_titles=("Đường cong vốn (Equity Curve)", "Mức sụt giảm từ đỉnh (Drawdown %)"),
            )
            fig_eq.add_trace(
                go.Scatter(
                    x=eq_df["date"],
                    y=eq_df["strategy_equity"],
                    name=f"Chiến lược ({bt_sym})",
                    line=dict(color="#00C805", width=2.2),
                ),
                row=1,
                col=1,
            )
            fig_eq.add_trace(
                go.Scatter(
                    x=eq_df["date"],
                    y=eq_df["benchmark_equity"],
                    name="VN-Index (Buy & Hold)",
                    line=dict(color="#94A3B8", width=1.8, dash="dash"),
                ),
                row=1,
                col=1,
            )
            fig_eq.add_trace(
                go.Scatter(
                    x=eq_df["date"],
                    y=eq_df["drawdown_pct"],
                    name="Drawdown (%)",
                    fill="tozeroy",
                    line=dict(color="#EF4444", width=1.2),
                    fillcolor="rgba(239,68,68,0.25)",
                ),
                row=2,
                col=1,
            )
            fig_eq.update_layout(height=580, template="plotly_dark", margin=dict(l=20, r=20, t=50, b=20))
            st.plotly_chart(fig_eq, use_container_width=True)

        st.subheader("📋 Lịch sử Giao dịch Mô phỏng (T+2.5, Phí mua 0.15%, Phí+Thuế bán 0.25%)")
        if trades_df.empty:
            st.info("Không có lệnh nào được kích hoạt trong giai đoạn kiểm thử.")
        else:
            st.dataframe(trades_df, use_container_width=True)
