"""Разовый перенос provider_cidr: сверка до commit, DROP только после успеха.

Раньше перенос коммитил строки в cidr.db и лишь потом сверял число с main-БД:
при расхождении панель не стартовала, а со следующего раза копия считалась
готовой — таблица `provider_cidr` в main-БД оставалась навсегда. Теперь сверка
идёт до commit (иначе rollback), а ветка «в cidr.db уже есть строки» сверяет
ключи и дропает main-таблицу, когда все строки уже перенесены.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, inspect, text

from app import cidr_database, database

_PROVIDER_CIDR_DDL = """
CREATE TABLE provider_cidr (
    id INTEGER NOT NULL,
    provider_key VARCHAR(64) NOT NULL,
    cidr VARCHAR(64) NOT NULL,
    region_scope VARCHAR(64),
    country_codes VARCHAR(64),
    refreshed_at DATETIME,
    PRIMARY KEY (id),
    CONSTRAINT uq_provider_cidr_key UNIQUE (provider_key, cidr)
)
"""


def _engine(path: Path):
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False, "timeout": 30})

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        database.apply_sqlite_connection_pragmas(dbapi_connection.cursor())

    return engine


def _seed_main(path: Path, rows: list[tuple[int, str, str]]) -> None:
    engine = _engine(path)
    try:
        with engine.begin() as conn:
            conn.execute(text(_PROVIDER_CIDR_DDL))
            for row_id, key, cidr in rows:
                conn.execute(
                    text("INSERT INTO provider_cidr (id, provider_key, cidr) VALUES (:id, :key, :cidr)"),
                    {"id": row_id, "key": key, "cidr": cidr},
                )
    finally:
        engine.dispose()


def _seed_cidr(path: Path, rows: list[tuple[int, str, str]]) -> None:
    engine = _engine(path)
    try:
        with engine.begin() as conn:
            conn.execute(text(_PROVIDER_CIDR_DDL))
            for row_id, key, cidr in rows:
                conn.execute(
                    text("INSERT INTO provider_cidr (id, provider_key, cidr) VALUES (:id, :key, :cidr)"),
                    {"id": row_id, "key": key, "cidr": cidr},
                )
    finally:
        engine.dispose()


@pytest.fixture()
def paths(tmp_path: Path, monkeypatch):
    main_path = tmp_path / "adminpanel.db"
    cidr_path = tmp_path / "cidr.db"
    main_engine = _engine(main_path)
    cidr_engine = _engine(cidr_path)
    monkeypatch.setattr(database, "engine", main_engine)
    monkeypatch.setattr(cidr_database, "cidr_engine", cidr_engine)
    monkeypatch.setattr(cidr_database, "ensure_cidr_data_dirs", lambda: None)
    monkeypatch.setattr(cidr_database, "resolve_cidr_db_path", lambda: cidr_path)
    monkeypatch.setattr(database, "resolve_main_db_path", lambda: main_path)
    try:
        yield main_path, cidr_path
    finally:
        main_engine.dispose()
        cidr_engine.dispose()


def _tables(path: Path) -> set[str]:
    engine = _engine(path)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _rows(path: Path, sql: str) -> list[tuple]:
    engine = _engine(path)
    try:
        with engine.connect() as conn:
            return conn.execute(text(sql)).all()
    finally:
        engine.dispose()


def test_rows_are_copied_and_main_table_dropped(paths):
    main_path, cidr_path = paths
    _seed_main(main_path, [(1, "p1", "10.0.0.0/8"), (2, "p2", "192.168.0.0/16"), (3, "p3", "172.16.0.0/12")])

    cidr_database.run_cidr_db_migrations()

    assert _rows(cidr_path, "SELECT provider_key FROM provider_cidr ORDER BY provider_key") == [
        ("p1",),
        ("p2",),
        ("p3",),
    ]
    assert "provider_cidr" not in _tables(main_path)


def test_count_mismatch_rolls_back_and_keeps_main_table(paths):
    main_path, cidr_path = paths
    _seed_main(main_path, [(1, "p1", "10.0.0.0/8"), (2, "p2", "192.168.0.0/16"), (3, "p3", "172.16.0.0/12")])
    _seed_cidr(cidr_path, [])
    engine = _engine(cidr_path)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TRIGGER drop_last AFTER INSERT ON provider_cidr "
                    "BEGIN DELETE FROM provider_cidr WHERE provider_key = 'p3'; END"
                )
            )
    finally:
        engine.dispose()

    with pytest.raises(RuntimeError, match="count mismatch"):
        cidr_database.run_cidr_db_migrations()

    assert "provider_cidr" in _tables(main_path)
    assert _rows(cidr_path, "SELECT COUNT(*) FROM provider_cidr") == [(0,)]
    assert _rows(main_path, "SELECT COUNT(*) FROM provider_cidr") == [(3,)]


def test_fully_migrated_rows_drop_the_leftover_main_table(paths):
    main_path, cidr_path = paths
    rows = [(1, "p1", "10.0.0.0/8"), (2, "p2", "192.168.0.0/16")]
    _seed_main(main_path, rows)
    _seed_cidr(cidr_path, rows)

    cidr_database.run_cidr_db_migrations()

    assert "provider_cidr" not in _tables(main_path)
    assert _rows(cidr_path, "SELECT COUNT(*) FROM provider_cidr") == [(2,)]


def test_partially_migrated_rows_keep_both_tables(paths):
    main_path, cidr_path = paths
    _seed_main(main_path, [(1, "p1", "10.0.0.0/8"), (2, "p2", "192.168.0.0/16")])
    _seed_cidr(cidr_path, [(1, "p1", "10.0.0.0/8")])

    cidr_database.run_cidr_db_migrations()

    assert "provider_cidr" in _tables(main_path)
    assert _rows(main_path, "SELECT COUNT(*) FROM provider_cidr") == [(2,)]


def test_second_run_is_a_no_op(paths):
    main_path, cidr_path = paths
    _seed_main(main_path, [(1, "p1", "10.0.0.0/8")])

    cidr_database.run_cidr_db_migrations()
    cidr_database.run_cidr_db_migrations()

    assert "provider_cidr" not in _tables(main_path)
    assert _rows(cidr_path, "SELECT COUNT(*) FROM provider_cidr") == [(1,)]
