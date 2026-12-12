"""Client templates: clearable nullable fields and a limit that cannot leave a config behind.

core-02-F11: `model_dump(exclude_none=True)` dropped explicit nulls, so clearing "Лимит трафика"
or "Описание" kept the old value and the next client created from the template received the limit
the admin tried to remove.

services-03-F9: `apply_template` committed the `VpnConfig` row before applying the template traffic
limit. When the node failed, the user got a 500 and an existing limit-free config, and the retry
answered «Конфигурация уже существует».
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    ClientTemplate,
    Node,
    NodeStatus,
    User,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.routers import client_templates as client_templates_router
from app.schemas import ClientTemplateApplyRequest, ClientTemplateUpdate
from app.services import client_templates as client_templates_service
from app.services.access_policy import AccessPolicyService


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
def _active_node(monkeypatch):
    monkeypatch.setattr(client_templates_router, "_active_node_id", lambda _db: 1)


def _template(db, **fields) -> ClientTemplate:
    row = ClientTemplate(
        node_id=1,
        name=fields.pop("name", "standard"),
        vpn_type=VpnType.openvpn,
        is_builtin=False,
        sort_order=0,
        **fields,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_patch_clears_traffic_limit_and_description(db):
    row = _template(
        db,
        traffic_limit_value=10.0,
        traffic_limit_unit="gb",
        description_template="обычный",
    )

    response = client_templates_router.update_client_template(
        row.id,
        ClientTemplateUpdate(traffic_limit_value=None, description_template=None),
        db=db,
        _=None,
    )

    assert response.traffic_limit_value is None
    assert response.description_template is None
    db.expire_all()
    stored = db.get(ClientTemplate, row.id)
    assert stored.traffic_limit_value is None
    assert stored.description_template is None


def test_patch_keeps_fields_that_were_not_sent(db):
    row = _template(
        db,
        traffic_limit_value=10.0,
        traffic_limit_unit="gb",
        description_template="обычный",
    )

    response = client_templates_router.update_client_template(
        row.id,
        ClientTemplateUpdate(name="renamed"),
        db=db,
        _=None,
    )

    assert response.name == "renamed"
    assert response.traffic_limit_value == 10.0
    assert response.traffic_limit_unit == "gb"
    assert response.description_template == "обычный"


def test_patch_rejects_null_name(db):
    row = _template(db)

    with pytest.raises(HTTPException) as exc:
        client_templates_router.update_client_template(
            row.id,
            ClientTemplateUpdate(name=None),
            db=db,
            _=None,
        )

    assert exc.value.status_code == 400
    assert "имя" in exc.value.detail.lower()


def test_patch_rejects_null_sort_order(db):
    row = _template(db)

    with pytest.raises(HTTPException) as exc:
        client_templates_router.update_client_template(
            row.id,
            ClientTemplateUpdate(sort_order=None),
            db=db,
            _=None,
        )

    assert exc.value.status_code == 400
    db.expire_all()
    assert db.get(ClientTemplate, row.id).sort_order == 0


def test_patch_clears_cert_expire_days_and_limit_period(db):
    row = _template(
        db,
        cert_expire_days=730,
        traffic_limit_value=10.0,
        traffic_limit_unit="gb",
        traffic_limit_period_days=7,
    )

    response = client_templates_router.update_client_template(
        row.id,
        ClientTemplateUpdate(cert_expire_days=None, traffic_limit_period_days=None),
        db=db,
        _=None,
    )

    assert response.cert_expire_days is None
    assert response.traffic_limit_period_days is None
    db.expire_all()
    stored = db.get(ClientTemplate, row.id)
    assert stored.cert_expire_days is None
    assert stored.traffic_limit_period_days is None
    assert stored.traffic_limit_value == 10.0


# ── apply template: a failed traffic limit must not leave a config ────────


class FakeNode:
    """Minimal node stand-in: remembers the clients it created and deleted."""

    def __init__(self, *, delete_error: Exception | None = None) -> None:
        self.clients: set[str] = set()
        self.delete_calls: list[str] = []
        self._delete_error = delete_error

    def add_wireguard_client(self, client_name: str) -> str:
        self.clients.add(client_name)
        return "ok"

    def delete_wireguard_client(self, client_name: str) -> str:
        self.delete_calls.append(client_name)
        if self._delete_error is not None:
            raise self._delete_error
        self.clients.discard(client_name)
        return "ok"


def _raise_node_error(*_args, **_kwargs):
    raise httpx.ConnectError("node is down")


def _raise_node_error(*_args, **_kwargs):
    raise httpx.ConnectError("node is down")


@pytest.fixture()
def apply_setup(db, monkeypatch, tmp_path):
    node = Node(
        name="Германия",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    owner = User(username="ivan", password_hash="x", role=UserRole.user, is_active=True)
    actor = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([node, owner, actor])
    db.commit()
    template = ClientTemplate(
        node_id=node.id,
        name="standard",
        vpn_type=VpnType.wireguard,
        traffic_limit_value=1.0,
        traffic_limit_unit="gb",
        traffic_limit_period_days=7,
        is_builtin=False,
        sort_order=0,
    )
    db.add(template)
    db.commit()
    db.refresh(template)

    adapter = FakeNode()
    queued: dict[str, list] = {"create": [], "policy": []}
    monkeypatch.setattr(client_templates_service, "get_active_node", lambda _db: node)
    monkeypatch.setattr(client_templates_service, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(client_templates_service, "get_node_antizapret_path", lambda _db: tmp_path)
    monkeypatch.setattr(client_templates_service, "require_vpn_type", lambda *_a, **_k: None)
    monkeypatch.setattr(
        client_templates_service,
        "enqueue_maybe_replicate_create",
        lambda *_a, **kwargs: queued["create"].append(kwargs),
    )
    monkeypatch.setattr(
        client_templates_service,
        "maybe_replicate_policy_op",
        lambda *_a, **kwargs: queued["policy"].append(kwargs),
    )
    return node, owner, actor, template, adapter, queued


def _apply(db, template, owner, actor):
    return client_templates_service.apply_template(
        db,
        template,
        client_name="ivanov",
        owner_id=owner.id,
        actor=actor,
        feature_service=object(),
    )


def test_apply_template_rolls_back_config_and_client_when_traffic_limit_fails(db, apply_setup, monkeypatch):
    node, owner, actor, template, adapter, queued = apply_setup
    monkeypatch.setattr(AccessPolicyService, "reconcile_wg", _raise_node_error)

    with pytest.raises(ValueError) as exc_info:
        _apply(db, template, owner, actor)

    assert str(exc_info.value) == "Не удалось применить лимит трафика — конфиг не создан"
    db.expire_all()
    assert db.query(VpnConfig).filter(VpnConfig.client_name == "ivanov").count() == 0
    assert (
        db.query(WgAccessPolicy)
        .filter(WgAccessPolicy.node_id == node.id, WgAccessPolicy.client_name == "ivanov")
        .count()
        == 0
    )
    assert adapter.clients == set()
    assert adapter.delete_calls == ["ivanov"]
    assert queued == {"create": [], "policy": []}


def test_apply_template_reports_a_client_left_on_the_node(db, apply_setup, monkeypatch):
    _node, owner, actor, template, adapter, _queued = apply_setup
    adapter._delete_error = httpx.ConnectError("node is down")
    monkeypatch.setattr(AccessPolicyService, "reconcile_wg", _raise_node_error)

    with pytest.raises(ValueError) as exc_info:
        _apply(db, template, owner, actor)

    detail = str(exc_info.value)
    assert detail.startswith("Не удалось применить лимит трафика — конфиг не создан")
    assert "клиент остался на узле" in detail
    db.expire_all()
    assert db.query(VpnConfig).count() == 0


def test_apply_template_rejects_a_broken_limit_before_creating_anything(db, apply_setup):
    _node, owner, actor, template, adapter, queued = apply_setup
    template.traffic_limit_unit = "bananas"
    db.commit()

    with pytest.raises(ValueError) as exc_info:
        _apply(db, template, owner, actor)

    assert "Единица лимита трафика" in str(exc_info.value)
    assert adapter.clients == set()
    db.expire_all()
    assert db.query(VpnConfig).count() == 0
    assert queued == {"create": [], "policy": []}


def test_apply_template_applies_the_limit_and_queues_replication(db, apply_setup, monkeypatch):
    _node, owner, actor, template, adapter, queued = apply_setup
    calls: list[tuple] = []

    class FakePolicyService:
        def __init__(self, _db, **_kwargs):
            pass

        def wg_set_traffic_limit(self, client_name, limit_bytes, *, period_days=None, actor=None):
            calls.append((client_name, limit_bytes, period_days, actor))
            return {}

    monkeypatch.setattr(client_templates_service, "AccessPolicyService", FakePolicyService)

    config = _apply(db, template, owner, actor)

    assert config.client_name == "ivanov"
    assert calls == [("ivanov", 1024**3, 7, "admin")]
    assert adapter.clients == {"ivanov"}
    assert len(queued["create"]) == 1
    assert len(queued["policy"]) == 1
    assert db.query(VpnConfig).count() == 1


def test_apply_route_maps_a_failed_limit_to_400_without_notifying(db, apply_setup, monkeypatch):
    node, _owner, actor, template, adapter, _queued = apply_setup
    monkeypatch.setattr(AccessPolicyService, "reconcile_wg", _raise_node_error)
    monkeypatch.setattr(client_templates_router, "_active_node_id", lambda _db: node.id)
    monkeypatch.setattr(client_templates_router, "enforce_user_can_create_config", lambda *_a, **_k: None)
    monkeypatch.setattr(client_templates_router, "enforce_can_create_vpn_type", lambda *_a, **_k: None)
    monkeypatch.setattr(client_templates_router, "require_ha_primary_for_client_ops", lambda *_a, **_k: None)
    monkeypatch.setattr(client_templates_router, "get_feature_service", lambda: None)
    notified: list[dict] = []
    monkeypatch.setattr(
        client_templates_router.admin_notify_service,
        "send_config_create",
        lambda *_a, **kwargs: notified.append(kwargs),
    )

    with pytest.raises(HTTPException) as exc_info:
        client_templates_router.apply_client_template(
            template.id,
            ClientTemplateApplyRequest(client_name="ivanov"),
            None,
            db=db,
            current_user=actor,
        )

    assert exc_info.value.status_code == 400
    assert "Не удалось применить лимит трафика — конфиг не создан" in str(exc_info.value.detail)
    assert notified == []
    assert adapter.clients == set()
    db.expire_all()
    assert db.query(VpnConfig).count() == 0

