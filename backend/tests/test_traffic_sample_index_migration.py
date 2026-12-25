"""Лишний индекс ix_user_traffic_sample_node_id (префикс node_created) снимается миграцией."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base

SCHEMA_2_25_1 = Path(__file__).parent / "fixtures" / "schema_2_25_1.sql"
REDUNDANT = "ix_user_traffic_sample_node_id"
KEPT = {
    "ix_user_traffic_sample_node_created",
    "ix_user_traffic_sample_created_at",
    "ix_user_traffic_sample_node_client_created",
    "ix_user_traffic_sample_node_name_norm",
}


def _file_engine(tmp_path: Path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'adminpanel.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        database.apply_sqlite_connection_pragmas(dbapi_connection.cursor())

    return engine


def _sample_indexes(engine) -> set[str]:
    with engine.connect() as conn:
        return {
            row[0]
            for row in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'user_traffic_sample'")
            )
            if not row[0].startswith("sqlite_autoindex")
        }


@pytest.fixture()
def legacy_engine(tmp_path: Path, monkeypatch):
    engine = _file_engine(tmp_path)
    raw = engine.raw_connection()
    try:
        raw.executescript(SCHEMA_2_25_1.read_text(encoding="utf-8"))
        raw.commit()
    finally:
        raw.close()
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    yield engine
    engine.dispose()


def test_legacy_database_loses_only_redundant_indexes(legacy_engine):
    with legacy_engine.begin() as conn:
        conn.execute(
            text("CREATE INDEX ix_user_traffic_sample_name_created ON user_traffic_sample (common_name, created_at)")
        )
    assert REDUNDANT in _sample_indexes(legacy_engine)

    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()

    assert _sample_indexes(legacy_engine) == KEPT


def test_second_start_changes_nothing(legacy_engine):
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()
    with legacy_engine.connect() as conn:
        before = conn.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'index' ORDER BY name")).all()

    database.run_db_migrations()

    with legacy_engine.connect() as conn:
        after = conn.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'index' ORDER BY name")).all()
    assert after == before


def test_fresh_schema_does_not_create_the_redundant_index(tmp_path: Path):
    engine = _file_engine(tmp_path)
    try:
        Base.metadata.create_all(engine)

        assert REDUNDANT not in _sample_indexes(engine)
        assert {"ix_user_traffic_sample_node_created", "ix_user_traffic_sample_created_at"} <= _sample_indexes(engine)
    finally:
        engine.dispose()


def test_node_id_index_is_kept_while_its_replacement_is_missing(tmp_path: Path, monkeypatch):
    engine = _file_engine(tmp_path)
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.execute(text(f"CREATE INDEX {REDUNDANT} ON user_traffic_sample (node_id)"))
            conn.execute(text("DROP INDEX ix_user_traffic_sample_node_created"))
        monkeypatch.setattr(database, "engine", engine)

        database._migrate_user_traffic_sample_drop_node_id_index()

        assert REDUNDANT in _sample_indexes(engine)
    finally:
        engine.dispose()
