"""Одобрение заявки new_user: имена абонента не должны ронять одобрение.

Регрессия: логин абонента «в удалении» считался свободным (``_login_is_free``
исключал ``pending_deletion``), а уникальный индекс ``uq_users_client_base_name_lower``
такого исключения не делает — вставка падала с ``IntegrityError`` (500), заявка
оставалась ``approved`` без абонента (``user_id = NULL``), и одобрить её снова
было нельзя.
"""

from unittest.mock import MagicMock

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import verify_password
from app.database import Base
from app.models import (
    Node,
    ProvisioningPreset,
    User,
    UserAccessRequest,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.services import user_access_requests as uar

_REAL_DELIVER_APPROVED_REQUEST = uar.deliver_approved_request
_REAL_SEND_DELIVERY = uar.maybe_send_delivery_after_task


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _no_delivery(monkeypatch):
    # Доставка портала и сообщение в Telegram — не предмет этих тестов.
    monkeypatch.setattr(uar, "deliver_approved_request", lambda *a, **k: (None, None))
    monkeypatch.setattr(uar, "maybe_send_delivery_after_task", lambda *a, **k: None)


def _admin(db) -> User:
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


def _node(db) -> Node:
    node = Node(name="nl-1", host="10.0.0.1", node_kind="vpn")
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _leftover_user(db, *, name: str) -> User:
    """Абонент, которого удаляют: имя всё ещё занимает уникальные индексы."""
    user = User(
        username=name,
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=False,
        client_base_name=name,
        provision_state="pending_deletion",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _request(db, *, telegram_id: str = "777", telegram_username: str | None = None):
    row = UserAccessRequest(
        request_type=uar.REQUEST_TYPE_NEW_USER,
        telegram_id=telegram_id,
        telegram_username=telegram_username,
        telegram_name="Иван",
        status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _approve(db, request, *, node: Node, username: str | None = None) -> UserAccessRequest:
    return uar.approve_request(
        db,
        request_id=request.id,
        admin=_admin(db),
        ad_hoc={
            "node_ids": [node.id],
            "protocols": ["openvpn"],
            "config_count": 1,
            "username": username,
        },
    )


def test_taken_login_of_deleting_user_explains_the_wait(db):
    """Имя держит абонент «на удаление» — просим подождать, а не просто «занято»."""
    node = _node(db)
    _leftover_user(db, name="TopTinker2")
    request = _request(db)

    with pytest.raises(ValueError) as exc:
        _approve(db, request, node=node, username="TopTinker2")

    message = str(exc.value)
    assert "ещё занят" in message
    assert "TopTinker2" in message and "удаляется" in message
    db.refresh(request)
    assert request.status == "pending"
    assert db.query(User).filter(User.username == "TopTinker2").count() == 1


def test_taken_login_of_active_user_asks_for_another_name(db):
    node = _node(db)
    active = User(
        username="busy",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=True,
        client_base_name="busy",
        provision_state="ok",
    )
    db.add(active)
    db.commit()
    request = _request(db)

    with pytest.raises(ValueError) as exc:
        _approve(db, request, node=node, username="busy")

    assert "уже занят абонентом busy" in str(exc.value)
    db.refresh(request)
    assert request.status == "pending"


def test_taken_base_name_is_a_clear_error_not_500(db):
    """Логин свободен, но имя конфигов держит удаляемый абонент — тоже понятная ошибка."""
    node = _node(db)
    leftover = _leftover_user(db, name="other")
    leftover.client_base_name = "TopTinker2"
    db.add(leftover)
    db.commit()
    request = _request(db)

    with pytest.raises(ValueError) as exc:
        _approve(db, request, node=node, username="TopTinker2")

    message = str(exc.value)
    assert "Имя конфигов" in message and "удаляется" in message
    db.refresh(request)
    assert request.status == "pending"


def test_failed_creation_reopens_request(db, monkeypatch):
    node = _node(db)
    request = _request(db)

    def _boom(*_a, **_k):
        raise RuntimeError("insert failed")

    monkeypatch.setattr(uar, "_create_user_for_request", _boom)

    with pytest.raises(RuntimeError):
        _approve(db, request, node=node)

    db.refresh(request)
    assert request.status == "pending"
    assert request.reviewed_at is None
    assert request.user_id is None


def test_auto_login_skips_name_held_by_deleted_user(db):
    node = _node(db)
    _leftover_user(db, name="top")
    request = _request(db, telegram_id="777", telegram_username="top")

    decided = _approve(db, request, node=node)

    created = db.query(User).filter(User.telegram_id == "777").one()
    assert created.username == "tg777"
    assert created.client_base_name == "tg777"
    assert decided.status == "approved"
    assert decided.user_id == created.id


def test_approve_new_user_with_config_ids_keeps_them(db, monkeypatch):
    """Fider #47: роутер терял config_ids, и «без новых конфигов» падало с 400.

    Проверяется именно проброс: сервис умеет привязку готовых конфигов, но
    в ``ad_hoc`` для new_user уходили только узлы и протоколы, поэтому заявка
    отклонялась с «Укажите узлы и протоколы плана».
    """
    from app.routers import users as users_router
    from app.schemas import ApproveRequest

    request_row = _request(db)
    captured: dict = {}

    def _fake_approve(_db, **kwargs):
        captured.update(kwargs)
        return request_row

    monkeypatch.setattr(users_router, "_require_provisioning", lambda: None)
    monkeypatch.setattr(users_router, "decide_access_request", _fake_approve)

    response = users_router.approve_access_request(
        request_id=request_row.id,
        payload=ApproveRequest(config_ids=[11, 12], username="ivan"),
        request=MagicMock(),
        db=db,
        admin=_admin(db),
    )

    assert captured["ad_hoc"]["config_ids"] == [11, 12]
    assert captured["ad_hoc"]["username"] == "ivan"
    assert response.id == request_row.id


def test_approve_new_user_with_empty_config_ids_explains_what_to_do(db, monkeypatch):
    """Режим «без новых конфигов» без выбранных конфигов — внятная 400, а не про узлы."""
    from app.routers import users as users_router
    from app.schemas import ApproveRequest

    request_row = _request(db)
    monkeypatch.setattr(users_router, "_require_provisioning", lambda: None)

    def _unexpected(*_a, **_k):
        raise AssertionError("decide_access_request не должен вызываться")

    monkeypatch.setattr(users_router, "decide_access_request", _unexpected)

    with pytest.raises(HTTPException) as excinfo:
        users_router.approve_access_request(
            request_id=request_row.id,
            payload=ApproveRequest(config_ids=[]),
            request=MagicMock(),
            db=db,
            admin=_admin(db),
        )

    assert excinfo.value.status_code == 400
    assert "хотя бы один конфиг" in excinfo.value.detail


def test_approve_new_user_applies_custom_base_quota_login_and_password(db):
    node = _node(db)
    request = _request(db)

    decided = uar.approve_request(
        db,
        request_id=request.id,
        admin=_admin(db),
        ad_hoc={
            "node_ids": [node.id],
            "protocols": ["openvpn"],
            "config_count": 2,
            "username": "ivan_login",
            "client_base_name": "ivan_base",
            "config_quota": 5,
            "panel_login_enabled": True,
            "password": "StrongPass1",
        },
    )

    created = db.get(User, decided.user_id)
    assert created.username == "ivan_login"
    assert created.client_base_name == "ivan_base"
    assert created.config_quota == 5
    assert created.panel_login_enabled is True
    assert verify_password("StrongPass1", created.password_hash)


def test_approve_new_user_with_preset_uses_preset_config_quota(db):
    node = _node(db)
    preset = ProvisioningPreset(
        name="quota-preset",
        node_ids=json.dumps([node.id]),
        protocols=json.dumps(["openvpn"]),
        config_count=1,
        config_quota=7,
    )
    db.add(preset)
    db.commit()
    db.refresh(preset)
    request = _request(db)

    decided = uar.approve_request(
        db,
        request_id=request.id,
        admin=_admin(db),
        preset_id=preset.id,
    )

    created = db.get(User, decided.user_id)
    assert created.config_quota == 7


def test_approve_new_user_from_existing_applies_login_password_and_quota(db, monkeypatch):
    from app.services import config_ownership

    admin = _admin(db)
    cfg = VpnConfig(
        node_id=1, client_name="old-client", vpn_type=VpnType.openvpn, owner_id=admin.id
    )
    db.add(cfg)
    db.commit()
    db.refresh(cfg)
    monkeypatch.setattr(config_ownership, "revoke_client_portal_links", lambda *a, **k: 0)
    monkeypatch.setattr(config_ownership, "maybe_replicate_config_metadata", lambda *a, **k: None)
    request = _request(db)

    decided = uar.approve_request(
        db,
        request_id=request.id,
        admin=admin,
        ad_hoc={
            "config_ids": [cfg.id],
            "username": "ivan_existing",
            "config_quota": 5,
            "panel_login_enabled": True,
            "password": "StrongPass1",
        },
    )

    created = db.get(User, decided.user_id)
    db.refresh(cfg)
    assert created.username == "ivan_existing"
    assert created.config_quota == 5
    assert created.panel_login_enabled is True
    assert verify_password("StrongPass1", created.password_hash)
    assert cfg.owner_id == created.id


def test_deliver_approved_request_keeps_requested_panel_login(db, monkeypatch):
    admin = _admin(db)
    request = _request(db)
    request.status = "approved"
    user = User(
        username="portal-user",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=True,
        provision_state="unmanaged",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.refresh(request)
    monkeypatch.setattr(uar, "get_or_create_user_portal_token", lambda *a, **k: None)
    monkeypatch.setattr(
        uar, "enqueue_user_provision", lambda *a, **k: SimpleNamespace(id="task-1")
    )

    _REAL_DELIVER_APPROVED_REQUEST(db, request=request, user=user, actor=admin)

    db.refresh(user)
    assert user.panel_login_enabled is True


@pytest.mark.parametrize(
    ("extra", "preset_id", "quota"),
    [
        ({"node_ids": [1], "protocols": ["openvpn"], "config_count": 2, "config_quota": 5}, None, 5),
        ({"preset_id": 3, "config_quota": 4}, 3, 4),
    ],
    ids=["ad_hoc", "over_preset"],
)
def test_approve_endpoint_forwards_approval_fields_to_service(db, monkeypatch, extra, preset_id, quota):
    from app.routers import users as users_router
    from app.schemas import ApproveRequest

    request_row = _request(db)
    captured: dict = {}

    def _fake_decide(_db, **kwargs):
        captured.update(kwargs)
        return request_row

    monkeypatch.setattr(users_router, "_require_provisioning", lambda: None)
    monkeypatch.setattr(users_router, "decide_access_request", _fake_decide)

    users_router.approve_access_request(
        request_id=request_row.id,
        payload=ApproveRequest(
            username="ivan",
            client_base_name="ivan-base",
            panel_login_enabled=True,
            password="StrongPass1",
            **extra,
        ),
        request=MagicMock(),
        db=db,
        admin=_admin(db),
    )

    ad_hoc = captured["ad_hoc"]
    assert captured.get("preset_id") == preset_id
    assert ad_hoc["client_base_name"] == "ivan-base"
    assert ad_hoc["config_quota"] == quota
    assert ad_hoc["panel_login_enabled"] is True
    assert ad_hoc["password"] == "StrongPass1"


def _plan_user(db, *, indexes: list[int]) -> User:
    user = User(
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        client_base_name="ivan",
        plan_config_indexes=json.dumps(indexes),
        desired_protocols=json.dumps(["openvpn"]),
        telegram_id="777",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_failed_add_config_reopens_the_request_and_keeps_the_plan(db):
    user = _plan_user(db, indexes=list(range(1, 20)))  # свободно одно имя, просят два
    request = _request(db)
    request.request_type = uar.REQUEST_TYPE_ADD_CONFIG
    request.user_id = user.id
    db.commit()

    with pytest.raises(ValueError):
        uar.approve_request(db, request_id=request.id, admin=_admin(db), ad_hoc={"count": 2})

    db.expire_all()
    assert db.get(UserAccessRequest, request.id).status == "pending"
    assert json.loads(db.get(User, user.id).plan_config_indexes) == list(range(1, 20))


@pytest.mark.parametrize(("request_type", "delivered"), [("extend_access", False), ("add_config", True)])
def test_delivery_skips_extensions_and_survives_a_portal_without_address(
    db, monkeypatch, request_type, delivered
):
    user = _plan_user(db, indexes=[1])
    request = _request(db)
    request.request_type = request_type
    request.user_id = user.id
    request.status = "approved"
    db.commit()
    request_id = request.id
    sent: list[str] = []
    monkeypatch.setattr(uar, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(uar, "_get_setting", lambda *_a, **_k: "token")
    monkeypatch.setattr(uar, "_portal_enabled", lambda: True)  # адрес портала при этом не задан
    monkeypatch.setattr(
        uar, "send_message_sync_or_async", lambda _token, chat, _text, **_k: sent.append(chat) or True
    )

    _REAL_SEND_DELIVERY(user_id=user.id, created_count=1)

    db.expire_all()
    assert sent == (["777"] if delivered else [])
    assert (db.get(UserAccessRequest, request_id).delivered_at is not None) is delivered
