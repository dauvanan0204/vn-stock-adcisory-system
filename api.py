"""Optional FastAPI Backend exposing scoring, analysis & backtesting endpoints."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query

from config import VN30_FALLBACK
from src.analyzer import StockAnalyzer
from src.backtester import StrategyBacktester
from src.database import DatabaseManager
from src.recommender import StockRecommender

app = FastAPI(
    title="Vietnam Stock Advisory & Quant API",
    version="1.0.0",
)

db = DatabaseManager()
analyzer = StockAnalyzer()
recommender = StockRecommender()
backtester = StrategyBacktester(analyzer=analyzer, recommender=recommender)


@app.get("/health")
def health_check() -> dict:
    return {"status": "ok"}


@app.get("/api/v1/top-picks")
def get_top_picks(
    universe: str = Query("vn30", pattern="^(vn30|all)$"),
    min_score: float = Query(0.0, ge=0.0, le=100.0),
) -> list[dict]:
    stocks_df = db.get_stocks(vn30_only=(universe == "vn30"))
    symbols = stocks_df["symbol"].tolist() if not stocks_df.empty else VN30_FALLBACK

    picks = []
    for sym in symbols:
        ohlcv = db.get_ohlcv(sym)
        if ohlcv.empty or len(ohlcv) < 30:
            continue
        ta_df = analyzer.compute_technical_indicators(ohlcv)
        fa_eval = analyzer.evaluate_fundamental(db.get_fundamentals(sym))
        rec = recommender.evaluate(sym, ta_df, fa_eval)
        if rec and rec["total_score"] >= min_score:
            picks.append(rec)

    picks.sort(key=lambda x: x["total_score"], reverse=True)
    return picks


@app.get("/api/v1/stocks/{symbol}")
def get_stock_detail(symbol: str) -> dict:
    sym = symbol.upper().strip()
    ohlcv = db.get_ohlcv(sym)
    if ohlcv.empty:
        raise HTTPException(status_code=404, detail=f"No price data found for {sym}")

    ta_df = analyzer.compute_technical_indicators(ohlcv)
    fa_eval = analyzer.evaluate_fundamental(db.get_fundamentals(sym))
    rec = recommender.evaluate(sym, ta_df, fa_eval)
    narrative = recommender.generate_narrative(sym, ta_df, fa_eval, rec)
    return {
        "recommendation": rec,
        "fundamental": fa_eval,
        "narrative": narrative,
    }


@app.post("/api/v1/backtest/{symbol}")
def run_backtest(symbol: str, initial_capital: float = 100_000_000.0) -> dict:
    sym = symbol.upper().strip()
    ohlcv = db.get_ohlcv(sym)
    if ohlcv.empty or len(ohlcv) < 60:
        raise HTTPException(status_code=404, detail=f"Insufficient data to backtest {sym}")

    vni_df = db.get_ohlcv("VNINDEX")
    fa_eval = analyzer.evaluate_fundamental(db.get_fundamentals(sym))
    res = backtester.run_single(sym, ohlcv, vnindex_df=vni_df, fa_eval=fa_eval, initial_capital=initial_capital)
    return {
        "metrics": res["metrics"],
        "trades": res["trades_history"].to_dict(orient="records"),
    }
