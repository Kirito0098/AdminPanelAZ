"""Stage 1 Task 11: Mini App ``/tg-mini/me/configs`` (все узлы владельца) + самосервис ``/me/plan-configs``.

Ожидаемый FAIL до реализации Task 11, PASS после.
"""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, status
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import create_user_access_token, get_tg_mini_user
from app.database import Base, get_db
from app.models import (
    BackgroundTask,
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    User,
    UserNodeAssignment,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.routers.tg_mini.configs import router as mini_configs_router
from app.routers.tg_mini.me_configs import router as me_configs_router
from app.routers import me as me_router
from app.services.access_policy import has_own_restriction
from app.services.admin_notify import admin_notify_service
from app.services.node_manager import set_active_node_id
from app.services.user_provisioning import plan_remove_index
from app.services.telegram_config_send import send_config_for_user


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def admin(db):
    user = User(
        username="admin", password_hash="x", role=UserRole.admin, is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def nodes(db):
    first = Node(
        name="Germany", host="127.0.0.1", port=9100, api_key_hash="h", api_key_encrypted="e",
        status=NodeStatus.online, is_local=True, node_kind="vpn", node_metadata="{}",
    )
    second = Node(
        name="USA", host="127.0.0.2", port=9100, api_key_hash="h", api_key_encrypted="e",
        status=NodeStatus.online, is_local=True, node_kind="vpn", node_metadata="{}",
    )
    db.add_all([first, second])
    db.commit()
    db.refresh(first)
    db.refresh(second)
    return first, second


def _headers(db, user):
    return {"Authorization": f"Bearer {create_user_access_token(user)}"}


def _me_user(db, username="ivan", indexes=None, can_manage=False, can_create=True, telegram_id="111",
             plan=True):
    user = User(
        username=username,
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=True,
        client_base_name=username if plan else None,
        plan_config_indexes=json.dumps(indexes or [1]) if plan else None,
        desired_protocols=json.dumps(["wireguard"]) if plan else None,
        can_manage_configs=can_manage,
        can_create_configs=can_create,
        telegram_id=telegram_id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _config(db, user, node, client_name, vpn_type=VpnType.wireguard, shadow=False):
    config = VpnConfig(
        node_id=node.id,
        client_name=client_name,
        vpn_type=vpn_type,
        owner_id=user.id,
        ha_primary_config_id=999 if shadow else None,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


# --- tg-mini /me/configs client (auth через get_tg_mini_user, как у остальных tg_mini эндпоинтов) ---

@pytest.fixture()
def tg_client(db):
    def _get_db():
        try:
            yield db
        finally:
            pass

    app = FastAPI()
    app.include_router(mini_configs_router, prefix="/api/tg-mini")
    app.include_router(me_configs_router, prefix="/api/tg-mini")
    app.dependency_overrides[get_db] = _get_db
    return TestClient(app)


# --- /me/plan-configs client (обычный panel JWT + provisioning моки, как в test_user_provisioning_api) ---

@pytest.fixture()
def me_client(db, monkeypatch, nodes):
    TestSessionLocal = sessionmaker(bind=db.bind)
    monkeypatch.setattr("app.services.background_tasks.SessionLocal", lambda: TestSessionLocal())
    monkeypatch.setattr("app.services.user_provisioning.SessionLocal", lambda: TestSessionLocal())

    def sync_submit(fn, *args, **kwargs):
        return fn(*args, **kwargs)

    monkeypatch.setattr("app.services.user_provisioning._submit_in_current_context", sync_submit)

    class Features:
        def is_enabled(self, key):
            return True

    monkeypatch.setattr("app.services.user_provisioning.get_feature_service", lambda: Features())
    monkeypatch.setattr("app.routers.me.get_feature_service", lambda: Features())
    monkeypatch.setattr(admin_notify_service, "send", lambda *a, **k: None)

    app = FastAPI()
    app.include_router(me_router.router, prefix="/api")

    def _get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = _get_db
    return TestClient(app)


# --- Task 11.1: me/configs списка по всем узлам, тени скрыты ---

def test_me_configs_lists_both_nodes(tg_client, db, nodes):
    ivan = _me_user(db, telegram_id="111")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    # Одно имя на двух узлах → группа содержит оба node_id.
    _config(db, ivan, nodes[0], "ivan")
    _config(db, ivan, nodes[1], "ivan")
    _config(db, ivan, nodes[1], "shadow", shadow=True)  # HA-тень — скрыть из списка

    response = tg_client.get("/api/tg-mini/me/configs")
    assert response.status_code == status.HTTP_200_OK, response.text
    body = response.json()
    names = {item["name"] for item in body["configs"]}
    assert names == {"ivan"}, body

    ivan_entry = next(item for item in body["configs"] if item["name"] == "ivan")
    assert {n["node_id"] for n in ivan_entry["nodes"]} == {nodes[0].id, nodes[1].id}, ivan_entry
    for node_entry in ivan_entry["nodes"]:
        assert set(node_entry) == {"node_id", "node_label", "vpn_type", "config_id"}, node_entry


def test_me_files_owner_mismatch_404(tg_client, db, nodes):
    ivan = _me_user(db, telegram_id="111")
    petr = _me_user(db, username="petr", telegram_id="222")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: petr

    config = _config(db, ivan, nodes[0], "ivan")
    response = tg_client.get(f"/api/tg-mini/me/configs/{config.id}/files")
    assert response.status_code == status.HTTP_404_NOT_FOUND, response.text
    assert response.json()["detail"] == "Конфигурация не найдена", response.text
    # Чужой конфиг не тронут.
    assert db.get(VpnConfig, config.id) is not None


def test_me_files_uses_config_node(tg_client, db, nodes, monkeypatch):
    ivan = _me_user(db, telegram_id="111")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan

    # Конфиг лежит на nodes[1]; активный узел не задан и не должен использоваться.
    config = _config(db, ivan, nodes[1], "ivan")
    calls: list[int] = []
    stub = SimpleNamespace(
        get_profile_files=lambda client_name, vpn_type: [
            {"path": "client.conf", "protocol": "wireguard", "variant": ""}
        ]
    )

    def fake_adapter(node):
        calls.append(node.id)
        return stub

    monkeypatch.setattr("app.routers.tg_mini.me_configs.get_adapter_for_node", fake_adapter)
    with patch(
        "app.routers.tg_mini.me_configs.resolve_effective_visible_vpn_profiles",
        return_value={"routes": ["vpn"], "protocols": ["wireguard"], "openvpn_groups": []},
    ):
        response = tg_client.get(f"/api/tg-mini/me/configs/{config.id}/files")

    assert response.status_code == status.HTTP_200_OK, response.text
    assert calls == [nodes[1].id], calls
    assert any(file_item["path"] == "client.conf" for file_item in response.json()["files"]), response.json()


# --- P3: сетевые вызовы к узлу без открытой SQLite-транзакции ---

def _no_files_stub(*, db, seen: list[bool]) -> SimpleNamespace:
    def _files(client_name, vpn_type):
        seen.append(db.in_transaction())
        return []

    return SimpleNamespace(get_profile_files=_files)


def test_me_files_closes_transaction_before_node_call(tg_client, db, nodes, monkeypatch):
    ivan = _me_user(db, telegram_id="111")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    config = _config(db, ivan, nodes[1], "ivan")
    seen: list[bool] = []

    monkeypatch.setattr(
        "app.routers.tg_mini.me_configs.get_adapter_for_node",
        lambda node: _no_files_stub(db=db, seen=seen),
    )
    with patch(
        "app.routers.tg_mini.me_configs.resolve_effective_visible_vpn_profiles",
        return_value={"routes": ["vpn"], "protocols": ["wireguard"], "openvpn_groups": []},
    ):
        tg_client.get(f"/api/tg-mini/me/configs/{config.id}/files")

    assert seen == [False], seen


def test_me_send_closes_transaction_before_node_call(tg_client, db, nodes, monkeypatch):
    ivan = _me_user(db, telegram_id="111")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    config = _config(db, ivan, nodes[1], "ivan")
    seen: list[bool] = []

    monkeypatch.setattr(
        "app.routers.tg_mini.me_configs.get_adapter_for_node",
        lambda node: _no_files_stub(db=db, seen=seen),
    )
    with patch(
        "app.routers.tg_mini.me_configs.resolve_effective_visible_vpn_profiles",
        return_value={"routes": ["vpn"], "protocols": ["wireguard"], "openvpn_groups": []},
    ):
        tg_client.post(f"/api/tg-mini/me/configs/{config.id}/send", json={"path": "client.conf"})

    assert seen == [False], seen


def test_admin_config_files_closes_transaction_before_node_call(tg_client, db, admin, nodes, monkeypatch):
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: admin
    config = _config(db, admin, nodes[0], "admin", vpn_type=VpnType.openvpn)
    seen: list[bool] = []

    monkeypatch.setattr(
        "app.routers.tg_mini.configs.get_active_adapter",
        lambda _db: _no_files_stub(db=db, seen=seen),
    )
    with patch(
        "app.routers.tg_mini.configs.resolve_effective_visible_vpn_profiles",
        return_value={"routes": ["vpn"], "protocols": ["openvpn"], "openvpn_groups": []},
    ):
        tg_client.get(f"/api/tg-mini/configs/{config.id}/files")

    assert seen == [False], seen


def test_me_send_reports_machine_readable_delivery(tg_client, db, nodes, monkeypatch):
    ivan = _me_user(db, telegram_id="111")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    config = _config(db, ivan, nodes[1], "ivan")
    stub = SimpleNamespace(
        get_profile_files=lambda client_name, vpn_type: [
            {"path": "client.conf", "protocol": "wireguard", "variant": ""}
        ]
    )
    monkeypatch.setattr("app.routers.tg_mini.me_configs.get_adapter_for_node", lambda node: stub)
    monkeypatch.setattr("app.routers.tg_mini._get_bot_token", lambda db: "token")
    outcomes = iter([(1, None), (1, "Второй файл не отправлен")])
    monkeypatch.setattr(
        "app.services.telegram_config_send.send_config_for_user",
        lambda *args, **kwargs: next(outcomes),
    )

    with patch(
        "app.routers.tg_mini.me_configs.resolve_effective_visible_vpn_profiles",
        return_value={"routes": ["vpn"], "protocols": ["wireguard"], "openvpn_groups": []},
    ):
        full = tg_client.post(f"/api/tg-mini/me/configs/{config.id}/send", json={"path": "client.conf"})
        partial = tg_client.post(f"/api/tg-mini/me/configs/{config.id}/send", json={"path": "client.conf"})

    assert full.status_code == status.HTTP_200_OK, full.text
    assert full.json()["sent"] is True, full.json()
    assert partial.status_code == status.HTTP_200_OK, partial.text
    assert partial.json() == {"message": "Второй файл не отправлен", "sent": False}, partial.json()


# --- Task 11.2: самосервис /me/plan-configs (квота D3) ---

def test_plan_configs_self_service_quota(me_client, db, nodes):
    from app.services.app_setting_store import _set_setting

    ivan = _me_user(db, indexes=[1], can_manage=True, can_create=True)

    # quota=1, план уже содержит имя 1 → исчерпано → 400.
    _set_setting(db, "user_config_quota_default", "1")
    db.commit()
    response = me_client.post("/api/me/plan-configs", headers=_headers(db, ivan))
    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.text
    assert "Достигнут лимит конфигураций" in response.json()["detail"], response.text

    # quota=2 →最低 свободный индекс 2, задача применения.
    _set_setting(db, "user_config_quota_default", "2")
    db.commit()
    ivan = db.query(User).filter_by(id=ivan.id).one()
    ivan.plan_config_indexes = json.dumps([1])
    db.commit()

    response = me_client.post("/api/me/plan-configs", headers=_headers(db, ivan))
    assert response.status_code in (status.HTTP_200_OK, status.HTTP_202_ACCEPTED), response.text
    body = response.json()
    assert body["index"] == 2, body
    assert "task_id" in body and body["task_id"], body

    ivan = db.query(User).filter_by(id=ivan.id).one()
    assert json.loads(ivan.plan_config_indexes) == [1, 2]


# --- Task 11.3: DELETE /me/plan-configs/{index} требует can_manage ---

def test_plan_configs_delete_requires_can_manage(me_client, db):
    ivan = _me_user(db, indexes=[1, 2], can_manage=False, can_create=True)
    response = me_client.delete("/api/me/plan-configs/2", headers=_headers(db, ivan))
    assert response.status_code == status.HTTP_403_FORBIDDEN, response.text

    ivan.can_manage_configs = True
    db.commit()

    # последнее имя плана удалить нельзя → 409 last_config_name
    ivan = db.query(User).filter_by(id=ivan.id).one()
    ivan.plan_config_indexes = json.dumps([1])
    db.commit()

    response = me_client.delete("/api/me/plan-configs/1", headers=_headers(db, ivan))
    assert response.status_code == status.HTTP_409_CONFLICT, response.text
    assert response.json()["detail"]["code"] == "last_config_name", response.text


def test_me_configs_exposes_plan_names_for_self_service_removal(tg_client, db):
    ivan = _me_user(db, telegram_id="111", indexes=[1, 2])
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    response = tg_client.get("/api/tg-mini/me/configs")
    assert response.status_code == status.HTTP_200_OK, response.text
    assert response.json()["plan_names"] == [
        {"index": 1, "name": "ivan"},
        {"index": 2, "name": "ivan-2"},
    ]


# --- управление своим конфигом на любом узле ---

def test_me_manage_works_on_the_config_node_and_only_for_the_owner(tg_client, db, nodes, monkeypatch):
    active, other = nodes
    set_active_node_id(db, active.id)
    db.commit()
    ivan = _me_user(db, can_manage=True, plan=False)
    stranger = _me_user(db, username="petr", can_manage=True, telegram_id="222", plan=False)
    readonly = _me_user(db, username="olga", can_manage=False, telegram_id="333", plan=False)
    config_id = _config(db, ivan, other, "ivan").id
    readonly_id = _config(db, readonly, other, "olga").id
    adapter = MagicMock()
    used_nodes: list[int] = []

    def fake_adapter(node):
        used_nodes.append(node.id)
        return adapter

    monkeypatch.setattr("app.services.config_provisioning.get_adapter_for_node", fake_adapter)
    monkeypatch.setattr("app.services.config_provisioning.reapply_wireguard_blocks", lambda *_a: None)
    monkeypatch.setattr(admin_notify_service, "send", lambda *a, **k: None)
    url = f"/api/tg-mini/me/configs/{config_id}"

    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: stranger
    assert tg_client.get(url).status_code == 404
    assert tg_client.patch(url, json={"description": "x"}).status_code == 404
    assert tg_client.delete(url).status_code == 404

    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: readonly
    own = f"/api/tg-mini/me/configs/{readonly_id}"
    assert tg_client.patch(own, json={"description": "x"}).status_code == 403
    assert tg_client.delete(own).status_code == 403

    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    assert tg_client.patch(url, json={"owner_id": stranger.id}).status_code == 403
    assert tg_client.patch(url, json={"description": "дом"}).json()["description"] == "дом"
    assert tg_client.get(url).json()["description"] == "дом"
    assert tg_client.delete(url).status_code == 200
    adapter.delete_wireguard_client.assert_called_once_with("ivan")
    assert used_nodes == [other.id]
    db.expire_all()
    assert db.get(VpnConfig, config_id) is None


def test_me_manage_refuses_plan_configs(tg_client, db, nodes):
    ivan = _me_user(db, can_manage=True)
    db.add(UserNodeAssignment(user_id=ivan.id, node_id=nodes[1].id))
    db.commit()
    config = _config(db, ivan, nodes[1], "ivan")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    url = f"/api/tg-mini/me/configs/{config.id}"

    assert tg_client.patch(url, json={"description": "x"}).status_code == 403
    assert tg_client.delete(url).status_code == 403


@pytest.mark.parametrize(
    ("task_type", "subject", "code"),
    [("user_provision", "own", 200), ("user_provision", "user:999", 404), ("panel_update", "own", 404)],
)
def test_me_task_status_is_limited_to_the_own_plan(tg_client, db, monkeypatch, task_type, subject, code):
    monkeypatch.setattr("app.services.background_tasks.SessionLocal", sessionmaker(bind=db.bind))
    ivan = _me_user(db)
    db.add(
        BackgroundTask(
            id="task-1",
            task_type=task_type,
            status="failed",
            subject_key=f"user:{ivan.id}" if subject == "own" else subject,
            error="узел 10.0.0.5: timeout",
        )
    )
    db.commit()
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan

    response = tg_client.get("/api/tg-mini/me/tasks/task-1")

    assert response.status_code == code
    assert "10.0.0.5" not in response.text
    if code == 200:
        assert response.json()["status"] == "failed"


def test_send_is_refused_while_downloads_are_disabled(tg_client, db, admin, nodes, monkeypatch):
    set_active_node_id(db, nodes[0].id)
    config = _config(db, admin, nodes[0], "ivan")
    features = SimpleNamespace(is_enabled=lambda key: key != "qr_downloads")
    monkeypatch.setattr("app.routers.tg_mini.configs.get_feature_service", lambda: features)
    monkeypatch.setattr("app.services.telegram_config_send.get_feature_service", lambda: features)
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: admin

    response = tg_client.post(f"/api/tg-mini/configs/{config.id}/send", json={"path": "client.conf"})

    assert response.status_code == 403
    # Бот и inline-режим идут мимо маршрута: запрет должен стоять и в самой отправке.
    sent, error = send_config_for_user(db, config, admin, bot_token="t", chat_id_override=1)
    assert sent == 0 and error


# --- ограничение, поставленное админом на отдельный конфиг, нельзя снять удалением ---

_FUTURE = datetime(2090, 1, 1)
_SOON = datetime.utcnow() + timedelta(days=30)


@pytest.mark.parametrize(
    ("policy", "owner_until", "code"),
    [
        ({"is_permanent_blocked": True, "block_reason": "manual_permanent"}, None, 403),
        ({"is_temp_blocked": True, "block_until": _FUTURE}, None, 403),
        ({"is_temp_blocked": True, "block_until": datetime(2020, 1, 1)}, None, 200),
        ({"traffic_limit_bytes": 1000}, None, 403),
        ({"expires_at": _SOON}, _FUTURE, 403),
        ({"expires_at": _SOON}, None, 403),
        # Технический срок конфига, созданного для админа и переданного абоненту.
        ({"expires_at": _SOON + timedelta(days=3650)}, None, 200),
        # Унаследованное от абонента новый конфиг получит снова — удалять можно.
        ({"expires_at": _FUTURE}, _FUTURE, 200),
        ({"is_permanent_blocked": True, "block_reason": "user_suspended"}, None, 200),
    ],
)
def test_owner_cannot_delete_a_config_the_admin_restricted(
    tg_client, db, nodes, monkeypatch, policy, owner_until, code
):
    ivan = _me_user(db, can_manage=True, plan=False)
    ivan.access_until = owner_until
    # Политики WireGuard хранятся по имени в нижнем регистре.
    config_id = _config(db, ivan, nodes[1], "Ivan").id
    db.add(WgAccessPolicy(node_id=nodes[1].id, client_name="ivan", **policy))
    db.commit()
    monkeypatch.setattr("app.services.config_provisioning.get_adapter_for_node", lambda _node: MagicMock())
    monkeypatch.setattr("app.services.config_provisioning.reapply_wireguard_blocks", lambda *_a: None)
    monkeypatch.setattr(admin_notify_service, "send", lambda *a, **k: None)
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan

    assert tg_client.delete(f"/api/tg-mini/me/configs/{config_id}").status_code == code
    assert (db.query(WgAccessPolicy).count() == 1) is (code == 403)


@pytest.mark.parametrize("owner_until", [None, datetime(2020, 1, 1)])
def test_plan_name_of_a_restricted_config_stays_in_the_plan(me_client, db, nodes, owner_until):
    ivan = _me_user(db, indexes=[1, 2], can_manage=True)
    ivan.access_until = owner_until
    db.add(UserNodeAssignment(user_id=ivan.id, node_id=nodes[1].id))
    _config(db, ivan, nodes[1], "ivan-2")
    db.add(WgAccessPolicy(node_id=nodes[1].id, client_name="ivan-2", traffic_limit_bytes=1000))
    db.commit()

    response = me_client.delete("/api/me/plan-configs/2?confirm_deletions=true", headers=_headers(db, ivan))

    assert response.status_code == 403, response.text
    db.expire_all()
    assert json.loads(db.get(User, ivan.id).plan_config_indexes) == [1, 2]


def test_certificate_term_is_not_an_admin_restriction(db, nodes):
    ivan = _me_user(db, plan=False)
    config = _config(db, ivan, nodes[1], "ivan", vpn_type=VpnType.openvpn)
    policy = OpenVpnAccessPolicy(node_id=nodes[1].id, client_name="ivan", access_until=_SOON)
    db.add(policy)
    config.cert_expires_at = _SOON
    db.commit()
    assert has_own_restriction(db, config) is False

    policy.access_until = _SOON - timedelta(days=1)
    db.commit()
    assert has_own_restriction(db, config) is True


def test_stale_replica_policy_does_not_keep_a_plan_name(db, nodes):
    ivan = _me_user(db, indexes=[1, 2], can_manage=True)
    _config(db, ivan, nodes[0], "ivan-2")
    _config(db, ivan, nodes[1], "ivan-2", shadow=True)
    db.add(WgAccessPolicy(node_id=nodes[1].id, client_name="ivan-2", expires_at=_SOON))
    db.commit()

    plan_remove_index(db, ivan, 2, confirm_deletions=True)

    assert json.loads(ivan.plan_config_indexes) == [1]


def test_subscriber_requests_require_current_owner_and_telegram_link(tg_client, db):
    from app.models import UserAccessRequest

    ivan = _me_user(db, telegram_id="111")
    other = _me_user(db, username="petr", telegram_id="222")
    tg_client.app.dependency_overrides[get_tg_mini_user] = lambda: ivan
    request = UserAccessRequest(user_id=ivan.id, telegram_id="111", request_type="extend_access", receipt_file_id="secret")
    db.add(request)
    db.flush()
    db.add_all([
        UserAccessRequest(user_id=ivan.id, telegram_id="222", request_type="extend_access"),
        UserAccessRequest(user_id=other.id, telegram_id="111", request_type="add_config"),
    ])
    db.commit()

    actions = tg_client.get("/api/tg-mini/me/configs").json()["subscriber_actions"]
    assert actions["renew"] == {"id": request.id, "state": "pending", "receipt_received": True, "reason": None}
    assert actions["pay_url"] is None
    assert actions["device"] is None
