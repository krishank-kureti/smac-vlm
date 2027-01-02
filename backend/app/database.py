from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


# Idempotent SQLite column additions for seamless upgrades of existing smac.db files
_SCHEMA_MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("scans", "raw_bottle_count", "INTEGER NOT NULL DEFAULT 0"),
    ("scans", "enrichment_status", "VARCHAR(24) NOT NULL DEFAULT 'none'"),
    ("scans", "enriched_count", "INTEGER NOT NULL DEFAULT 0"),
    ("scans", "provider", "VARCHAR(24)"),
    ("scans", "yolo_latency_ms", "INTEGER"),
    ("scans", "clairic_latency_ms", "INTEGER"),
    ("scans", "vlm_passes", "INTEGER"),
    ("scans", "vlm_input_tokens", "INTEGER"),
    ("scans", "vlm_image_tokens", "INTEGER"),
    ("scans", "vlm_truncated", "BOOLEAN NOT NULL DEFAULT 0"),
    ("detected_bottles", "abv", "FLOAT"),
    ("detected_bottles", "crop_index", "INTEGER"),
    ("detected_bottles", "tile_index", "INTEGER"),
    ("detected_bottles", "low_confidence", "BOOLEAN NOT NULL DEFAULT 0"),
    ("detected_bottles", "p_null", "FLOAT"),
    ("detected_bottles", "enrichment_status", "VARCHAR(24) NOT NULL DEFAULT 'none'"),
    ("detected_bottles", "distillery", "VARCHAR(160)"),
    ("detected_bottles", "region", "VARCHAR(120)"),
    ("detected_bottles", "country", "VARCHAR(80)"),
    ("detected_bottles", "cask_type", "VARCHAR(240)"),
    ("detected_bottles", "tasting_notes", "TEXT"),
    ("detected_bottles", "avg_price_usd", "FLOAT"),
    ("detected_bottles", "price_range", "VARCHAR(120)"),
    ("detected_bottles", "enrichment_source", "VARCHAR(60)"),
    ("detected_bottles", "enrichment_url", "VARCHAR(500)"),
    ("scan_matches", "p_null", "FLOAT"),
    ("scan_matches", "spotted_age", "FLOAT"),
    ("scan_matches", "tile_index", "INTEGER"),
)


def _apply_sqlite_migrations(sync_conn) -> None:
    for table_name, col_name, col_type in _SCHEMA_MIGRATIONS:
        rows = sync_conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
        existing_cols = {row[1] for row in rows}
        if existing_cols and col_name not in existing_cols:
            sync_conn.execute(
                text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}")
            )


def create_engine_and_sessionmaker(
    database_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    if database_url.startswith("sqlite+aiosqlite:///"):
        db_file = database_url.removeprefix("sqlite+aiosqlite:///")
        if db_file and db_file != ":memory:":
            Path(db_file).parent.mkdir(parents=True, exist_ok=True)

    engine = create_async_engine(
        database_url,
        echo=False,
        future=True,
        connect_args={"timeout": 30},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory


async def init_db(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    seed_default_wishlist: bool = True,
) -> None:
    from app.models import Wishlist  # noqa: F401 - ensure all models register on Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_apply_sqlite_migrations)

    if seed_default_wishlist:
        async with session_factory() as session:
            existing = await session.scalar(select(Wishlist.id).limit(1))
            if existing is None:
                session.add(
                    Wishlist(
                        name="Main Wishlist",
                        description="Default bottle hunting list",
                    )
                )
                await session.commit()


async def yield_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
