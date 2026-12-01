"""Database layer supporting Cloud PostgreSQL (Neon/Supabase) and local SQLite fallback."""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

import pandas as pd
from sqlalchemy import (
    Column,
    Float,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine

from config import get_database_url

metadata = MetaData()

stocks_table = Table(
    "stocks",
    metadata,
    Column("symbol", String(20), primary_key=True),
    Column("exchange", String(20), nullable=False, default="HOSE"),
    Column("is_vn30", Integer, nullable=False, default=0),
    Column("company_name", String(255), nullable=True),
    Column("industry", String(255), nullable=True),
    Column("updated_at", String(32), nullable=False),
)

daily_prices_table = Table(
    "daily_prices",
    metadata,
    Column("symbol", String(20), primary_key=True),
    Column("date", String(10), primary_key=True),  # YYYY-MM-DD
    Column("open", Float, nullable=False),
    Column("high", Float, nullable=False),
    Column("low", Float, nullable=False),
    Column("close", Float, nullable=False),
    Column("volume", Float, nullable=False),
    Index("idx_daily_prices_date", "date"),
)

fundamentals_table = Table(
    "fundamentals",
    metadata,
    Column("symbol", String(20), primary_key=True),
    Column("year", Integer, primary_key=True),
    Column("quarter", Integer, primary_key=True),
    Column("pe", Float, nullable=True),
    Column("pb", Float, nullable=True),
    Column("roe", Float, nullable=True),
    Column("roa", Float, nullable=True),
    Column("eps", Float, nullable=True),
    Column("revenue", Float, nullable=True),
    Column("net_profit", Float, nullable=True),
    Column("rev_growth_yoy", Float, nullable=True),
    Column("profit_growth_yoy", Float, nullable=True),
    Column("updated_at", String(32), nullable=False),
)

recommendations_cache_table = Table(
    "recommendations_cache",
    metadata,
    Column("symbol", String(20), primary_key=True),
    Column("date", String(10), primary_key=True),
    Column("fundamental_score", Float, nullable=False),
    Column("technical_score", Float, nullable=False),
    Column("total_score", Float, nullable=False),
    Column("signal", String(20), nullable=False),
    Column("entry_low", Float, nullable=True),
    Column("entry_high", Float, nullable=True),
    Column("stop_loss", Float, nullable=True),
    Column("take_profit", Float, nullable=True),
    Column("rr_ratio", Float, nullable=True),
)


class DatabaseManager:
    """Unified SQLAlchemy database manager for PostgreSQL and SQLite."""

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or get_database_url()
        self.is_sqlite = self.database_url.startswith("sqlite")
        connect_args = {"check_same_thread": False} if self.is_sqlite else {}
        self.engine: Engine = create_engine(
            self.database_url,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
        self._init_schema()

    def _init_schema(self) -> None:
        metadata.create_all(self.engine)
        if self.is_sqlite:
            with self.engine.begin() as conn:
                conn.execute(text("PRAGMA journal_mode=WAL;"))

    def _upsert_rows(
        self,
        table: Table,
        rows: list[dict],
        conflict_cols: list[str],
        chunk_size: int = 500,
    ) -> int:
        if not rows:
            return 0

        insert_fn = sqlite_insert if self.is_sqlite else pg_insert
        total = 0
        with self.engine.begin() as conn:
            for i in range(0, len(rows), chunk_size):
                batch = rows[i : i + chunk_size]
                stmt = insert_fn(table).values(batch)
                update_cols = {
                    col.name: getattr(stmt.excluded, col.name)
                    for col in table.columns
                    if col.name not in conflict_cols
                }
                stmt = stmt.on_conflict_do_update(
                    index_elements=conflict_cols,
                    set_=update_cols,
                )
                conn.execute(stmt)
                total += len(batch)
        return total

    def upsert_stocks(self, rows: list[dict]) -> int:
        now = datetime.utcnow().isoformat()
        for r in rows:
            r.setdefault("updated_at", now)
        return self._upsert_rows(stocks_table, rows, ["symbol"])

    def upsert_daily_prices(self, df: pd.DataFrame) -> int:
        if df.empty:
            return 0
        records = df[["symbol", "date", "open", "high", "low", "close", "volume"]].to_dict(
            orient="records"
        )
        return self._upsert_rows(daily_prices_table, records, ["symbol", "date"])

    def upsert_fundamentals(self, rows: list[dict]) -> int:
        now = datetime.utcnow().isoformat()
        for r in rows:
            r.setdefault("updated_at", now)
        return self._upsert_rows(
            fundamentals_table, rows, ["symbol", "year", "quarter"]
        )

    def upsert_recommendations(self, rows: list[dict]) -> int:
        return self._upsert_rows(
            recommendations_cache_table, rows, ["symbol", "date"]
        )

    def get_latest_price_date(self, symbol: str) -> str | None:
        stmt = select(func.max(daily_prices_table.c.date)).where(
            daily_prices_table.c.symbol == symbol
        )
        with self.engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def get_fundamental_last_updated(self, symbol: str) -> str | None:
        stmt = select(func.max(fundamentals_table.c.updated_at)).where(
            fundamentals_table.c.symbol == symbol
        )
        with self.engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def get_stocks(self, vn30_only: bool = False) -> pd.DataFrame:
        stmt = select(stocks_table).where(stocks_table.c.exchange != "INDEX")
        if vn30_only:
            stmt = stmt.where(stocks_table.c.is_vn30 == 1)
        stmt = stmt.order_by(stocks_table.c.symbol)
        with self.engine.connect() as conn:
            return pd.read_sql(stmt, conn)

    def get_ohlcv(
        self,
        symbol: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        stmt = select(daily_prices_table).where(daily_prices_table.c.symbol == symbol)
        if start_date:
            stmt = stmt.where(daily_prices_table.c.date >= start_date)
        if end_date:
            stmt = stmt.where(daily_prices_table.c.date <= end_date)
        stmt = stmt.order_by(daily_prices_table.c.date.asc())
        with self.engine.connect() as conn:
            df = pd.read_sql(stmt, conn)
        if not df.empty:
            df["date"] = pd.to_datetime(df["date"])
        return df

    def get_fundamentals(self, symbol: str, limit: int = 8) -> pd.DataFrame:
        stmt = (
            select(fundamentals_table)
            .where(fundamentals_table.c.symbol == symbol)
            .order_by(
                fundamentals_table.c.year.desc(),
                fundamentals_table.c.quarter.desc(),
            )
            .limit(limit)
        )
        with self.engine.connect() as conn:
            return pd.read_sql(stmt, conn)

    def get_latest_recommendations(
        self, symbols: Iterable[str] | None = None
    ) -> pd.DataFrame:
        latest_date_stmt = select(func.max(recommendations_cache_table.c.date))
        with self.engine.connect() as conn:
            latest_date = conn.execute(latest_date_stmt).scalar()
            if not latest_date:
                return pd.DataFrame()
            stmt = select(recommendations_cache_table).where(
                recommendations_cache_table.c.date == latest_date
            )
            if symbols:
                stmt = stmt.where(recommendations_cache_table.c.symbol.in_(list(symbols)))
            stmt = stmt.order_by(recommendations_cache_table.c.total_score.desc())
            return pd.read_sql(stmt, conn)
