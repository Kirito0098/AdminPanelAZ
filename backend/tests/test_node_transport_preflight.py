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
