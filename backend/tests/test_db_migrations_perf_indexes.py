"""Стартовые индексы под горячие фильтры (services-01-F8, services-06-F4, services-08-F6).

Существующие БД получают индексы только миграцией: `create_all` не трогает уже
созданные таблицы. Тест поднимает замороженную схему 2.25.1 и проверяет, что
после стартовых миграций есть все пять индексов, повторный прогон ничего не
ломает, а запросы квоты/банов/дедлайнов идут по индексу, а не сканом таблицы.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base
from app.models import (
    AmneziaWg2AccessPolicy,
    Node,
    OpenVpnAccessPolicy,
    OpenVpnBufferGuardEvent,
    User,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)

SCHEMA_2_25_1 = Path(__file__).parent / "fixtures" / "schema_2_25_1.sql"

EXPECTED_INDEXES = {
    "wg_access_policy": "ix_wg_access_policy_expires_at",
    "openvpn_access_policy": "ix_openvpn_access_policy_access_until",
    "amneziawg2_access_policies": "ix_amneziawg2_access_policies_access_until",
    "openvpn_buffer_guard_events": "ix_openvpn_buffer_guard_events_ban_expires_at",
    "vpn_configs": "ix_vpn_configs_owner_active",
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


def _index_names(engine, table: str) -> set[str]:
    return {idx["name"] for idx in inspect(engine).get_indexes(table)}


@pytest.fixture()
def legacy_engine(tmp_path: Path, monkeypatch):
    """БД, созданная 2.25.1: таблицы есть, новых индексов нет."""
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


def test_legacy_database_gets_all_indexes(legacy_engine):
    # Порядок как в main._seed_database.
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()

    for table, index in EXPECTED_INDEXES.items():
        assert index in _index_names(legacy_engine, table), (table, index)


def test_second_start_is_idempotent(legacy_engine):
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()
    with legacy_engine.connect() as conn:
        before = conn.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'index' ORDER BY name")).all()
    database.run_db_migrations()
    with legacy_engine.connect() as conn:
        after = conn.execute(text("SELECT name, sql FROM sqlite_master WHERE type = 'index' ORDER BY name")).all()
    assert after == before


def test_fresh_schema_has_same_indexes(tmp_path: Path):
    """Новая БД из моделей — те же имена индексов, что создаёт миграция."""
    engine = _file_engine(tmp_path)
    try:
        Base.metadata.create_all(engine)
        for table, index in EXPECTED_INDEXES.items():
            assert index in _index_names(engine, table), (table, index)
    finally:
        engine.dispose()


def test_migration_creates_missing_index_on_existing_table(tmp_path: Path, monkeypatch):
    engine = _file_engine(tmp_path)
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.execute(text("DROP INDEX ix_openvpn_buffer_guard_events_ban_expires_at"))
        assert "ix_openvpn_buffer_guard_events_ban_expires_at" not in _index_names(
            engine, "openvpn_buffer_guard_events"
        )
        monkeypatch.setattr(database, "engine", engine)

        database._migrate_perf_indexes()
        database._migrate_perf_indexes()

        assert "ix_openvpn_buffer_guard_events_ban_expires_at" in _index_names(
            engine, "openvpn_buffer_guard_events"
        )
    finally:
        engine.dispose()


def test_migration_skips_missing_tables(tmp_path: Path, monkeypatch):
    """Старая БД без части таблиц/колонок: миграция молча пропускает их."""
    engine = _file_engine(tmp_path)
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
            conn.execute(
                text(
                    "CREATE TABLE openvpn_access_policy "
                    "(id INTEGER NOT NULL PRIMARY KEY, node_id INTEGER NOT NULL, client_name VARCHAR(64))"
                )
            )
        monkeypatch.setattr(database, "engine", engine)
        database._migrate_perf_indexes()
        assert _index_names(engine, "openvpn_access_policy") == set()
    finally:
        engine.dispose()


def test_legacy_policy_table_gets_index_after_column_add(tmp_path: Path, monkeypatch):
    """Колонка дедлайна добавляется позже: индекс создаётся после неё, старт не падает."""
    engine = _file_engine(tmp_path)
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE openvpn_access_policy"))
            conn.execute(
                text(
                    "CREATE TABLE openvpn_access_policy ("
                    "id INTEGER NOT NULL PRIMARY KEY, node_id INTEGER NOT NULL, "
                    "client_name VARCHAR(64) NOT NULL, UNIQUE (node_id, client_name))"
                )
            )
        monkeypatch.setattr(database, "engine", engine)
        monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))

        database.run_db_migrations()

        assert "ix_openvpn_access_policy_access_until" in _index_names(engine, "openvpn_access_policy")
    finally:
        engine.dispose()


def test_quota_query_uses_owner_index(legacy_engine):
    """count_user_configs: owner_id + ha_primary_config_id IS NULL — не скан таблицы."""
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()
    session = sessionmaker(bind=legacy_engine)()
    try:
        session.add(Node(id=1, name="local", host="127.0.0.1", is_local=True))
        session.add(User(id=1, username="admin", password_hash="x", role=UserRole.admin))
        session.commit()
        rows = [
            VpnConfig(
                node_id=1,
                client_name=f"client{i}",
                vpn_type=VpnType.wireguard,
                owner_id=1,
                ha_primary_config_id=None if i % 2 else i,
            )
            for i in range(1, 2001)
        ]
        session.add_all(rows)
        session.commit()
    finally:
        session.close()
    with legacy_engine.begin() as conn:
        conn.execute(text("ANALYZE"))
        plan = conn.execute(
            text(
                "EXPLAIN QUERY PLAN "
                "SELECT DISTINCT client_name, vpn_type FROM vpn_configs "
                "WHERE owner_id = 1 AND ha_primary_config_id IS NULL"
            )
        ).all()
    text_plan = " ".join(str(row[-1]) for row in plan)
    assert "ix_vpn_configs_owner_active" in text_plan, text_plan
    assert "SCAN vpn_configs" not in text_plan, text_plan


def test_temp_ban_expiry_query_uses_index(legacy_engine):
    """process_temp_ban_expiries: ban_expires_at IS NOT NULL AND ban_expires_at <= now."""
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()
    now = datetime(2026, 12, 12, 12, 0, 0)
    session = sessionmaker(bind=legacy_engine)()
    try:
        session.add(Node(id=1, name="local", host="127.0.0.1", is_local=True))
        session.commit()
        session.add_all(
            [
                OpenVpnBufferGuardEvent(
                    node_id=1,
                    unit="vpn-udp",
                    mode="temp_ban",
                    common_name=f"c{i}",
                    created_at=now - timedelta(days=1),
                    ban_expires_at=None if i > 5 else now - timedelta(minutes=i),
                )
                for i in range(1, 2001)
            ]
        )
        session.commit()
    finally:
        session.close()
    with legacy_engine.begin() as conn:
        conn.execute(text("ANALYZE"))
        plan = conn.execute(
            text(
                "EXPLAIN QUERY PLAN "
                "SELECT * FROM openvpn_buffer_guard_events "
                "WHERE ban_expires_at IS NOT NULL AND ban_expires_at <= :now "
                "ORDER BY node_id ASC, id ASC"
            ),
            {"now": now},
        ).all()
    text_plan = " ".join(str(row[-1]) for row in plan)
    assert "ix_openvpn_buffer_guard_events_ban_expires_at" in text_plan, text_plan


def test_access_deadline_query_uses_index(legacy_engine):
    """apply_due_access_blocks после SQL-фильтра по дедлайну читает диапазон индекса."""
    Base.metadata.create_all(bind=database.engine)
    database.run_db_migrations()
    now = datetime(2026, 12, 12, 12, 0, 0)
    session = sessionmaker(bind=legacy_engine)()
    try:
        session.add(Node(id=1, name="local", host="127.0.0.1", is_local=True))
        session.commit()
        session.add_all(
            [
                OpenVpnAccessPolicy(
                    node_id=1,
                    client_name=f"o{i}",
                    access_until=now + timedelta(days=30),
                )
                for i in range(1, 1001)
            ]
        )
        session.add_all(
            [
                WgAccessPolicy(node_id=1, client_name=f"w{i}", expires_at=now + timedelta(days=30))
                for i in range(1, 1001)
            ]
        )
        session.add_all(
            [
                AmneziaWg2AccessPolicy(node_id=1, client_name=f"a{i}", access_until=now + timedelta(days=30))
                for i in range(1, 1001)
            ]
        )
        session.add_all(
            [
                OpenVpnAccessPolicy(node_id=1, client_name=f"due-o{i}", access_until=now - timedelta(minutes=i))
                for i in range(1, 4)
            ]
        )
        session.commit()
    finally:
        session.close()

    queries = {
        "openvpn_access_policy": (
            "SELECT * FROM openvpn_access_policy WHERE access_until IS NOT NULL AND access_until <= :now",
            "ix_openvpn_access_policy_access_until",
        ),
        "wg_access_policy": (
            "SELECT * FROM wg_access_policy WHERE expires_at IS NOT NULL AND expires_at <= :now",
            "ix_wg_access_policy_expires_at",
        ),
        "amneziawg2_access_policies": (
            "SELECT * FROM amneziawg2_access_policies WHERE access_until IS NOT NULL AND access_until <= :now",
            "ix_amneziawg2_access_policies_access_until",
        ),
    }
    with legacy_engine.begin() as conn:
        conn.execute(text("ANALYZE"))
        for table, (sql, index) in queries.items():
            plan = conn.execute(text("EXPLAIN QUERY PLAN " + sql), {"now": now}).all()
            text_plan = " ".join(str(row[-1]) for row in plan)
            assert index in text_plan, (table, text_plan)
