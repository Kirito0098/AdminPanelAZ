"""Transport preflight probes a node over its current transport before switching."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Node, NodeStatus
from app.services import node_transport_preflight as pf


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


def test_preflight_mtls_to_http_probes_over_mtls(db, monkeypatch):
    node = Node(
        name="vpn",
        host="10.0.0.5",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        transport="mtls",
        mtls_enabled=True,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    calls: list[bool] = []

    def fake_probe(_node, *, api_key, mtls):
        calls.append(mtls)
        return True, "online", None

    monkeypatch.setattr(pf, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr(pf, "_probe_direct", fake_probe)
    result = pf.preflight_transport_switch(
        db, node, SimpleNamespace(transport="http", model_dump=lambda **_: {})
    )
    assert result.ok is True
    assert calls == [True]


def _update(transport, **fields):
    from app.schemas import NodeTransportUpdate

    return NodeTransportUpdate(transport=transport, **fields)


def _agent_on(monkeypatch, *, mtls: bool, calls: list[bool]):
    def probe(_node, *, api_key, mtls: bool, _works=mtls):
        calls.append(mtls)
        return (True, "online", None) if mtls is _works else (False, "offline", "no answer")

    monkeypatch.setattr(pf, "get_api_key_plain", lambda _node: "key")
    monkeypatch.setattr(pf, "_probe_direct", probe)


def _node(db, transport):
    node = Node(
        name="vpn", host="10.0.0.5", port=9100, api_key_hash="h", api_key_encrypted="e", is_local=False,
        transport=transport, mtls_enabled=transport == "mtls", node_metadata="{}",
    )
    db.add(node)
    db.commit()
    return node


def test_broken_mtls_returns_to_http_only_after_consent(db, monkeypatch):
    node = _node(db, "mtls")
    calls: list[bool] = []
    _agent_on(monkeypatch, mtls=False, calls=calls)

    refused = pf.preflight_transport_switch(db, node, _update("http"))
    assert (refused.ok, refused.requires_http_confirmation) == (False, True)
    assert calls == [True]  # the key was not sent over HTTP

    agreed = pf.preflight_transport_switch(db, node, _update("http", confirm_plain_http=True))
    assert (agreed.ok, agreed.agent_already_switched) == (True, True)


def test_agent_already_on_mtls_can_be_picked_up(db, monkeypatch, tmp_path):
    node = _node(db, "http")
    _agent_on(monkeypatch, mtls=True, calls=[])
    cert = tmp_path / "agent.crt"
    monkeypatch.setattr(pf, "agent_cert_path_for_node", lambda _node_id: cert)
    assert pf.preflight_transport_switch(db, node, _update("mtls")).ok is False
    cert.write_text("cert", encoding="utf-8")
    result = pf.preflight_transport_switch(db, node, _update("mtls"))
    assert (result.ok, result.agent_already_switched) == (True, True)
