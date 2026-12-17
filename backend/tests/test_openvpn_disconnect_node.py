from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, NodeStatus, User, UserRole
from app.routers import client_access as access_router


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add_all(
        [
            Node(id=1, name="node-a", host="h1", is_local=True, status=NodeStatus.online),
            Node(id=2, name="node-b", host="h2", is_local=False, status=NodeStatus.online),
            User(id=1, username="admin", password_hash="x", role=UserRole.admin, is_active=True),
        ]
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _admin(db):
    return db.get(User, 1)


def _request():
    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))


def _patch_disconnect(monkeypatch, calls: dict):
    monkeypatch.setattr(access_router, "log_action", lambda *_a, **_k: None)

    def fake_apply(_db, node, client_name, *, cooldown_seconds=0):
        calls.update(node_id=node.id, client_name=client_name, cooldown_seconds=cooldown_seconds)
        return {"success": True, "profile": "antizapret-udp"}

    monkeypatch.setattr(access_router, "apply_openvpn_disconnect_on_node", fake_apply)
    monkeypatch.setattr(
        access_router,
        "maybe_replicate_openvpn_disconnect",
        lambda _db, **kw: calls.update(replicate_node_id=kw["node_id"]),
    )


def test_disconnect_uses_requested_node_instead_of_active(db, monkeypatch):
    nodes = {node.id: node for node in db.query(Node).all()}
    calls: dict = {}
    _patch_disconnect(monkeypatch, calls)
    monkeypatch.setattr(
        access_router,
        "get_active_node",
        lambda _db: pytest.fail("requested node must not fall back to the active node"),
    )

    result = access_router.openvpn_disconnect(
        access_router.OpenVpnDisconnectRequest(client_name="bob", node_id=2),
        _request(),
        db=db,
        user=_admin(db),
    )

    assert result["success"] is True
    assert calls == {
        "node_id": 2,
        "client_name": "bob",
        "cooldown_seconds": access_router.DISCONNECT_COOLDOWN_SECONDS,
        "replicate_node_id": 2,
    }
    assert nodes[2].name == "node-b"


def test_disconnect_without_node_id_keeps_active_node(db, monkeypatch):
    active = db.get(Node, 1)
    calls: dict = {}
    _patch_disconnect(monkeypatch, calls)
    monkeypatch.setattr(access_router, "get_active_node", lambda _db: active)

    access_router.openvpn_disconnect(
        access_router.OpenVpnDisconnectRequest(client_name="bob"),
        _request(),
        db=db,
        user=_admin(db),
    )

    assert calls["node_id"] == 1


def test_disconnect_rejects_unknown_node(db, monkeypatch):
    calls: dict = {}
    _patch_disconnect(monkeypatch, calls)

    with pytest.raises(HTTPException) as excinfo:
        access_router.openvpn_disconnect(
            access_router.OpenVpnDisconnectRequest(client_name="bob", node_id=999),
            _request(),
            db=db,
            user=_admin(db),
        )

    assert excinfo.value.status_code == 404
    assert excinfo.value.detail == "Узел не найден"
    assert calls == {}
