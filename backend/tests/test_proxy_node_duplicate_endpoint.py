"""Fider #55: one proxy_agent endpoint (host:port) belongs to exactly one proxy node card."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.schemas import NodeCreate, NodeUpdate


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


@pytest.fixture()
def router(monkeypatch):
    from app.routers import nodes as nodes_router

    monkeypatch.setattr(nodes_router, "is_proxy_nodes_enabled", lambda _db: True)
    monkeypatch.setattr(nodes_router, "validate_node_host", lambda host: host.strip())
    monkeypatch.setattr(nodes_router, "store_api_key", lambda key: ("hash", "enc"))
    monkeypatch.setattr(nodes_router, "check_node_health", lambda *a, **k: {"status": "online"})
    monkeypatch.setattr(nodes_router, "update_node_from_health", lambda *a, **k: None)
    monkeypatch.setattr(nodes_router.settings, "audit_log_enabled", False)
    return nodes_router


ADMIN = SimpleNamespace(id=1, username="admin")


def _add(db, *, name: str, host: str, port: int = 9101, kind: str = "proxy") -> Node:
    node = Node(
        name=name,
        host=host,
        port=port,
        api_key_hash="hash",
        api_key_encrypted="enc",
        is_local=False,
        node_kind=kind,
        status=NodeStatus.unknown,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _create(router, db, *, host: str, port: int | None = None, kind: str = "proxy", name: str = "p2"):
    payload = NodeCreate(name=name, host=host, port=port, api_key="secret-key-1", node_kind=kind)
    return router.create_node(payload, MagicMock(), admin=ADMIN, db=db)


@pytest.mark.parametrize(
    "dup_host",
    ["proxy.example.com", "PROXY.Example.COM", "proxy.example.com.", "  proxy.example.com  "],
)
def test_create_rejects_same_proxy_endpoint(db, router, dup_host):
    _add(db, name="p1", host="proxy.example.com")

    with pytest.raises(HTTPException) as exc:
        _create(router, db, host=dup_host)

    assert exc.value.status_code == 409
    assert "p1" in exc.value.detail
    assert "управляется одной карточкой" in exc.value.detail
    assert db.query(Node).count() == 1


def test_create_rejects_ipv6_bracket_variant(db, router):
    _add(db, name="p1", host="2001:db8::1")

    with pytest.raises(HTTPException) as exc:
        _create(router, db, host="[2001:DB8::1]")

    assert exc.value.status_code == 409


def test_create_allows_other_port_or_host_or_vpn_kind(db, router):
    _add(db, name="p1", host="proxy.example.com", port=9101)
    _add(db, name="vpn1", host="vpn.example.com", port=9100, kind="vpn")

    assert _create(router, db, host="proxy.example.com", port=9201, name="p-port").id
    assert _create(router, db, host="other.example.com", name="p-host").id
    assert _create(router, db, host="proxy.example.com", port=9100, kind="vpn", name="v-same-host").id


def test_update_host_to_existing_proxy_endpoint_is_rejected(db, router):
    _add(db, name="p1", host="proxy.example.com")
    p2 = _add(db, name="p2", host="proxy2.example.com")

    with pytest.raises(HTTPException) as exc:
        router.update_node(p2.id, NodeUpdate(host="Proxy.Example.Com."), MagicMock(), admin=ADMIN, db=db)

    assert exc.value.status_code == 409
    db.refresh(p2)
    assert p2.host == "proxy2.example.com"


def test_update_port_to_existing_proxy_endpoint_is_rejected(db, router):
    _add(db, name="p1", host="proxy.example.com", port=9101)
    p2 = _add(db, name="p2", host="proxy.example.com", port=9201)

    with pytest.raises(HTTPException) as exc:
        router.update_node(p2.id, NodeUpdate(port=9101), MagicMock(), admin=ADMIN, db=db)

    assert exc.value.status_code == 409


def test_legacy_duplicates_keep_working_and_are_flagged(db, router):
    p1 = _add(db, name="p1", host="proxy.example.com")
    p2 = _add(db, name="p2", host="PROXY.example.com.")
    solo = _add(db, name="solo", host="solo.example.com")

    renamed = router.update_node(p2.id, NodeUpdate(name="p2-renamed"), MagicMock(), admin=ADMIN, db=db)
    assert renamed.name == "p2-renamed"
    same = router.update_node(
        p2.id, NodeUpdate(host="PROXY.example.com.", port=9101), MagicMock(), admin=ADMIN, db=db
    )
    assert same.id == p2.id

    assert router.get_node(p1.id, _=ADMIN, db=db).duplicate_proxy_endpoint is True
    assert router.get_node(p2.id, _=ADMIN, db=db).duplicate_proxy_endpoint is True
    assert router.get_node(solo.id, _=ADMIN, db=db).duplicate_proxy_endpoint is False
