"""Module 1: Vietnam stock data ingestion via vnstock3 with caching, incremental update & retry."""

from __future__ import annotations

import argparse
import logging
import time
from datetime import date, datetime, timedelta
from typing import Callable

import pandas as pd
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from config import (
    API_SLEEP_SECONDS,
    DEFAULT_LOOKBACK_DAYS,
    DEFAULT_SOURCES,
    FUNDAMENTAL_REFRESH_DAYS,
    VN30_FALLBACK,
)
from src.database import DatabaseManager

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


def _flatten_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Flatten MultiIndex columns returned by some vnstock3 financial endpoints."""
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = [
            "_".join(str(part).strip() for part in col if str(part).strip() and str(part) != "nan")
            for col in df.columns
        ]
    return df


def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    """Find first matching column name (case-insensitive substring match)."""
    lower_map = {str(c).lower(): c for c in df.columns}
    for cand in candidates:
        cand_l = cand.lower()
        if cand_l in lower_map:
            return lower_map[cand_l]
    for cand in candidates:
        cand_l = cand.lower()
        for col_l, orig in lower_map.items():
            if cand_l in col_l:
                return orig
    return None


def _safe_float(val: object) -> float | None:
    try:
        if val is None or pd.isna(val):
            return None
        return float(val)
    except (TypeError, ValueError):
        return None


class VnStockDataLoader:
    """Fetches OHLCV, stock listings, and fundamental data from vnstock3 into DatabaseManager."""

    def __init__(
        self,
        db: DatabaseManager | None = None,
        sources: tuple[str, ...] = DEFAULT_SOURCES,
        sleep_seconds: float = API_SLEEP_SECONDS,
    ) -> None:
        self.db = db or DatabaseManager()
        self.sources = sources
        self.sleep_seconds = sleep_seconds

    @staticmethod
    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def _call_with_retry(fn: Callable[[], pd.DataFrame]) -> pd.DataFrame:
        return fn()

    def _fetch_with_source_fallback(
        self, fn_factory: Callable[[str], pd.DataFrame]
    ) -> pd.DataFrame:
        last_err: Exception | None = None
        for source in self.sources:
            try:
                df = self._call_with_retry(lambda s=source: fn_factory(s))
                if df is not None and not df.empty:
                    return df
            except Exception as exc:
                last_err = exc
                logger.warning("Source %s failed: %s", source, exc)
        if last_err:
            logger.debug("All sources failed: %s", last_err)
        return pd.DataFrame()

    def sync_stock_list(self) -> list[str]:
        """Sync VN30 and all market symbols (HOSE, HNX, UPCOM) + VNINDEX."""
        vn30_set: set[str] = set(VN30_FALLBACK)
        rows: list[dict] = []

        try:
            from vnstock import Listing

            listing = Listing()
            vn30_df = self._call_with_retry(lambda: listing.symbols_by_group("VN30"))
            if vn30_df is not None and not vn30_df.empty:
                sym_col = _find_col(vn30_df, ["symbol", "ticker"]) or vn30_df.columns[0]
                vn30_set = set(vn30_df[sym_col].astype(str).str.strip().tolist())
        except Exception as exc:
            logger.warning("Could not fetch VN30 group, using fallback list: %s", exc)

        try:
            from vnstock import Listing

            listing = Listing()
            all_df = self._call_with_retry(lambda: listing.symbols_by_exchange())
            if all_df is not None and not all_df.empty:
                sym_col = _find_col(all_df, ["symbol", "ticker"])
                exch_col = _find_col(all_df, ["exchange", "comgroupcode"])
                name_col = _find_col(all_df, ["organ_name", "company_name", "organ_short_name"])
                ind_col = _find_col(all_df, ["icb_name", "industry"])
                if sym_col:
                    for _, row in all_df.iterrows():
                        sym = str(row[sym_col]).strip()
                        exch = str(row[exch_col]).strip().upper() if exch_col else "HOSE"
                        if exch not in {"HOSE", "HSX", "HNX", "UPCOM"}:
                            continue
                        if exch == "HSX":
                            exch = "HOSE"
                        rows.append(
                            {
                                "symbol": sym,
                                "exchange": exch,
                                "is_vn30": 1 if sym in vn30_set else 0,
                                "company_name": str(row[name_col]) if name_col and pd.notna(row[name_col]) else None,
                                "industry": str(row[ind_col]) if ind_col and pd.notna(row[ind_col]) else None,
                            }
                        )
        except Exception as exc:
            logger.warning("Could not fetch full exchange listing: %s", exc)

        if not rows:
            rows = [
                {
                    "symbol": sym,
                    "exchange": "HOSE",
                    "is_vn30": 1,
                    "company_name": sym,
                    "industry": None,
                }
                for sym in sorted(vn30_set)
            ]

        rows.append(
            {
                "symbol": "VNINDEX",
                "exchange": "INDEX",
                "is_vn30": 0,
                "company_name": "VN-Index Benchmark",
                "industry": "INDEX",
            }
        )
        self.db.upsert_stocks(rows)
        logger.info("Synced %d stock records (VN30=%d).", len(rows), len(vn30_set))
        return sorted(vn30_set)

    @staticmethod
    def _fetch_ohlcv_http_fallback(symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
        """Fallback OHLCV fetcher using VNDirect dchart API (and Entrade backup)."""
        import httpx

        start_ts = int(datetime.strptime(start_date, "%Y-%m-%d").timestamp())
        end_ts = int((datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)).timestamp())

        entrade_path = "index" if symbol.upper() in {"VNINDEX", "HNX", "UPCOM", "VN30"} else "stock"
        endpoints = [
            (
                "https://dchart-api.vndirect.com.vn/dchart/history",
                {"resolution": "D", "symbol": symbol, "from": start_ts, "to": end_ts},
                {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Referer": "https://dchart.vndirect.com.vn/",
                    "Accept": "*/*",
                },
            ),
            (
                f"https://services.entrade.com.vn/chart-api/v2/ohlcs/{entrade_path}",
                {"from": start_ts, "to": end_ts, "symbol": symbol, "resolution": "1D"},
                {"User-Agent": "Mozilla/5.0", "Accept": "*/*"},
            ),
        ]

        for url, params, headers in endpoints:
            try:
                resp = httpx.get(url, params=params, headers=headers, timeout=15.0)
                resp.raise_for_status()
                payload = resp.json()
                if payload and payload.get("t") and payload.get("c"):
                    return pd.DataFrame(
                        {
                            "time": pd.to_datetime(payload["t"], unit="s"),
                            "open": payload["o"],
                            "high": payload["h"],
                            "low": payload["l"],
                            "close": payload["c"],
                            "volume": payload["v"],
                        }
                    )
            except Exception as exc:
                logger.warning("HTTP OHLCV endpoint %s failed for %s: %s", url, symbol, exc)

        # Final global fallback: Yahoo Finance (works reliably from US/Cloud IPs)
        try:
            yahoo_sym = "^VNINDEX.VN" if symbol.upper() == "VNINDEX" else f"{symbol.upper()}.VN"
            y_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yahoo_sym}"
            resp = httpx.get(
                y_url,
                params={"period1": start_ts, "period2": end_ts, "interval": "1d"},
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=15.0,
            )
            resp.raise_for_status()
            res = (resp.json().get("chart", {}).get("result") or [None])[0]
            if res and res.get("timestamp"):
                quote = res["indicators"]["quote"][0]
                return pd.DataFrame(
                    {
                        "time": pd.to_datetime(res["timestamp"], unit="s"),
                        "open": quote["open"],
                        "high": quote["high"],
                        "low": quote["low"],
                        "close": quote["close"],
                        "volume": quote["volume"],
                    }
                )
        except Exception as exc:
            logger.warning("Yahoo Finance OHLCV fallback failed for %s: %s", symbol, exc)

        logger.warning("All HTTP OHLCV fallbacks failed for %s.", symbol)
        return pd.DataFrame()

    def fetch_ohlcv(self, symbol: str, start_date: str, end_date: str) -> pd.DataFrame:
        """Fetch OHLCV from vnstock with source fallback, HTTP fallback, and schema normalization."""
        raw = pd.DataFrame()
        try:
            from vnstock import Vnstock

            def _fetch(source: str) -> pd.DataFrame:
                stock = Vnstock().stock(symbol=symbol, source=source)
                return stock.quote.history(start=start_date, end=end_date, interval="1D")

            raw = self._fetch_with_source_fallback(_fetch)
        except Exception as exc:
            logger.warning("vnstock OHLCV unavailable for %s (%s), trying HTTP fallback.", symbol, exc)

        if raw.empty:
            raw = self._fetch_ohlcv_http_fallback(symbol, start_date, end_date)
        if raw.empty:
            return raw

        date_col = _find_col(raw, ["time", "date", "tradingdate"])
        open_col = _find_col(raw, ["open"])
        high_col = _find_col(raw, ["high"])
        low_col = _find_col(raw, ["low"])
        close_col = _find_col(raw, ["close"])
        vol_col = _find_col(raw, ["volume", "vol"])

        if not all([date_col, open_col, high_col, low_col, close_col, vol_col]):
            return pd.DataFrame()

        df = pd.DataFrame(
            {
                "symbol": symbol,
                "date": pd.to_datetime(raw[date_col]).dt.strftime("%Y-%m-%d"),
                "open": pd.to_numeric(raw[open_col], errors="coerce"),
                "high": pd.to_numeric(raw[high_col], errors="coerce"),
                "low": pd.to_numeric(raw[low_col], errors="coerce"),
                "close": pd.to_numeric(raw[close_col], errors="coerce"),
                "volume": pd.to_numeric(raw[vol_col], errors="coerce").fillna(0.0),
            }
        )
        df = df.dropna(subset=["date", "open", "high", "low", "close"])
        df = df[df["close"] > 0].drop_duplicates(subset=["symbol", "date"], keep="last")
        return df

    def update_daily_prices(
        self,
        symbols: list[str],
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        progress_callback: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, int]:
        """Incrementally update OHLCV prices for a list of symbols."""
        today = date.today()
        end_str = today.strftime("%Y-%m-%d")
        default_start = (today - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
        stats: dict[str, int] = {}

        targets = list(dict.fromkeys([*symbols, "VNINDEX"]))
        total = len(targets)

        for idx, symbol in enumerate(targets, start=1):
            if progress_callback:
                progress_callback(idx, total, symbol)

            latest = self.db.get_latest_price_date(symbol)
            if latest:
                next_dt = datetime.strptime(latest, "%Y-%m-%d").date() + timedelta(days=1)
                if next_dt > today:
                    stats[symbol] = 0
                    continue
                start_str = next_dt.strftime("%Y-%m-%d")
            else:
                start_str = default_start

            try:
                df = self.fetch_ohlcv(symbol, start_str, end_str)
                inserted = self.db.upsert_daily_prices(df) if not df.empty else 0
                stats[symbol] = inserted
            except Exception as exc:
                logger.error("Failed updating prices for %s: %s", symbol, exc)
                stats[symbol] = 0

            time.sleep(self.sleep_seconds)

        return stats

    def _should_refresh_fundamentals(self, symbol: str, force: bool) -> bool:
        if force:
            return True
        last_updated = self.db.get_fundamental_last_updated(symbol)
        if not last_updated:
            return True
        try:
            last_dt = datetime.fromisoformat(last_updated)
            return (datetime.utcnow() - last_dt).days >= FUNDAMENTAL_REFRESH_DAYS
        except ValueError:
            return True

    @staticmethod
    def _fetch_fundamentals_http_fallback(symbol: str) -> list[dict]:
        """Fallback fundamental fetcher using Simplize public summary API."""
        import httpx

        try:
            url = f"https://api.simplize.vn/api/company/summary/{symbol}"
            resp = httpx.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15.0)
            resp.raise_for_status()
            payload = resp.json()
            d = payload.get("data") or {}
            if not d:
                return []

            today = date.today()
            quarter = (today.month - 1) // 3 + 1
            return [
                {
                    "symbol": symbol,
                    "year": today.year,
                    "quarter": quarter,
                    "pe": _safe_float(d.get("peRatio")),
                    "pb": _safe_float(d.get("pbRatio")),
                    "roe": _safe_float(d.get("roe")),
                    "roa": _safe_float(d.get("roa")),
                    "eps": _safe_float(d.get("epsRatio")),
                    "revenue": None,
                    "net_profit": None,
                    "rev_growth_yoy": _safe_float(d.get("revenueLtmGrowth")),
                    "profit_growth_yoy": _safe_float(d.get("netIncomeLtmGrowth")),
                }
            ]
        except Exception as exc:
            logger.warning("HTTP fundamentals fallback failed for %s: %s", symbol, exc)
            return []

    def fetch_fundamentals(self, symbol: str) -> list[dict]:
        """Fetch last 8 quarters of ratios & income statement and compute YoY growth."""
        ratio_df = pd.DataFrame()
        income_df = pd.DataFrame()
        try:
            from vnstock import Vnstock

            def _fetch_ratio(source: str) -> pd.DataFrame:
                stock = Vnstock().stock(symbol=symbol, source=source)
                return stock.finance.ratio(period="quarter", lang="en")

            def _fetch_income(source: str) -> pd.DataFrame:
                stock = Vnstock().stock(symbol=symbol, source=source)
                return stock.finance.income_statement(period="quarter", lang="en")

            ratio_df = _flatten_columns(self._fetch_with_source_fallback(_fetch_ratio))
            income_df = _flatten_columns(self._fetch_with_source_fallback(_fetch_income))
        except Exception as exc:
            logger.warning("vnstock unavailable for fundamentals (%s): %s", symbol, exc)

        if ratio_df.empty and income_df.empty:
            return self._fetch_fundamentals_http_fallback(symbol)

        merged_records: dict[tuple[int, int], dict] = {}

        def _extract_yq(df: pd.DataFrame) -> tuple[str | None, str | None]:
            return (
                _find_col(df, ["yearreport", "year", "năm"]),
                _find_col(df, ["lengthreport", "quarter", "quý"]),
            )

        if not ratio_df.empty:
            y_col, q_col = _extract_yq(ratio_df)
            pe_col = _find_col(ratio_df, ["p/e", "pe"])
            pb_col = _find_col(ratio_df, ["p/b", "pb"])
            roe_col = _find_col(ratio_df, ["roe"])
            roa_col = _find_col(ratio_df, ["roa"])
            eps_col = _find_col(ratio_df, ["eps"])

            if y_col and q_col:
                for _, row in ratio_df.iterrows():
                    y, q = _safe_float(row[y_col]), _safe_float(row[q_col])
                    if not y or not q or int(q) not in (1, 2, 3, 4):
                        continue
                    key = (int(y), int(q))
                    roe_val = _safe_float(row[roe_col]) if roe_col else None
                    roa_val = _safe_float(row[roa_col]) if roa_col else None
                    # Normalize decimal ratios (e.g., 0.22 -> 22.0%)
                    if roe_val is not None and -1.0 <= roe_val <= 1.0:
                        roe_val *= 100.0
                    if roa_val is not None and -1.0 <= roa_val <= 1.0:
                        roa_val *= 100.0
                    merged_records[key] = {
                        "symbol": symbol,
                        "year": key[0],
                        "quarter": key[1],
                        "pe": _safe_float(row[pe_col]) if pe_col else None,
                        "pb": _safe_float(row[pb_col]) if pb_col else None,
                        "roe": roe_val,
                        "roa": roa_val,
                        "eps": _safe_float(row[eps_col]) if eps_col else None,
                        "revenue": None,
                        "net_profit": None,
                        "rev_growth_yoy": None,
                        "profit_growth_yoy": None,
                    }

        if not income_df.empty:
            y_col, q_col = _extract_yq(income_df)
            rev_col = _find_col(income_df, ["revenue", "net sales", "doanh thu thuần", "total operating income"])
            prof_col = _find_col(income_df, ["post tax profit", "net profit", "attribute to parent", "lợi nhuận sau thuế"])
            if y_col and q_col:
                for _, row in income_df.iterrows():
                    y, q = _safe_float(row[y_col]), _safe_float(row[q_col])
                    if not y or not q or int(q) not in (1, 2, 3, 4):
                        continue
                    key = (int(y), int(q))
                    rec = merged_records.setdefault(
                        key,
                        {
                            "symbol": symbol,
                            "year": key[0],
                            "quarter": key[1],
                            "pe": None,
                            "pb": None,
                            "roe": None,
                            "roa": None,
                            "eps": None,
                            "revenue": None,
                            "net_profit": None,
                            "rev_growth_yoy": None,
                            "profit_growth_yoy": None,
                        },
                    )
                    rec["revenue"] = _safe_float(row[rev_col]) if rev_col else rec["revenue"]
                    rec["net_profit"] = _safe_float(row[prof_col]) if prof_col else rec["net_profit"]

        # Compute YoY growth against (year - 1, quarter)
        for (y, q), rec in merged_records.items():
            prev = merged_records.get((y - 1, q))
            if prev:
                if rec["revenue"] is not None and prev["revenue"] and prev["revenue"] != 0:
                    rec["rev_growth_yoy"] = ((rec["revenue"] - prev["revenue"]) / abs(prev["revenue"])) * 100.0
                if rec["net_profit"] is not None and prev["net_profit"] and prev["net_profit"] != 0:
                    rec["profit_growth_yoy"] = (
                        (rec["net_profit"] - prev["net_profit"]) / abs(prev["net_profit"])
                    ) * 100.0

        sorted_keys = sorted(merged_records.keys(), reverse=True)[:8]
        return [merged_records[k] for k in sorted_keys]

    def update_fundamentals(
        self,
        symbols: list[str],
        force: bool = False,
        progress_callback: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, int]:
        stats: dict[str, int] = {}
        clean_symbols = [s for s in symbols if s != "VNINDEX"]
        total = len(clean_symbols)

        for idx, symbol in enumerate(clean_symbols, start=1):
            if progress_callback:
                progress_callback(idx, total, symbol)
            if not self._should_refresh_fundamentals(symbol, force=force):
                stats[symbol] = 0
                continue
            try:
                rows = self.fetch_fundamentals(symbol)
                stats[symbol] = self.db.upsert_fundamentals(rows) if rows else 0
            except Exception as exc:
                logger.error("Failed updating fundamentals for %s: %s", symbol, exc)
                stats[symbol] = 0
            time.sleep(self.sleep_seconds)

        return stats

    def run_pipeline(
        self,
        universe: str = "vn30",
        lookback_days: int = DEFAULT_LOOKBACK_DAYS,
        force_fundamentals: bool = False,
    ) -> None:
        """Full ingestion pipeline entrypoint for CLI / GitHub Actions."""
        vn30_list = self.sync_stock_list()
        if universe.lower() == "all":
            stocks_df = self.db.get_stocks(vn30_only=False)
            symbols = stocks_df["symbol"].tolist() if not stocks_df.empty else vn30_list
        else:
            symbols = vn30_list

        logger.info("Updating daily prices for %d symbols...", len(symbols))
        price_stats = self.update_daily_prices(symbols, lookback_days=lookback_days)
        logger.info("Price rows upserted: %d", sum(price_stats.values()))

        logger.info("Updating fundamentals for %d symbols...", len(symbols))
        fund_stats = self.update_fundamentals(symbols, force=force_fundamentals)
        logger.info("Fundamental rows upserted: %d", sum(fund_stats.values()))


def main() -> None:
    parser = argparse.ArgumentParser(description="Vietnam Stock Data Loader")
    parser.add_argument("--universe", choices=["vn30", "all"], default="vn30")
    parser.add_argument("--days", type=int, default=DEFAULT_LOOKBACK_DAYS)
    parser.add_argument("--force-fundamentals", action="store_true")
    args = parser.parse_args()

    loader = VnStockDataLoader()
    loader.run_pipeline(
        universe=args.universe,
        lookback_days=args.days,
        force_fundamentals=args.force_fundamentals,
    )


if __name__ == "__main__":
    main()

