"""HA-20: контракт активного узла на панельной поверхности — 409 и отказ активации реплики.

Mini App-поверхность пинит ``test_tg_mini_expected_node.py``; здесь тот же контракт проверяется
для админских маршрутов панели (``require_admin``): запись с устаревшим ``X-Expected-Node-Id``
получает 409 ``active_node_changed``, а ``POST /nodes/{id}/activate`` для HA-реплики — 403.
"""

from __future__ import annotations

import asyncio
import json
import queue

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import (
    create_tg_mini_token,
    create_user_access_token,
    get_current_user,
    require_admin,
    tg_mini_token_allowed,
)
from app.database import Base, get_db
from app.models import Node, NodeStatus, NodeSyncGroup, SyncStatus, User, UserActionLog, UserRole
from app.routers import client_access, edit_files, session
from app.routers import nodes as nodes_router_module
from app.services.action_log import log_action
from app.services.app_setting_store import _set_setting
from app.services.background_tasks import _submit_in_current_context
from app.services.file_editor import EDITABLE_FILES
from app.services import node_manager
from app.services.node_manager import ACTIVE_NODE_KEY, get_active_node, get_active_node_id
from app.services.expected_node import ExpectedNodeMiddleware
from app.services.stream_ticket import redeem_stream_ticket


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
def admin(db):
    user = User(
        username="admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _make_node(db: Session, name: str, host: str) -> Node:
    node = Node(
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
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@pytest.fixture()
def nodes(db):
    primary = _make_node(db, "Основной", "127.0.0.2")
    replica = _make_node(db, "Реплика", "127.0.0.3")
    db.add(
        NodeSyncGroup(
            name="ha",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=json.dumps([replica.id]),
            sync_mode="auto",
            sync_status=SyncStatus.synced,
        )
    )
    db.commit()
    _set_setting(db, ACTIVE_NODE_KEY, str(primary.id), commit=True)
    return primary, replica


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
    monkeypatch.setattr(client_access, "get_active_adapter", lambda _db: object())
    monkeypatch.setattr(client_access, "log_action", lambda *_a, **_k: None)
    monkeypatch.setattr(client_access, "_notify_client_ban", lambda *_a, **_k: None)
    monkeypatch.setattr(client_access, "_replicate_policy_after_success", lambda *_a, **_k: None)
    return calls


@pytest.fixture()
def client(db, admin, monkeypatch):
    monkeypatch.setattr(nodes_router_module, "_require_nodes_module", lambda _db: None)
    monkeypatch.setattr(nodes_router_module, "check_node_health", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(nodes_router_module, "update_node_from_health", lambda *_a, **_k: None)
    monkeypatch.setattr(nodes_router_module, "log_action", lambda *_a, **_k: None)

    app = FastAPI()
    app.add_middleware(ExpectedNodeMiddleware)
    app.include_router(client_access.router, prefix="/api")
    app.include_router(nodes_router_module.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def test_panel_write_with_stale_expected_node_gets_409(client, nodes, blocked_calls):
    primary, replica = nodes

    resp = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers={"X-Expected-Node-Id": str(replica.id)},
    )

    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["code"] == "active_node_changed"
    assert detail["active_node_id"] == primary.id
    assert blocked_calls == []


def test_panel_write_for_the_shown_node_goes_through(client, nodes, blocked_calls):
    primary, _ = nodes

    resp = client.post(
        "/api/client-access/openvpn/temp-block",
        json={"client_name": "ivan", "days": 3},
        headers={"X-Expected-Node-Id": str(primary.id)},
    )

    assert resp.status_code == 200
    assert blocked_calls == [("ivan", 3)]


def test_panel_activation_of_replica_is_refused(client, nodes):
    _, replica = nodes

    resp = client.post(f"/api/nodes/{replica.id}/activate")

    assert resp.status_code == 403


def test_panel_activation_of_primary_switches_active_node(client, nodes):
    primary, _ = nodes

    resp = client.post(f"/api/nodes/{primary.id}/activate")

    assert resp.status_code == 200
    assert resp.json()["node"]["id"] == primary.id


def test_read_for_another_node_is_refused_but_the_active_node_is_told(client, nodes, db, admin, monkeypatch):
    primary, replica = nodes
    adapter = type("Adapter", (), {"read_config_file": lambda _self, _name: "list of primary"})()
    monkeypatch.setattr(edit_files, "get_active_adapter", lambda session: (get_active_node(session), adapter)[1])
    client.app.include_router(edit_files.router, prefix="/api")
    client.app.dependency_overrides[get_current_user] = lambda: admin
    key = next(iter(EDITABLE_FILES))
    shown = {"X-Expected-Node-Id": str(primary.id)}
    other = {"X-Expected-Node-Id": str(replica.id)}

    assert client.get(f"/api/edit-files/{key}", headers=shown).json()["content"] == "list of primary"
    refused = client.get(f"/api/edit-files/{key}", headers=other)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "active_node_changed"
    # A tab learns about the switch from this request, so it must answer.
    active = client.get("/api/nodes/active", headers=other)
    assert active.status_code == 200, active.text
    assert active.json()["node"]["id"] == primary.id


@pytest.fixture()
def second_node(db, nodes):
    return _make_node(db, "Второй", "127.0.0.4")


@pytest.fixture()
def auth_client(db):
    """Real tokens, no auth overrides: the server itself decides whose node choice counts."""
    app = FastAPI()
    app.add_middleware(ExpectedNodeMiddleware)
    app.dependency_overrides[get_db] = lambda: db

    @app.get("/node")
    @tg_mini_token_allowed
    def shown_node(_: User = Depends(get_current_user), session: Session = Depends(get_db)):
        return {"id": get_active_node(session).id}

    return TestClient(app)


def _ask_node(client, token, node_id, **headers):
    return client.get(
        "/node", headers={"Authorization": f"Bearer {token}", "X-Work-Node-Id": str(node_id), **headers}
    )


def test_admin_works_with_the_node_named_in_the_request(auth_client, db, admin, nodes, second_node):
    token = create_user_access_token(admin)
    primary, _ = nodes

    assert _ask_node(auth_client, token, second_node.id).json() == {"id": second_node.id}
    assert _ask_node(auth_client, token, primary.id).json() == {"id": primary.id}
    # Another tab's stale expectation does not matter once the node is named explicitly.
    both = _ask_node(auth_client, token, second_node.id, **{"X-Expected-Node-Id": str(primary.id)})
    assert both.json() == {"id": second_node.id}
    assert get_active_node_id(db) == primary.id


@pytest.mark.parametrize(
    ("touches_node", "header", "expected"),
    [
        (True, True, "file=a; Узел: Второй"),
        (True, False, "file=a"),
        # Panel-wide actions do not depend on the node open in the tab.
        (False, True, "file=a"),
    ],
)
def test_action_log_names_the_node_the_admin_worked_with(
    auth_client, db, admin, nodes, second_node, touches_node, header, expected
):
    @auth_client.app.post("/act")
    def act(user: User = Depends(require_admin), session: Session = Depends(get_db)):
        if touches_node:
            get_active_node(session)
        log_action(session, action="edit_file_save", username=user.username, details="file=a")

    headers = {"Authorization": f"Bearer {create_user_access_token(admin)}"}
    if header:
        headers["X-Work-Node-Id"] = str(second_node.id)
    assert auth_client.post("/act", headers=headers).status_code == 200
    assert db.query(UserActionLog).one().details == expected


def test_work_node_of_a_regular_user_is_ignored(auth_client, db, admin, nodes, second_node):
    admin.role = UserRole.user
    db.commit()

    assert _ask_node(auth_client, create_user_access_token(admin), second_node.id).json() == {"id": nodes[0].id}


def test_work_node_with_a_mini_app_token_is_ignored(auth_client, db, admin, nodes, second_node):
    admin.telegram_id = "555"
    db.commit()

    assert _ask_node(auth_client, create_tg_mini_token("admin", "555"), second_node.id).json() == {"id": nodes[0].id}


@pytest.mark.parametrize("target", ["replica", "proxy", "local_disabled", "missing"])
def test_unusable_work_node_is_refused(auth_client, db, admin, nodes, second_node, monkeypatch, target):
    node_id = second_node.id
    if target == "replica":
        node_id = nodes[1].id
    elif target == "proxy":
        second_node.node_kind = "proxy"
    elif target == "local_disabled":
        second_node.is_local = True
        monkeypatch.setattr(node_manager.settings, "local_antizapret_enabled", False)
    else:
        node_id = 9999
    db.commit()

    resp = _ask_node(auth_client, create_user_access_token(admin), node_id)

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "work_node_unavailable"
    assert get_active_node_id(db) == nodes[0].id


@pytest.fixture()
def stream_node(auth_client, db):
    """Opens a stream the way the panel does and returns the node it reads."""
    auth_client.app.include_router(session.router, prefix="/api")

    @auth_client.app.get("/stream")
    def stream(ticket: str):
        assert redeem_stream_ticket(db, ticket, "monitoring") is not None

        async def events():
            yield str(await asyncio.to_thread(lambda: get_active_node(db).id))

        return StreamingResponse(events())

    return lambda ticket, **headers: int(auth_client.get("/stream", params={"ticket": ticket}, headers=headers).text)


@pytest.mark.parametrize("chosen", [True, False])
def test_stream_follows_the_node_its_ticket_was_issued_for(
    auth_client, stream_node, admin, nodes, second_node, chosen
):
    headers = {"Authorization": f"Bearer {create_user_access_token(admin)}"}
    if chosen:
        headers["X-Work-Node-Id"] = str(second_node.id)
    issued = auth_client.post("/api/stream-ticket", json={"stream": "monitoring"}, headers=headers)
    assert issued.status_code == 200, issued.text

    # Only the ticket names the node: the open stream request itself carries no identity.
    seen = stream_node(issued.json()["ticket"], **{"X-Work-Node-Id": str(second_node.id)})

    assert seen == (second_node.id if chosen else nodes[0].id)


def test_stream_ticket_of_a_demoted_admin_does_not_choose_the_node(
    auth_client, stream_node, db, admin, nodes, second_node
):
    headers = {"Authorization": f"Bearer {create_user_access_token(admin)}", "X-Work-Node-Id": str(second_node.id)}
    ticket = auth_client.post("/api/stream-ticket", json={"stream": "monitoring"}, headers=headers).json()["ticket"]
    admin.role = UserRole.user
    db.commit()

    assert stream_node(ticket) == nodes[0].id


def test_background_task_stays_on_the_node_it_was_started_from(auth_client, db, admin, nodes, second_node):
    seen: queue.Queue = queue.Queue()
    release = queue.Queue()

    def task():
        release.get(timeout=5)
        seen.put(get_active_node(db).id)

    @auth_client.app.post("/task")
    def start(_: User = Depends(require_admin)):
        _submit_in_current_context(task)

    headers = {"Authorization": f"Bearer {create_user_access_token(admin)}", "X-Work-Node-Id": str(nodes[0].id)}
    assert auth_client.post("/task", headers=headers).status_code == 200
    _set_setting(db, ACTIVE_NODE_KEY, str(second_node.id), commit=True)
    release.put(None)

    assert seen.get(timeout=5) == nodes[0].id


@pytest.fixture()
def nodes_api(auth_client, admin, monkeypatch):
    """Calls /api/nodes as ``admin``, optionally working with a chosen node."""
    monkeypatch.setattr(nodes_router_module, "_require_nodes_module", lambda _db: None)
    monkeypatch.setattr(nodes_router_module, "check_node_health", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(nodes_router_module, "update_node_from_health", lambda *_a, **_k: None)
    monkeypatch.setattr(nodes_router_module, "sync_local_node", lambda _db: None)
    monkeypatch.setattr(nodes_router_module, "remove_agent_cert_for_node", lambda _id: None)
    monkeypatch.setattr(nodes_router_module, "log_action", lambda *_a, **_k: None)
    auth_client.app.include_router(nodes_router_module.router, prefix="/api")

    def call(method, path, work_node_id=None):
        headers = {"Authorization": f"Bearer {create_user_access_token(admin)}"}
        if work_node_id is not None:
            headers["X-Work-Node-Id"] = str(work_node_id)
        return auth_client.request(method, f"/api/nodes{path}", headers=headers)

    return call


def test_active_answer_names_the_shown_and_the_main_node(nodes_api, db, nodes, second_node):
    primary, _ = nodes

    chosen = nodes_api("GET", "/active", second_node.id).json()
    assert (chosen["node"]["id"], chosen["default_node_id"]) == (second_node.id, primary.id)

    activated = nodes_api("POST", f"/{second_node.id}/activate", primary.id).json()
    assert (activated["node"]["id"], activated["default_node_id"]) == (second_node.id, second_node.id)

    # Making another node the main one does not move the admin's own tab.
    after = nodes_api("GET", "/active", primary.id).json()
    assert (after["node"]["id"], after["default_node_id"]) == (primary.id, second_node.id)


def test_main_node_is_named_even_when_it_was_never_stored(nodes_api, db, nodes, second_node):
    _set_setting(db, ACTIVE_NODE_KEY, "", commit=True)

    answer = nodes_api("GET", "/active", second_node.id).json()

    assert answer["default_node_id"] == nodes[0].id


def test_main_node_is_not_told_to_a_regular_user(nodes_api, db, admin, nodes):
    admin.role = UserRole.user
    db.commit()

    answer = nodes_api("GET", "/active")

    assert answer.status_code == 200, answer.text
    assert answer.json()["default_node_id"] is None


def test_deleting_the_chosen_node_keeps_the_main_one(nodes_api, db, nodes, second_node):
    deleted_id = second_node.id

    assert nodes_api("DELETE", f"/{deleted_id}", deleted_id).status_code == 200

    assert get_active_node_id(db) == nodes[0].id
    stale = nodes_api("GET", "/active", deleted_id)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "work_node_unavailable"
