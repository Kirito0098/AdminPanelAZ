"""Cert expiry sync must not turn a failed expiry map into two node calls per client.

When ``index.txt``/``/openvpn/certs/expiry`` cannot be read, a 500-client installation used
to make ~1000 HTTP calls with timeouts inside one tick and one open transaction. The map
failure now skips the fallback entirely, a real "CN not in index" fallback is capped, and
each node is committed on its own.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, User, VpnConfig, VpnType
from app.services import cert_sync_worker


class _Adapter:
    def __init__(self, *, expire_map=None, error: Exception | None = None):
        self.expire_map = expire_map or {}
        self.error = error
        self.calls: dict[str, int] = {}

    def get_openvpn_cert_expiry_map(self) -> dict[str, datetime]:
        self.calls["get_openvpn_cert_expiry_map"] = self.calls.get("get_openvpn_cert_expiry_map", 0) + 1
        if self.error is not None:
            raise self.error
        return self.expire_map

    def get_profile_files(self, client_name: str, vpn_type) -> list[dict[str, str]]:
        self.calls["get_profile_files"] = self.calls.get("get_profile_files", 0) + 1
        return [{"path": f"/root/antizapret/client/openvpn/antizapret/antizapret-{client_name}.ovpn"}]

    def read_profile_file(self, path: str) -> str:
        self.calls["read_profile_file"] = self.calls.get("read_profile_file", 0) + 1
        return "client\n"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False, autocommit=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db, name: str = "node-1") -> Node:
    node = Node(name=name, host="127.0.0.1", port=9100)
    db.add(node)
    db.commit()
    return node


def _configs(db, node: Node, count: int, *, prefix: str = "client") -> list[VpnConfig]:
    owner = db.query(User).first()
    if owner is None:
        owner = User(username="owner", password_hash="x")
        db.add(owner)
        db.commit()
    configs = [
        VpnConfig(node_id=node.id, client_name=f"{prefix}{index:03d}", vpn_type=VpnType.openvpn, owner_id=owner.id)
        for index in range(count)
    ]
    db.add_all(configs)
    db.commit()
    return configs


def _wire(monkeypatch, adapter) -> None:
    monkeypatch.setattr(cert_sync_worker, "get_adapter_for_node", lambda _node: adapter)


def test_failed_expiry_map_makes_no_per_client_fallback(db, monkeypatch):
    node = _node(db)
    _configs(db, node, 5)
    adapter = _Adapter(error=RuntimeError("index.txt unavailable"))
    _wire(monkeypatch, adapter)

    updated = cert_sync_worker._sync_node(db, node)

    assert updated == 0
    assert adapter.calls["get_openvpn_cert_expiry_map"] == 1
    assert "get_profile_files" not in adapter.calls
    assert "read_profile_file" not in adapter.calls


def test_missing_cn_in_a_good_map_falls_back_only_for_that_client(db, monkeypatch):
    node = _node(db)
    _configs(db, node, 3)
    known = datetime.now(timezone.utc) + timedelta(days=30)
    adapter = _Adapter(expire_map={"client000": known})
    _wire(monkeypatch, adapter)

    cert_sync_worker._sync_node(db, node)

    assert adapter.calls["get_profile_files"] == 2
    config = db.query(VpnConfig).filter(VpnConfig.client_name == "client000").one()
    assert config.cert_expires_at == known.replace(tzinfo=None)


def test_fallback_per_node_is_capped(db, monkeypatch):
    node = _node(db)
    _configs(db, node, 25)
    adapter = _Adapter(expire_map={})
    _wire(monkeypatch, adapter)

    cert_sync_worker._sync_node(db, node)

    assert adapter.calls["get_profile_files"] == cert_sync_worker.MAX_EXPIRY_FALLBACKS_PER_NODE
    assert adapter.calls["get_profile_files"] < 25


def test_each_node_is_committed_on_its_own(db, monkeypatch):
    first = _node(db, "node-1")
    second = _node(db, "node-2")
    _configs(db, first, 1, prefix="a")
    _configs(db, second, 1, prefix="b")
    adapter = _Adapter(
        expire_map={
            "a000": datetime.now(timezone.utc),
            "b000": datetime.now(timezone.utc) + timedelta(days=10),
        }
    )
    _wire(monkeypatch, adapter)
    commits: list[int] = []
    original_commit = db.commit

    def counting_commit() -> None:
        commits.append(1)
        original_commit()

    monkeypatch.setattr(db, "commit", counting_commit)
    monkeypatch.setattr(cert_sync_worker, "is_vpn_node", lambda _node: True)

    updated = cert_sync_worker.sync_cert_expiry(db)

    assert updated == 2
    assert len(commits) >= 2


def test_node_network_call_runs_outside_a_db_transaction(db, monkeypatch):
    node = _node(db)
    _configs(db, node, 2)
    adapter = _Adapter(expire_map={"client000": datetime.now(timezone.utc)})
    _wire(monkeypatch, adapter)
    in_transaction: list[bool] = []
    original = adapter.get_openvpn_cert_expiry_map

    def spy() -> dict[str, datetime]:
        in_transaction.append(db.in_transaction())
        return original()

    adapter.get_openvpn_cert_expiry_map = spy

    cert_sync_worker._sync_node(db, node)

    assert in_transaction == [False]


def test_busy_node_is_skipped_without_touching_the_db(db, monkeypatch):
    node = _node(db)
    _configs(db, node, 1)
    _wire(monkeypatch, MagicMock())

    from app.services.node_http_gate import NodeHttpBusy

    monkeypatch.setattr(
        cert_sync_worker,
        "_sync_node",
        MagicMock(side_effect=NodeHttpBusy("busy")),
    )
    monkeypatch.setattr(cert_sync_worker, "is_vpn_node", lambda _node: True)

    assert cert_sync_worker.sync_cert_expiry(db) == 0
