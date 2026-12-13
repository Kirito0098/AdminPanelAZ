"""Колонка `openvpn_access_policy.cooldown_until` появляется на уже существующей БД.

Срок дисконнект-кулдауна материализован в строке политики, а не в памяти панели.
`create_all` не трогает созданную таблицу, поэтому колонку добавляет стартовая
миграция — идемпотентно и на замороженной схеме 2.25.1.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base
from app.models import Node, OpenVpnAccessPolicy

SCHEMA_2_25_1 = Path(__file__).parent / "fixtures" / "schema_2_25_1.sql"


@pytest.fixture()
def legacy_engine(tmp_path: Path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'adminpanel.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        database.apply_sqlite_connection_pragmas(dbapi_connection.cursor())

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


def _columns(engine, table: str) -> set[str]:
    return {col["name"] for col in inspect(engine).get_columns(table)}


def test_legacy_database_gets_the_cooldown_column(legacy_engine):
    Base.metadata.create_all(bind=database.engine)
    assert "cooldown_until" not in _columns(legacy_engine, "openvpn_access_policy")

    database.run_db_migrations()

    assert "cooldown_until" in _columns(legacy_engine, "openvpn_access_policy")


def test_second_start_keeps_the_column_and_its_values(legacy_engine):
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()
    session = database.SessionLocal()
    try:
        session.add(Node(id=1, name="local", host="127.0.0.1", is_local=True))
        session.commit()
    finally:
        session.close()
    with legacy_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO openvpn_access_policy "
                "(node_id, client_name, is_temp_blocked, is_permanent_blocked, updated_at, cooldown_until) "
                "VALUES (1, 'mira', 0, 0, '2026-12-12 12:00:00.000000', '2026-12-12 12:00:00.000000')"
            )
        )

    database.run_db_migrations()

    with legacy_engine.connect() as conn:
        rows = conn.execute(
            text("SELECT cooldown_until FROM openvpn_access_policy WHERE client_name = 'mira'")
        ).scalars().all()
    assert len(rows) == 1 and rows[0].startswith("2026-12-12")


def test_model_round_trips_the_cooldown_column(legacy_engine):
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()
    session = database.SessionLocal()
    try:
        session.add(Node(id=1, name="local", host="127.0.0.1", is_local=True))
        session.commit()
        row = OpenVpnAccessPolicy(node_id=1, client_name="mira")
        session.add(row)
        session.commit()
        assert row.cooldown_until is None
    finally:
        session.close()
