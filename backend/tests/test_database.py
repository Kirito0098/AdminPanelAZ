"""Database migrations and scanners pass the owning node id for mTLS pinning."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base
from app.models import Node, NodeStatus
from app.services import node_adapter


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def test_database_client_scanner_passes_node_id(db, monkeypatch):
    node = Node(
        name="remote-mtls",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    captured: list[dict] = []

    class _FakeRemote:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        def list_openvpn_clients(self):
            return []

        def list_wireguard_clients(self):
            return []

    monkeypatch.setattr(node_adapter, "RemoteNodeAdapter", _FakeRemote)
    monkeypatch.setattr("app.services.node_manager.get_api_key_plain", lambda _node: "key")

    database._scan_node_clients(db)

    assert captured and captured[0]["node_id"] == node.id


def test_vpn_configs_migration_scanner_passes_node_id(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE vpn_configs"))
        conn.execute(
            text(
                """
                CREATE TABLE vpn_configs (
                    id INTEGER NOT NULL PRIMARY KEY,
                    client_name VARCHAR(32) NOT NULL,
                    vpn_type VARCHAR(16) NOT NULL,
                    owner_id INTEGER NOT NULL,
                    cert_expire_days INTEGER,
                    description VARCHAR(255),
                    created_at DATETIME,
                    updated_at DATETIME
                )
                """
            )
        )
    Session = sessionmaker(bind=engine)
    session = Session()
    local = Node(
        name="local",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        is_local=True,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    remote = Node(
        name="remote",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        status=NodeStatus.online,
        node_metadata="{}",
    )
    session.add_all([local, remote])
    session.commit()
    remote_id = remote.id
    session.close()

    captured: list[dict] = []

    class _FakeLocal:
        def list_openvpn_clients(self):
            return []

        def list_wireguard_clients(self):
            return []

    class _FakeRemote:
        def __init__(self, **kwargs):
            captured.append(kwargs)

        def list_openvpn_clients(self):
            return []

        def list_wireguard_clients(self):
            return []

    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", Session)
    monkeypatch.setattr(node_adapter, "LocalNodeAdapter", _FakeLocal)
    monkeypatch.setattr(node_adapter, "RemoteNodeAdapter", _FakeRemote)
    monkeypatch.setattr("app.services.node_manager.get_api_key_plain", lambda _node: "key")

    try:
        database._migrate_vpn_configs_node_scope()
    finally:
        engine.dispose()

    assert captured and captured[0]["node_id"] == remote_id


def test_migration_makes_unlock_redemption_node_id_nullable(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}", connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE unlock_code_redemptions (
                    id INTEGER NOT NULL PRIMARY KEY,
                    code_id INTEGER NOT NULL,
                    user_id INTEGER,
                    client_name VARCHAR(64) NOT NULL,
                    node_id INTEGER NOT NULL,
                    redeemed_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO unlock_code_redemptions
                    (id, code_id, user_id, client_name, node_id, redeemed_at)
                VALUES (1, 10, 20, 'alice', 30, '2026-01-01 00:00:00')
                """
            )
        )
    monkeypatch.setattr(database, "engine", engine)

    try:
        database._migrate_unlock_redemptions_nullable_node()
        database._migrate_unlock_redemptions_nullable_node()
        inspector = inspect(engine)
        cols = {col["name"]: col for col in inspector.get_columns("unlock_code_redemptions")}
        assert cols["node_id"]["nullable"] is True
        indexes = {index["name"] for index in inspector.get_indexes("unlock_code_redemptions")}
        assert {
            "uq_unlock_code_redemptions_code_user",
            "uq_unlock_code_redemptions_code_client_node_orphan",
        }.issubset(indexes)
        with engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT code_id, user_id, client_name, node_id "
                    "FROM unlock_code_redemptions WHERE id = 1"
                )
            ).one()
        assert tuple(row) == (10, 20, "alice", 30)
    finally:
        engine.dispose()
