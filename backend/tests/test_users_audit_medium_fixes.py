"""Medium audit fixes for the Users/access pages (U-07, U-08, U-09, U-12, U-13).

Each regression is written against the real service/router seam; no network,
no live DB. Behaviour pinned here is user-visible (exact deadline, cascade warning,
task status, provisioning task on planned-config delete, disabled protocol).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.database import Base
from app.models import (
    BackgroundTask,
    Node,
    NodeStatus,
    User,
    UserAccessRequest,
    UserActionLog,
    UserNodeAssignment,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.routers import users as users_router
from app.schemas import AccessRequestResponse, ApproveRequest, BulkUsersRequest, UserExtendRequest
from app.services import background_tasks as bg_tasks
from app.services import user_access_requests as uar
from app.services import user_provisioning as up


@pytest.fixture()
def factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    try:
        yield Session
    finally:
        engine.dispose()


@pytest.fixture()
def db(factory):
    session = factory()
    try:
        yield session
    finally:
        session.close()


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/users/1/extend",
            "headers": [],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
        }
    )


def _admin(db, username: str = "admin") -> User:
    user = User(
        username=username,
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _subscriber(db, *, access_until: datetime | None = None, **kwargs) -> User:
    user = User(
        username="ivan",
        password_hash="x",
        role=UserRole.user,
        is_active=True,
        panel_login_enabled=False,
        access_until=access_until,
        **kwargs,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# --- U-07: explicit extend_access date must land exactly on the picked deadline ---


def test_approve_extend_with_explicit_date_sets_exact_target(db):
    admin = _admin(db)
    base = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=3, minutes=17)
    owner = _subscriber(db, access_until=base)
    request = UserAccessRequest(
        request_type=uar.REQUEST_TYPE_EXTEND,
        user_id=owner.id,
        telegram_id="111",
        status="pending",
    )
    db.add(request)
    db.commit()
    target = base + timedelta(days=3, hours=12, minutes=41)

    uar.approve_request(db, request_id=request.id, admin=admin, ad_hoc={"access_until": target})

    db.refresh(owner)
    assert owner.access_until == target


def test_approve_route_passes_exact_target_not_ceil_days(db, monkeypatch):
    admin = _admin(db)
    base = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=5)
    owner = _subscriber(db, access_until=base)
    request = UserAccessRequest(
        request_type=uar.REQUEST_TYPE_EXTEND,
        user_id=owner.id,
        telegram_id="222",
        status="pending",
    )
    db.add(request)
    db.commit()
    target = base + timedelta(days=3, hours=12)
    captured: dict = {}
    monkeypatch.setattr(users_router, "_require_provisioning", lambda: None)
    monkeypatch.setattr(users_router, "decide_access_request", lambda db, **kw: captured.update(kw) or request)

    users_router.approve_access_request(
        request.id,
        ApproveRequest(access_until=target),
        _request(),
        db=db,
        admin=admin,
    )

    assert captured["ad_hoc"] == {"access_until": target}


# --- U-08: cascade warnings must reach extend/bulk/approve responses ---


def test_extend_route_returns_access_cascade_warning(db, monkeypatch):
    admin = _admin(db)
    owner = _subscriber(db)
    monkeypatch.setattr(users_router, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _k: True))
    monkeypatch.setattr(
        users_router,
        "set_user_access_until",
        lambda db, user, until, actor: (user, {"warning": "частично: узел недоступен"}),
    )

    response = users_router.extend_user_access(
        owner.id, UserExtendRequest(days=5), _request(), db=db, current_user=admin
    )

    assert response.access_cascade_warning == "частично: узел недоступен"


def test_bulk_extend_puts_cascade_warning_into_warnings(db, monkeypatch):
    admin = _admin(db)
    owner = _subscriber(db)
    monkeypatch.setattr(users_router, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _k: True))
    monkeypatch.setattr(
        users_router,
        "set_user_access_until",
        lambda db, user, until, actor: (user, {"warning": "частично: узел недоступен"}),
    )

    result = users_router.bulk_users(
        BulkUsersRequest(action="extend", user_ids=[owner.id], days=5),
        _request(),
        db=db,
        current_user=admin,
    )

    assert result.succeeded == 1
    assert result.warnings == [f"ivan: частично: узел недоступен"]


def test_approve_extend_response_carries_cascade_warning(db, monkeypatch):
    admin = _admin(db)
    base = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=2)
    owner = _subscriber(db, access_until=base)
    request = UserAccessRequest(
        request_type=uar.REQUEST_TYPE_EXTEND,
        user_id=owner.id,
        telegram_id="333",
        status="pending",
    )
    db.add(request)
    db.commit()
    target = base + timedelta(days=4)

    from app.services import user_subscription as us

    def _fake_set(db, user, until, *, actor, commit=True):
        user.access_until = until
        return user, {"warning": "частично: клиент не синхронизирован"}

    monkeypatch.setattr(us, "set_user_access_until", _fake_set)

    approved = uar.approve_request(
        db, request_id=request.id, admin=admin, ad_hoc={"access_until": target}
    )

    payload = AccessRequestResponse.model_validate(approved)
    assert payload.access_cascade_warning == "частично: клиент не синхронизирован"


# --- U-09: provisioning task with item errors must fail, not report success ---


def test_provision_task_with_errors_is_marked_failed(db, monkeypatch):
    admin = _admin(db)
    owner = _subscriber(db, client_base_name="ivan")
    node = Node(name="node-1", host="10.0.0.1", node_kind="vpn", status=NodeStatus.online)
    db.add(node)
    db.commit()
    db.refresh(node)
    task = BackgroundTask(
        id="task-u09",
        task_type=up.TASK_TYPE,
        status="running",
        subject_key=f"user:{owner.id}",
        created_by_username=admin.username,
        input=json.dumps({"creations_only": False, "user_id": owner.id, "actor": admin.username}),
    )
    db.add(task)
    db.commit()

    engine = db.get_bind()
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(up, "SessionLocal", factory)
    monkeypatch.setattr(bg_tasks, "SessionLocal", factory)
    monkeypatch.setattr(up, "forget_confirmed_node", lambda: None)
    monkeypatch.setattr(up, "get_settings", lambda: SimpleNamespace(bulk_config_op_max_workers=1))
    item = up.PlanItem(
        node_id=node.id,
        node_label=node.name,
        client_name="ivan",
        vpn_type="openvpn",
        action=up.ACTION_CREATE,
    )
    monkeypatch.setattr(up, "compute_plan", lambda db, user: up.ProvisionPlan(create=[item]))
    monkeypatch.setattr(up, "recompute_provision_state", lambda db, user: "partial")
    monkeypatch.setattr(
        up,
        "_apply_node",
        lambda node_id, items, session, owner_obj, actor: [
            {
                "node_id": node_id,
                "node_label": node.name,
                "client_name": "ivan",
                "vpn_type": "openvpn",
                "action": up.ACTION_CREATE,
                "status": "error",
                "error": "узел недоступен",
            }
        ],
    )
    monkeypatch.setattr(up.admin_notify_service, "send", lambda *a, **k: None)
    monkeypatch.setattr(
        uar, "maybe_send_delivery_after_task", lambda *a, **k: None
    )

    result = up.run_user_provision_task(copy_task_id := "task-u09", owner.id)

    db.expire_all()
    stored = db.get(BackgroundTask, copy_task_id)
    assert stored.status == "failed"
    assert "ошибок 1" in stored.message
    assert stored.error
    assert json.loads(stored.output)["success"] is False
    assert result["success"] is False


# --- U-12: deleting a planned config must queue a provisioning task ---


def test_config_delete_of_planned_config_enqueues_provisioning(db, monkeypatch):
    admin = _admin(db)
    owner = _subscriber(
        db,
        client_base_name="ivan",
        plan_config_indexes="[1]",
        desired_protocols='["openvpn"]',
    )
    node = Node(name="node-1", host="10.0.0.1", node_kind="vpn", status=NodeStatus.online)
    db.add(node)
    db.commit()
    db.refresh(node)
    db.add(UserNodeAssignment(user_id=owner.id, node_id=node.id))
    config = VpnConfig(
        node_id=node.id,
        client_name="ivan",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
    )
    db.add(config)
    db.commit()
    db.refresh(config)

    monkeypatch.setattr(users_router, "_get_owned_config", lambda db, uid, cid: config)
    monkeypatch.setattr(users_router, "_resolve_op_config_and_node", lambda db, c: (c, node))
    monkeypatch.setattr(users_router, "require_ha_primary_for_client_ops", lambda *a, **k: None)
    monkeypatch.setattr(users_router, "deprovision_config", lambda *a, **k: None)
    monkeypatch.setattr(users_router, "recompute_provision_state", lambda db, u: "pending")
    calls: dict = {}

    def _enqueue(db, **kwargs):
        calls.update(kwargs)
        return SimpleNamespace(id="task-u12")

    monkeypatch.setattr(users_router, "enqueue_user_provision", _enqueue)

    users_router.config_delete(owner.id, config.id, _request(), db=db, current_user=admin)

    assert calls["user_id"] == owner.id
    assert calls["actor_username"] == admin.username
    assert calls["confirm_deletions"] is False
    db.refresh(owner)
    assert owner.provision_state == "pending"


# --- U-13: protocols disabled in feature toggles must be rejected server-side ---


def test_validate_protocols_rejects_disabled_feature(monkeypatch):
    monkeypatch.setattr(
        users_router,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key in {"wireguard", "amneziawg", "awg2"}),
    )

    with pytest.raises(HTTPException) as exc:
        users_router._validate_protocols(["openvpn"])

    assert exc.value.status_code == 400
    assert "openvpn" in str(exc.value.detail).lower() or "OpenVPN" in str(exc.value.detail)
    assert "отключ" in str(exc.value.detail)


def test_validate_protocols_allows_enabled_alias(monkeypatch):
    monkeypatch.setattr(
        users_router,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda key: key == "amneziawg"),
    )

    assert users_router._validate_protocols(["wireguard"]) == ["wireguard"]
