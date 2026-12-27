"""Mini App: узловые записи подчиняются тому же контракту X-Expected-Node-Id, что и панель.

Регрессия telegram-03-F13: транспорт Mini App не передавал ожидаемый узел, поэтому
блокировка клиента, создание и удаление конфига уходили на узел, активный в этот момент,
а не на тот, который видит админ. Проверки на сервере уже стояли (get_active_node →
ensure_expected_node) и принимают токен Mini App через @tg_mini_token_allowed; тест
пинит 409 на чужой узел, успех на свой и прежнее поведение без заголовка (старый бандл).
"""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import create_tg_mini_token
from app.database import Base, get_db
from app.models import Node, NodeStatus, User, UserRole, VpnConfig, VpnType
from app.routers import client_access, configs as configs_router
from app.routers.tg_mini import nodes as tg_mini_nodes
from app.services.app_setting_store import _set_setting
from app.services.expected_node import ExpectedNodeMiddleware
from app.services.node_manager import ACTIVE_NODE_KEY, get_active_node


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def nodes(db):
    def make(name: str, host: str) -> Node:
        return Node(
            name=name,
            host=host,
            port=9100,
            api_key_hash="h",
            api_key_encrypted="e",
            status=NodeStatus.online,
            is_local=False,
            node_kind="vpn",
            node_metadata="{}",
        )

    shown = make("Показанный", "127.0.0.2")
    other = make("Другой", "127.0.0.3")
    db.add_all([shown, other])
    db.commit()
    db.refresh(shown)
    db.refresh(other)
    # Активен «другой» узел: Mini App, открытый на «показанном», шлёт его id и должен получить 409.
    _set_setting(db, ACTIVE_NODE_KEY, str(other.id), commit=True)
    return shown, other


@pytest.fixture()
def admin(db):
    user = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
        telegram_id="4242",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def config_on_other(db, admin, nodes):
    _, other = nodes
    config = VpnConfig(
        node_id=other.id,
        client_name="ivan",
        vpn_type=VpnType.openvpn,
        owner_id=admin.id,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


@pytest.fixture()
def blocked_calls(monkeypatch):
    calls: list[tuple[str, int]] = []

    class FakeAccessPolicyService:
        def __init__(self, *_args, **_kwargs):
            pass

        def openvpn_temp_block(self, client_name: str, days: int, actor: str | None = None):
            calls.append((client_name, days))
            return {"client_name": client_name, "block_until": None}

    monkeypatch.setattr(client_access, "AccessPolicyService", FakeAccessPolicyService)
    monkeypatch.setattr(client_access, "require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(client_access, "get_active_adapter", lambda _db: object())
    monkeypatch.setattr(client_access, "log_action", lambda *_a, **_k: None)
    monkeypatch.setattr(client_access, "_notify_client_ban", lambda *_a, **_k: None)
    monkeypatch.setattr(client_access, "_replicate_policy_after_success", lambda *_a, **_k: None)
    return calls


@pytest.fixture()
def client(db, monkeypatch, blocked_calls):
    monkeypatch.setattr("app.services.config_management.require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr("app.services.config_management.deprovision_config", lambda *_a, **_k: None)
    monkeypatch.setattr("app.services.config_management.is_in_plan_config", lambda *_a, **_k: False)
    monkeypatch.setattr(tg_mini_nodes, "check_node_health", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(tg_mini_nodes, "update_node_from_health", lambda *_a, **_k: None)
    monkeypatch.setattr(tg_mini_nodes, "log_action", lambda *_a, **_k: None)

    app = FastAPI()
    app.add_middleware(ExpectedNodeMiddleware)
    app.include_router(client_access.router, prefix="/api")
    app.include_router(configs_router.router, prefix="/api")
    app.include_router(tg_mini_nodes.router, prefix="/api/tg-mini")

    @app.get("/probe")
    def probe_read(session: Session = Depends(get_db)):
        return {"node_id": get_active_node(session).id}

    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


@pytest.fixture()
def auth(admin):
    return {"Authorization": f"Bearer {create_tg_mini_token(admin.username, admin.telegram_id)}"}


def test_stale_node_write_is_rejected(client, nodes, blocked_calls, auth):
    shown, other = nodes

    resp = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers={**auth, "X-Expected-Node-Id": str(shown.id)},
    )

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "active_node_changed"
    assert detail["active_node_id"] == other.id
    assert detail["message"]
    assert blocked_calls == []


def test_write_to_the_shown_node_goes_through(client, nodes, blocked_calls, auth):
    _, other = nodes

    resp = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers={**auth, "X-Expected-Node-Id": str(other.id)},
    )

    assert resp.status_code == 200
    assert blocked_calls == [("ivan", 3)]


def test_write_without_header_keeps_older_bundles_working(client, nodes, blocked_calls, auth):
    resp = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers=auth,
    )

    assert resp.status_code == 200
    assert blocked_calls == [("ivan", 3)]


def test_deleting_a_config_of_another_node_is_rejected(client, nodes, config_on_other, auth):
    shown, _ = nodes

    resp = client.delete(
        f"/api/configs/{config_on_other.id}",
        headers={**auth, "X-Expected-Node-Id": str(shown.id)},
    )

    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "active_node_changed"


def test_deleting_a_config_of_the_shown_node_goes_through(client, nodes, config_on_other, auth):
    _, other = nodes

    resp = client.delete(
        f"/api/configs/{config_on_other.id}",
        headers={**auth, "X-Expected-Node-Id": str(other.id)},
    )

    assert resp.status_code == 200


def test_reads_are_never_gated_by_the_header(client, nodes, auth):
    _, other = nodes

    resp = client.get("/probe", headers={**auth, "X-Expected-Node-Id": str(nodes[0].id)})

    assert resp.status_code == 200
    assert resp.json() == {"node_id": other.id}


def test_stale_header_does_not_leak_into_the_next_request(client, nodes, blocked_calls, auth):
    shown, _ = nodes

    first = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers={**auth, "X-Expected-Node-Id": str(shown.id)},
    )
    second = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers=auth,
    )

    assert first.status_code == 409
    assert second.status_code == 200
    assert blocked_calls == [("ivan", 3)]


def test_activating_a_node_with_its_own_stale_header_goes_through(client, nodes, auth):
    shown, _ = nodes

    resp = client.post(
        f"/api/tg-mini/nodes/{shown.id}/activate",
        headers={**auth, "X-Expected-Node-Id": str(shown.id)},
    )

    assert resp.status_code == 200
    assert resp.json()["node"]["id"] == shown.id
