"""Separate SQLite database for bulk provider CIDR rows."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import get_settings
from app.database import apply_sqlite_connection_pragmas
from app.paths import resolve_sqlite_db_path

logger = logging.getLogger(__name__)
settings = get_settings()
_is_sqlite = settings.cidr_database_url.startswith("sqlite")
_connect_args = {"check_same_thread": False, "timeout": 30} if _is_sqlite else {}
cidr_engine = create_engine(settings.cidr_database_url, connect_args=_connect_args)


@event.listens_for(cidr_engine, "connect")
def _set_cidr_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
    if not _is_sqlite:
        return
    cursor = dbapi_connection.cursor()
    apply_sqlite_connection_pragmas(cursor)
    cursor.close()


CidrSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=cidr_engine)


class CidrBase(DeclarativeBase):
    pass


def resolve_cidr_db_path() -> Path:
    return resolve_sqlite_db_path(
        get_settings().cidr_database_url,
        default_relative="data/cidr/cidr.db",
    )


def get_cidr_db():
    db = CidrSessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_cidr_data_dirs() -> None:
    """Ensure SQLite CIDR paths exist before first DB open."""
    if not _is_sqlite:
        return
    from app.paths import resolve_backend_path

    cfg = get_settings()
    resolve_cidr_db_path().parent.mkdir(parents=True, exist_ok=True)
    resolve_backend_path(cfg.cidr_list_dir).mkdir(parents=True, exist_ok=True)
    resolve_backend_path(cfg.cidr_db_staging_dir).mkdir(parents=True, exist_ok=True)


def _normalize_empty_provider_geo(engine) -> None:
    """Backfill legacy ``''`` geo fields to NULL in ``provider_cidr``.

    Older staging imports stored an empty string for absent geo data, and the
    compile path reads a non-NULL value as "has geo", so region-scoped builds
    dropped every such provider. Idempotent: the UPDATEs match nothing once the
    database is normalized.
    """
    inspector = inspect(engine)
    if "provider_cidr" not in inspector.get_table_names():
        return

    with engine.begin() as conn:
        regions = conn.execute(
            text("UPDATE provider_cidr SET region_scope = NULL WHERE region_scope = ''")
        ).rowcount
        countries = conn.execute(
            text("UPDATE provider_cidr SET country_codes = NULL WHERE country_codes = ''")
        ).rowcount

    if regions or countries:
        logger.info(
            "CIDR DB migration: normalized empty geo fields (%d region, %d country rows)",
            regions,
            countries,
        )


def _count_provider_rows_missing_in_cidr(cidr_path: Path, main_path: Path) -> int:
    """Rows of ``main.provider_cidr`` (by key) that are not in ``cidr.provider_cidr`` yet."""
    conn = sqlite3.connect(str(cidr_path), timeout=30)
    try:
        apply_sqlite_connection_pragmas(conn.cursor())
        conn.execute("ATTACH DATABASE ? AS maindb", (str(main_path),))
        return conn.execute(
            "SELECT COUNT(*) FROM ("
            "SELECT provider_key, cidr FROM maindb.provider_cidr "
            "EXCEPT SELECT provider_key, cidr FROM provider_cidr)"
        ).fetchone()[0]
    finally:
        conn.close()


def run_cidr_db_migrations() -> None:
    """Create cidr.db schema, normalize legacy geo fields and migrate provider_cidr."""
    from app.cidr_models import ProviderCidr  # noqa: F401
    from app.database import engine as main_engine

    ensure_cidr_data_dirs()
    CidrBase.metadata.create_all(bind=cidr_engine)
    _normalize_empty_provider_geo(cidr_engine)

    main_inspector = inspect(main_engine)
    if "provider_cidr" not in main_inspector.get_table_names():
        return

    with main_engine.connect() as conn:
        main_count = conn.execute(text("SELECT COUNT(*) FROM provider_cidr")).scalar()

    cidr_inspector = inspect(cidr_engine)
    cidr_count = 0
    if "provider_cidr" in cidr_inspector.get_table_names():
        with cidr_engine.connect() as conn:
            cidr_count = conn.execute(text("SELECT COUNT(*) FROM provider_cidr")).scalar()

    if main_count == 0:
        with main_engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS provider_cidr"))
        logger.info("CIDR DB migration: dropped empty provider_cidr from main DB")
        return

    from app.database import resolve_main_db_path

    main_path = resolve_main_db_path()
    cidr_path = resolve_cidr_db_path()

    if cidr_count > 0:
        missing = _count_provider_rows_missing_in_cidr(cidr_path=cidr_path, main_path=main_path)
        if missing == 0:
            with main_engine.begin() as conn:
                conn.execute(text("DROP TABLE IF EXISTS provider_cidr"))
            logger.info(
                "CIDR DB migration: all %d provider_cidr rows already in cidr.db — dropped the leftover main table",
                main_count,
            )
            return
        logger.warning(
            "CIDR DB migration skipped: main has %d provider_cidr rows, %d of them missing in cidr.db (%d there); "
            "main table kept",
            main_count,
            missing,
            cidr_count,
        )
        return

    cidr_path.parent.mkdir(parents=True, exist_ok=True)

    logger.info(
        "CIDR DB migration: copying %d provider_cidr rows from %s to %s",
        main_count,
        main_path,
        cidr_path,
    )

    conn = sqlite3.connect(str(cidr_path), timeout=30)
    try:
        apply_sqlite_connection_pragmas(conn.cursor())
        conn.execute("ATTACH DATABASE ? AS maindb", (str(main_path),))
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                INSERT INTO provider_cidr (id, provider_key, cidr, region_scope, country_codes, refreshed_at)
                SELECT id, provider_key, cidr, region_scope, country_codes,
                       COALESCE(refreshed_at, datetime('now'))
                FROM maindb.provider_cidr
                """
            )
            # Сверка до commit: иначе расхождение оставляет часть строк в cidr.db,
            # а со следующего старта копия считается готовой (main-таблица — зомби).
            migrated = conn.execute("SELECT COUNT(*) FROM provider_cidr").fetchone()[0]
            if migrated != main_count:
                raise RuntimeError(
                    f"CIDR DB migration count mismatch: expected {main_count}, got {migrated}"
                )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    finally:
        conn.close()

    with main_engine.begin() as conn:
        conn.execute(text("DROP TABLE provider_cidr"))

    logger.info("CIDR DB migration: migrated %d rows and dropped provider_cidr from main DB", main_count)
