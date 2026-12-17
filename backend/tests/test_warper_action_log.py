"""AZ-WARP: мутирующие ручки пишут журнал действий без секретов (WP-03)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import UserActionLog
from app.routers import warper as warper_router

NODE = SimpleNamespace(id=7, name="Германия", host="10.0.0.7")
ADMIN = SimpleNamespace(id=42, username="audit-admin")

WARPER_MUTATIONS = [
    ("post", "/api/warper/toggle", {"json": {}}),
    ("post", "/api/warper/domains", {"json": {"domain": "example.com"}}),
    ("post", "/api/warper/domains/lists/gemini", {"json": {"enable": True}}),
    ("put", "/api/warper/domains/text", {"json": {"text": "example.com\n"}}),
    ("delete", "/api/warper/domains/example.com", {}),
    ("post", "/api/warper/ip-ranges", {"json": {"cidr": "10.224.0.0/24"}}),
    ("put", "/api/warper/ip-ranges/text", {"json": {"text": "10.224.0.0/24\n"}}),
    ("delete", "/api/warper/ip-ranges/10.224.0.0%2F24", {}),
    ("post", "/api/warper/ip-ranges/mode", {"json": {"mode": "all_vpn"}}),
    ("post", "/api/warper/ip-ranges/export", {"json": {"enable": True}}),
    ("post", "/api/warper/settings/mode/warp", {"json": {"key_source": "system"}}),
    ("post", "/api/warper/settings/mode/slave", {"json": {"link": "ss://x@host.example:8388"}}),
    ("post", "/api/warper/settings/mode/wg", {"json": {"config_path": "/root/a.conf"}}),
    ("post", "/api/warper/settings/mode/vless", {"json": {"link": "vless://u@h:443"}}),
    ("post", "/api/warper/settings/mode/hy2", {"json": {"link": "hy2://u@h:443"}}),
    (
        "post",
        "/api/warper/settings/mode/openvpn",
        {"json": {"config_path": "/root/a.ovpn"}},
    ),
    ("post", "/api/warper/settings/ovpn/forget", {"json": {"config_path": "/root/a.ovpn"}}),
    ("put", "/api/warper/settings/autopatch", {"json": {"enable": True}}),
    ("post", "/api/warper/resync", {}),
    ("post", "/api/warper/kresd/restart", {}),
    ("post", "/api/warper/domains/update-lists", {}),
    ("put", "/api/warper/resolve", {"json": {"enable": True}}),
    ("post", "/api/warper/resolve/sync", {}),
    ("post", "/api/warper/resolve/clean", {"json": {"domain": None}}),
    ("post", "/api/warper/ip-routes/clear", {}),
    ("put", "/api/warper/settings/fullvpn", {"json": {"enable": True}}),
    ("put", "/api/warper/settings/subnet", {"json": {"subnet": "10.224.0.0/16"}}),
    ("put", "/api/warper/settings/mtu", {"json": {"mtu": 1280}}),
    ("put", "/api/warper/settings/log-level", {"json": {"level": "info"}}),
    ("post", "/api/warper/singbox/restart", {}),
    ("post", "/api/warper/catalog/add", {"json": {"name": "foo"}}),
    ("post", "/api/warper/catalog/remove", {"json": {"name": "foo"}}),
    ("post", "/api/warper/catalog/update", {}),
    ("post", "/api/warper/catalog/refresh", {}),
]


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()

    class AnyResult:
        def __getattr__(self, _name):
            def _call(*_args, **_kwargs):
                return {"message": "ok", "success": True}

            return _call

    adapter = AnyResult()
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(warper_router, "get_active_node", lambda _db: NODE)
    monkeypatch.setattr(warper_router, "require_ha_primary_for_config_ops", lambda *_a, **_k: None)
    app = FastAPI()
    app.include_router(warper_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: ADMIN
    try:
        yield SimpleNamespace(client=TestClient(app), db=db, factory=factory)
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize(("method", "path", "kwargs"), WARPER_MUTATIONS)
def test_warper_mutation_writes_action_log(env, method, path, kwargs):
    response = getattr(env.client, method)(path, **kwargs)

    assert response.status_code == 200, response.text
    rows = env.db.query(UserActionLog).filter(UserActionLog.action.like("warper_%")).all()
    assert len(rows) == 1, [row.action for row in rows]
    row = rows[0]
    assert row.user_id == ADMIN.id
    assert row.username == ADMIN.username
    assert NODE.name in (row.details or "")
    assert str(NODE.id) in (row.details or "")


def test_warper_action_log_does_not_store_secrets(env):
    password = "super-secret-ovpn-password"
    slave_key = "super-secret-slave-key"
    vless_uuid = "11111111-2222-3333-4444-555555555555"

    env.client.post(
        "/api/warper/settings/mode/openvpn",
        json={"config_path": "/root/a.ovpn", "username": "user", "password": password},
    )
    env.client.post(
        "/api/warper/settings/mode/slave",
        json={"host": "donor.example", "port": 8388, "key": slave_key},
    )
    env.client.post(
        "/api/warper/settings/mode/vless",
        json={"link": f"vless://{vless_uuid}@host.example:443?security=reality"},
    )

    rows = env.db.query(UserActionLog).filter(UserActionLog.action.like("warper_%")).all()
    assert len(rows) == 3
    blob = " ".join(f"{row.action} {row.details or ''}" for row in rows)
    for secret in (password, slave_key, vless_uuid):
        assert secret not in blob
