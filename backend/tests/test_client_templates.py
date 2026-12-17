"""Client templates: clearable nullable fields and a limit that cannot leave a config behind.

core-02-F11: `model_dump(exclude_none=True)` dropped explicit nulls, so clearing "Лимит трафика"
or "Описание" kept the old value and the next client created from the template received the limit
the admin tried to remove.

services-03-F9: `apply_template` committed the `VpnConfig` row before applying the template traffic
limit. When the node failed, the user got a 500 and an existing limit-free config, and the retry
answered «Конфигурация уже существует».
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import get_current_user, require_admin
from app.database import Base, get_db
from app.models import (
    AppSetting,
    ClientTemplate,
    Node,
    NodeStatus,
    NodeSyncGroup,
    User,
    UserActionLog,
    UserRole,
    VpnConfig,
    VpnType,
    WgAccessPolicy,
)
from app.routers import client_templates as client_templates_router
from app.schemas import ClientTemplateApplyRequest, ClientTemplateCreate, ClientTemplateUpdate
from app.services import client_templates as client_templates_service
from app.services.access_policy import AccessPolicyService

_REAL_ACTIVE_NODE_ID = client_templates_router._active_node_id
_ADMIN = SimpleNamespace(id=1, username="admin")


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    session.add(
        Node(
            id=1,
            name="local",
            host="127.0.0.1",
            port=9100,
            status=NodeStatus.online,
            is_local=True,
            node_kind="vpn",
            node_metadata="{}",
        )
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _active_node(monkeypatch):
    monkeypatch.setattr(client_templates_router, "_active_node_id", lambda _db: 1)
    monkeypatch.setattr(
        client_templates_router.ip_restriction_service,
        "get_client_ip",
        lambda _request: "127.0.0.1",
    )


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
        MagicMock(),
        db=db,
        _=_ADMIN,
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
        MagicMock(),
        db=db,
        _=_ADMIN,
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
            MagicMock(),
            db=db,
            _=_ADMIN,
        )

    assert exc.value.status_code == 400
    assert "имя" in exc.value.detail.lower()


def test_patch_rejects_null_sort_order(db):
    row = _template(db)

    with pytest.raises(HTTPException) as exc:
        client_templates_router.update_client_template(
            row.id,
            ClientTemplateUpdate(sort_order=None),
            MagicMock(),
            db=db,
            _=_ADMIN,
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
        MagicMock(),
        db=db,
        _=_ADMIN,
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


def _drop_template_limit(db, template) -> None:
    template.traffic_limit_value = None
    template.traffic_limit_unit = None
    template.traffic_limit_period_days = None
    db.commit()


def _stub_wg_reconcile(monkeypatch, adapter) -> None:
    monkeypatch.setattr(AccessPolicyService, "reconcile_wg", lambda *a, **k: None)
    from app.services import access_until

    monkeypatch.setattr(access_until, "get_adapter_for_node", lambda _node: adapter)


def _wg_policy(db, node, client_name: str = "ivanov") -> WgAccessPolicy:
    return (
        db.query(WgAccessPolicy)
        .filter(WgAccessPolicy.node_id == node.id, WgAccessPolicy.client_name == client_name)
        .one()
    )


def test_apply_template_inherits_expired_owner_access_until(db, apply_setup, monkeypatch):
    node, owner, actor, template, adapter, _queued = apply_setup
    _drop_template_limit(db, template)
    deadline = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    owner.access_until = deadline
    db.commit()
    _stub_wg_reconcile(monkeypatch, adapter)

    config = _apply(db, template, owner, actor)

    assert config.owner_id == owner.id
    assert _wg_policy(db, node).expires_at == deadline


def test_apply_template_inherits_suspended_owner_sticky_block(db, apply_setup, monkeypatch):
    node, owner, actor, template, adapter, _queued = apply_setup
    _drop_template_limit(db, template)
    owner.suspended_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    _stub_wg_reconcile(monkeypatch, adapter)

    _apply(db, template, owner, actor)

    row = _wg_policy(db, node)
    assert row.is_permanent_blocked is True
    assert row.block_reason == "user_suspended"


def test_apply_template_inherits_traffic_blocked_owner_sticky_block(db, apply_setup, monkeypatch):
    node, owner, actor, template, adapter, _queued = apply_setup
    _drop_template_limit(db, template)
    owner.traffic_limit_blocked = True
    db.commit()
    _stub_wg_reconcile(monkeypatch, adapter)

    _apply(db, template, owner, actor)

    row = _wg_policy(db, node)
    assert row.is_permanent_blocked is True
    assert row.block_reason == "user_traffic_limit"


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


# ── HTTP-контракт /client-templates ──────────────────────────────────────


def _node(db, name: str) -> Node:
    node = Node(
        name=name,
        host=f"{name.lower()}.example",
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
def http_env(db):
    active = _node(db, "Active")
    other = _node(db, "Other")
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return SimpleNamespace(active=active, other=other, admin=admin)


@pytest.fixture()
def http_client(db, http_env, monkeypatch):
    monkeypatch.setattr(client_templates_router, "_active_node_id", lambda _db: http_env.active.id)
    app = FastAPI()
    app.include_router(client_templates_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: http_env.admin
    app.dependency_overrides[get_current_user] = lambda: http_env.admin
    return TestClient(app)


def _http_template(db, node: Node, name: str, **_fields) -> ClientTemplate:
    row = ClientTemplate(
        node_id=node.id,
        name=name,
        vpn_type=_fields.pop("vpn_type", VpnType.openvpn),
        is_builtin=_fields.pop("is_builtin", False),
        sort_order=_fields.pop("sort_order", 0),
        **_fields,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_http_create_returns_template_defaults(http_client):
    response = http_client.post("/api/client-templates", json={"name": "Германия", "vpn_type": "openvpn"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "Германия"
    assert body["vpn_type"] == "openvpn"
    assert body["is_builtin"] is False
    assert body["cert_expire_days"] is None
    assert body["traffic_limit_value"] is None
    assert body["sort_order"] == 0


def test_http_create_duplicate_name_is_400(http_client, db, http_env):
    _http_template(db, http_env.active, "Германия")

    response = http_client.post("/api/client-templates", json={"name": "Германия", "vpn_type": "openvpn"})

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Шаблон с таким именем уже существует"


def test_http_create_rejects_unknown_vpn_type(http_client):
    response = http_client.post("/api/client-templates", json={"name": "Германия", "vpn_type": "l2tp"})

    assert response.status_code == 422, response.text


def test_http_list_shows_only_active_node_templates(http_client, db, http_env):
    _http_template(db, http_env.active, "Своя")
    _http_template(db, http_env.other, "Чужая")

    response = http_client.get("/api/client-templates")

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == ["Своя"]


def test_http_patch_of_other_node_template_is_404(http_client, db, http_env):
    foreign = _http_template(db, http_env.other, "Чужая")

    response = http_client.patch(f"/api/client-templates/{foreign.id}", json={"name": "Своя"})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Шаблон не найден"


def test_http_patch_rejects_empty_name(http_client, db, http_env):
    row = _http_template(db, http_env.active, "Своя")

    response = http_client.patch(f"/api/client-templates/{row.id}", json={"name": None})

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Имя шаблона не может быть пустым"


def test_http_delete_builtin_template_is_400(http_client, db, http_env):
    builtin = _http_template(db, http_env.active, "Встроенный", is_builtin=True)

    response = http_client.delete(f"/api/client-templates/{builtin.id}")

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Встроенный шаблон нельзя удалить"


def test_http_delete_removes_template(http_client, db, http_env):
    row = _http_template(db, http_env.active, "Своя")

    response = http_client.delete(f"/api/client-templates/{row.id}")

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Шаблон удалён"
    assert http_client.delete(f"/api/client-templates/{row.id}").status_code == 404


def test_http_apply_of_other_node_template_is_404(http_client, db, http_env):
    foreign = _http_template(db, http_env.other, "Чужая")

    response = http_client.post(f"/api/client-templates/{foreign.id}/apply", json={"client_name": "ivanov"})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Шаблон не найден"


def test_http_apply_validates_client_name(http_client, db, http_env):
    row = _http_template(db, http_env.active, "Своя")

    response = http_client.post(f"/api/client-templates/{row.id}/apply", json={"client_name": "Иванов"})

    assert response.status_code == 422, response.text


# ── apply_template: узел, имя клиента, срок сертификата ──────────────────


def test_apply_rejects_template_owned_by_another_node(db, apply_setup, monkeypatch):
    _active_node, owner, actor, template, _adapter, _queued = apply_setup
    other = _node(db, "Другой")
    monkeypatch.setattr(client_templates_service, "get_active_node", lambda _db: other)

    with pytest.raises(ValueError) as exc_info:
        _apply(db, template, owner, actor)

    assert str(exc_info.value) == "Шаблон принадлежит другому узлу"


def test_apply_rejects_duplicate_client_name(db, apply_setup):
    node, owner, actor, template, _adapter, _queued = apply_setup
    db.add(
        VpnConfig(
            node_id=node.id,
            client_name="ivanov",
            vpn_type=template.vpn_type,
            owner_id=owner.id,
        )
    )
    db.commit()

    with pytest.raises(ValueError) as exc_info:
        _apply(db, template, owner, actor)

    assert str(exc_info.value) == "Конфигурация уже существует"


def test_apply_openvpn_template_carries_cert_days_into_the_config(db, apply_setup, monkeypatch):
    node, owner, actor, _template_row, _adapter, _queued = apply_setup
    template = ClientTemplate(
        node_id=node.id,
        name="openvpn-730",
        vpn_type=VpnType.openvpn,
        cert_expire_days=730,
        is_builtin=False,
        sort_order=0,
    )
    db.add(template)
    db.commit()
    db.refresh(template)

    class FakeOpenVpnNode:
        def __init__(self):
            self.added: list[tuple[str, int]] = []

        def add_openvpn_client(self, client_name: str, cert_days: int) -> None:
            self.added.append((client_name, cert_days))

    adapter = FakeOpenVpnNode()
    monkeypatch.setattr(client_templates_service, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(client_templates_service, "finalize_openvpn_profiles_after_add", lambda *_a, **_k: None)
    monkeypatch.setattr(client_templates_service, "load_node_remote_hosts", lambda *_a, **_k: [])
    monkeypatch.setattr(client_templates_service, "refresh_config_cert_expiry", lambda *_a, **_k: None)
    monkeypatch.setattr(
        client_templates_service, "purge_traffic_history_for_reused_name", lambda *_a, **_k: None
    )

    config = client_templates_service.apply_template(
        db,
        template,
        client_name="ivanov",
        owner_id=owner.id,
        actor=actor,
        feature_service=object(),
    )

    assert adapter.added == [("ivanov", 730)]
    assert config.vpn_type == VpnType.openvpn
    assert config.cert_expire_days == 730


def test_create_template_trims_name_and_rejects_blank(db):
    with pytest.raises(ValueError, match="Имя шаблона не может быть пустым"):
        client_templates_service.create_template(
            db, 1, name="   ", vpn_type=VpnType.openvpn
        )

    row = client_templates_service.create_template(
        db, 1, name="  Germ  ", vpn_type=VpnType.openvpn
    )

    assert row.name == "Germ"
    with pytest.raises(ValueError, match="уже существует"):
        client_templates_service.create_template(
            db, 1, name="Germ ", vpn_type=VpnType.openvpn
        )


def test_update_template_trims_name_and_rejects_blank(db):
    row = _template(db)

    with pytest.raises(ValueError, match="Имя шаблона не может быть пустым"):
        client_templates_service.update_template(db, row, name="   ")

    updated = client_templates_service.update_template(db, row, name="  Neu  ")

    assert updated.name == "Neu"


def test_http_patch_rejects_whitespace_name(http_client, db, http_env):
    row = _http_template(db, http_env.active, "Своя")

    response = http_client.patch(f"/api/client-templates/{row.id}", json={"name": "   "})

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Имя шаблона не может быть пустым"


def test_templates_use_group_primary_and_refuse_replica_mutations(db, monkeypatch):
    monkeypatch.setattr(client_templates_router, "_active_node_id", _REAL_ACTIVE_NODE_ID)
    primary = Node(
        id=10,
        name="primary",
        host="primary.example",
        port=9100,
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    replica = Node(
        id=20,
        name="replica",
        host="replica.example",
        port=9100,
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add_all([primary, replica])
    db.commit()
    db.add(
        NodeSyncGroup(
            name="HA",
            shared_domain="vpn.example.com",
            primary_node_id=10,
            replica_node_ids="[20]",
            sync_mode="auto",
        )
    )
    db.add(AppSetting(key="active_node_id", value="20"))
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    primary_template = _http_template(db, primary, "Primary")
    replica_template = _http_template(db, replica, "Replica")

    listed = client_templates_router.list_client_templates(db=db, current_user=admin)
    assert [row.name for row in listed] == ["Primary"]

    with pytest.raises(HTTPException) as exc_info:
        client_templates_router.create_client_template(
            ClientTemplateCreate(name="New", vpn_type=VpnType.openvpn), MagicMock(), db=db, _=admin
        )
    assert exc_info.value.status_code == 403

    with pytest.raises(HTTPException) as exc_info:
        client_templates_router.update_client_template(
            primary_template.id,
            ClientTemplateUpdate(name="Renamed"),
            MagicMock(),
            db=db,
            _=admin,
        )
    assert exc_info.value.status_code == 403

    with pytest.raises(HTTPException) as exc_info:
        client_templates_router.delete_client_template(
            primary_template.id, MagicMock(), db=db, _=admin
        )
    assert exc_info.value.status_code == 403

    db.expire_all()
    assert db.get(ClientTemplate, primary_template.id).name == "Primary"
    assert db.get(ClientTemplate, replica_template.id).name == "Replica"


def test_http_template_mutations_log_actions(http_client, db, http_env):
    created = http_client.post(
        "/api/client-templates", json={"name": "Новый", "vpn_type": "openvpn"}
    )
    assert created.status_code == 201, created.text
    template_id = created.json()["id"]

    patched = http_client.patch(f"/api/client-templates/{template_id}", json={"name": "Другой"})
    assert patched.status_code == 200, patched.text
    deleted = http_client.delete(f"/api/client-templates/{template_id}")
    assert deleted.status_code == 200, deleted.text

    actions = [row.action for row in db.query(UserActionLog).order_by(UserActionLog.id).all()]
    assert actions == [
        "client_template_create",
        "client_template_update",
        "client_template_delete",
    ]


def test_apply_client_template_logs_action(db, apply_setup, monkeypatch):
    node, owner, actor, template, adapter, _queued = apply_setup
    monkeypatch.setattr(client_templates_router, "_active_node_id", lambda _db: node.id)
    monkeypatch.setattr(client_templates_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr(client_templates_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        client_templates_router, "enforce_user_can_create_config", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        client_templates_router, "enforce_can_create_vpn_type", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        client_templates_router, "require_ha_primary_for_client_ops", lambda *_a, **_k: None
    )
    monkeypatch.setattr(client_templates_router, "get_feature_service", lambda: object())
    monkeypatch.setattr(
        client_templates_router.admin_notify_service, "send_config_create", lambda *_a, **_k: None
    )
    config = SimpleNamespace(
        id=55, client_name="ivanov", vpn_type=VpnType.wireguard, owner_id=owner.id, node_id=node.id
    )
    monkeypatch.setattr(client_templates_router, "apply_template", lambda *_a, **_k: config)
    monkeypatch.setattr("app.routers.configs._to_response", lambda *_a, **_k: {"id": 55})
    monkeypatch.setattr("app.routers.configs._viewer_visibility_policy", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "app.services.vpn_profile_visibility.resolve_openvpn_group_for_user",
        lambda *_a, **_k: None,
    )

    client_templates_router.apply_client_template(
        template.id,
        ClientTemplateApplyRequest(client_name="ivanov"),
        MagicMock(),
        db=db,
        current_user=actor,
    )

    row = db.query(UserActionLog).filter_by(action="client_template_apply").one()
    assert row.username == actor.username
    assert "ivanov" in (row.details or "")



@pytest.mark.parametrize(
    "fields",
    [
        {"traffic_limit_value": 100},
        {"traffic_limit_unit": "GB"},
        {"traffic_limit_value": 100, "traffic_limit_unit": "  "},
    ],
)
def test_create_schema_requires_limit_value_and_unit_together(fields):
    with pytest.raises(ValueError, match="Лимит трафика"):
        ClientTemplateCreate(name="L", vpn_type=VpnType.wireguard, **fields)


def test_patch_rejects_limit_value_without_unit(db):
    row = _template(db)

    with pytest.raises(HTTPException) as exc_info:
        client_templates_router.update_client_template(
            row.id, ClientTemplateUpdate(traffic_limit_value=5), MagicMock(), db=db, _=_ADMIN
        )

    assert exc_info.value.status_code == 400
    db.expire_all()
    assert db.get(ClientTemplate, row.id).traffic_limit_value is None


def test_patch_clearing_limit_value_clears_the_unit_too(db):
    row = _template(db, traffic_limit_value=10.0, traffic_limit_unit="gb")

    client_templates_router.update_client_template(
        row.id, ClientTemplateUpdate(traffic_limit_value=None), MagicMock(), db=db, _=_ADMIN
    )

    db.expire_all()
    stored = db.get(ClientTemplate, row.id)
    assert stored.traffic_limit_value is None
    assert stored.traffic_limit_unit is None


def test_apply_template_rejects_a_limit_without_unit(db, apply_setup):
    _node, owner, actor, template, adapter, queued = apply_setup
    template.traffic_limit_value = 100.0
    template.traffic_limit_unit = None
    db.commit()

    with pytest.raises(ValueError, match="Лимит трафика"):
        _apply(db, template, owner, actor)

    assert adapter.clients == set()
    db.expire_all()
    assert db.query(VpnConfig).count() == 0
