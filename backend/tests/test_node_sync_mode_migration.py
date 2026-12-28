"""HA-13: стартовая миграция приводит сохранённый node_sync_groups.sync_mode к двум режимам.

`manual` и другие варианты написания `manual_full` → `manual_full`, `Auto`/`AUTO` → `auto`,
неизвестное значение → `manual_full`; повторный запуск ничего не меняет.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus


@pytest.fixture()
def file_engine(tmp_path: Path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'adminpanel.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        database.apply_sqlite_connection_pragmas(dbapi_connection.cursor())

    Base.metadata.create_all(engine)
    monkeypatch.setattr(database, "engine", engine)
    yield engine
    engine.dispose()


def test_migration_normalizes_legacy_sync_modes(file_engine):
    session = sessionmaker(bind=file_engine)()
    try:
        primary = Node(
            name="Основной",
            host="127.0.0.1",
            port=9100,
            api_key_hash="h",
            api_key_encrypted="e",
            status=NodeStatus.online,
            node_kind="vpn",
            node_metadata="{}",
        )
        session.add(primary)
        session.commit()
        session.refresh(primary)

        legacy = {
            "manual": "manual_full",
            "Manual_Full": "manual_full",
            "AUTO": "auto",
            "Auto ": "auto",
            "auto": "auto",
            "manual_full": "manual_full",
            "garbage": "manual_full",
        }
        groups: dict[str, str] = {}
        for index, raw in enumerate(legacy):
            group = NodeSyncGroup(
                name=f"ha-{index}",
                shared_domain="vpn.example.com",
                primary_node_id=primary.id,
                replica_node_ids=json.dumps([primary.id + 1]),
                sync_mode=raw,
                sync_status=SyncStatus.unknown,
            )
            session.add(group)
            groups[raw] = group.name
        session.commit()
    finally:
        session.close()

    database._migrate_node_sync_groups_sync_mode()
    database._migrate_node_sync_groups_sync_mode()

    check = sessionmaker(bind=file_engine)()
    try:
        for raw, expected in legacy.items():
            stored = check.query(NodeSyncGroup).filter(NodeSyncGroup.name == groups[raw]).one()
            assert stored.sync_mode == expected, raw
    finally:
        check.close()


def test_migration_marks_only_never_synced_groups(file_engine):
    factory = sessionmaker(bind=file_engine)
    with factory() as session:
        primary = Node(name="p", host="127.0.0.1", port=9100, api_key_hash="h", api_key_encrypted="e")
        session.add(primary)
        session.flush()
        for name, synced_at in (("synced", datetime(2026, 1, 1)), ("never", None)):
            session.add(
                NodeSyncGroup(
                    name=name, shared_domain="vpn.example.com", primary_node_id=primary.id, last_sync_at=synced_at
                )
            )
        session.commit()
    with file_engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE node_sync_groups DROP COLUMN awaiting_first_sync")

    database._migrate_node_sync_groups_awaiting_first_sync()
    with factory() as session:
        assert {g.name: g.awaiting_first_sync for g in session.query(NodeSyncGroup)} == {
            "synced": False,
            "never": True,
        }
        session.query(NodeSyncGroup).update({"awaiting_first_sync": False})
        session.commit()

    database._migrate_node_sync_groups_awaiting_first_sync()
    with factory() as session:
        assert not session.query(NodeSyncGroup).filter(NodeSyncGroup.awaiting_first_sync.is_(True)).count()
