"""Теги конфигураций: контракт CRUD и назначения (core-02-F15).

Теги управляют массовыми операциями (`configs_bulk`), поэтому их контракт
закреплён отдельно: теги и конфиги других узлов не видны, ошибки — русские 400/404.
Роутер тестов не меняется — это as-is пины текущего поведения.
"""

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
from app.models import (
    ConfigTag,
    Node,
    NodeStatus,
    NodeSyncGroup,
    User,
    UserActionLog,
    UserRole,
    VpnConfig,
    VpnConfigTagLink,
    VpnType,
)
from app.routers import config_tags as config_tags_router
from app.services.config_tags import resolve_config_ids_by_tags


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


def _node(db, name: str) -> Node:
    node = Node(
        name=name,
        host=f"{name}.example",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _config(db, node: Node, owner: User, client_name: str) -> VpnConfig:
    config = VpnConfig(
        node_id=node.id,
        client_name=client_name,
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


@pytest.fixture()
def env(db):
    active = _node(db, "active")
    other = _node(db, "other")
    owner = User(username="ivan", password_hash="x", role=UserRole.user, is_active=True)
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([owner, admin])
    db.commit()
    db.refresh(owner)
    db.refresh(admin)
    return SimpleNamespace(
        active=active,
        other=other,
        owner=owner,
        admin=admin,
        config=_config(db, active, owner, "ivanov"),
        other_config=_config(db, other, owner, "petrov"),
    )


@pytest.fixture()
def client(db, env, monkeypatch):
    monkeypatch.setattr(config_tags_router, "get_active_node", lambda _db: env.active)
    app = FastAPI()
    app.include_router(config_tags_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: env.admin
    return TestClient(app)


def _tag(db, node: Node, name: str, color: str | None = "#6366f1") -> ConfigTag:
    tag = ConfigTag(node_id=node.id, name=name, color=color)
    db.add(tag)
    db.commit()
    db.refresh(tag)
    return tag


# ── CRUD ─────────────────────────────────────────────────────────────────


def test_list_returns_only_active_node_tags_sorted_by_name(client, db, env):
    _tag(db, env.active, "zebra")
    _tag(db, env.active, "alpha")
    _tag(db, env.other, "foreign")

    response = client.get("/api/config-tags")

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == ["alpha", "zebra"]


def test_list_counts_configs_per_tag(client, db, env):
    tag = _tag(db, env.active, "vip")
    db.add(VpnConfigTagLink(vpn_config_id=env.config.id, tag_id=tag.id))
    db.commit()

    response = client.get("/api/config-tags")

    assert response.status_code == 200, response.text
    assert response.json() == [
        {"id": tag.id, "name": "vip", "color": "#6366f1", "config_count": 1}
    ]


def test_create_returns_201_and_strips_name(client):
    response = client.post("/api/config-tags", json={"name": "  vip  ", "color": "#ff0000"})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == "vip"
    assert body["color"] == "#ff0000"
    assert body["config_count"] == 0


def test_create_duplicate_name_is_400(client):
    assert client.post("/api/config-tags", json={"name": "vip"}).status_code == 201

    response = client.post("/api/config-tags", json={"name": "vip"})

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Тег с таким именем уже существует"


def test_create_same_name_on_another_node_is_allowed(client, db, env):
    _tag(db, env.other, "vip")

    response = client.post("/api/config-tags", json={"name": "vip"})

    assert response.status_code == 201, response.text


def test_update_renames_tag(client, db, env):
    tag = _tag(db, env.active, "vip")

    response = client.patch(f"/api/config-tags/{tag.id}", json={"name": "gold", "color": "#00ff00"})

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "gold"
    assert response.json()["color"] == "#00ff00"


def test_update_to_duplicate_name_is_400(client, db, env):
    _tag(db, env.active, "vip")
    other = _tag(db, env.active, "gold")

    response = client.patch(f"/api/config-tags/{other.id}", json={"name": "vip"})

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Тег с таким именем уже существует"


def test_update_of_another_node_tag_is_404(client, db, env):
    foreign = _tag(db, env.other, "vip")

    response = client.patch(f"/api/config-tags/{foreign.id}", json={"name": "gold"})

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Тег не найден"


def test_delete_removes_tag_and_its_links(client, db, env):
    tag = _tag(db, env.active, "vip")
    db.add(VpnConfigTagLink(vpn_config_id=env.config.id, tag_id=tag.id))
    db.commit()

    response = client.delete(f"/api/config-tags/{tag.id}")

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Тег удалён"
    db.expire_all()
    assert db.get(ConfigTag, tag.id) is None
    assert db.query(VpnConfigTagLink).filter(VpnConfigTagLink.tag_id == tag.id).count() == 0


def test_delete_of_another_node_tag_is_404(client, db, env):
    foreign = _tag(db, env.other, "vip")

    response = client.delete(f"/api/config-tags/{foreign.id}")

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Тег не найден"


# ── Назначение тегов конфигу ──────────────────────────────────────────────


def test_assign_replaces_previous_tags(client, db, env):
    first = _tag(db, env.active, "first")
    second = _tag(db, env.active, "second")
    db.add(VpnConfigTagLink(vpn_config_id=env.config.id, tag_id=first.id))
    db.commit()

    response = client.put(f"/api/config-tags/configs/{env.config.id}/tags", json={"tag_ids": [second.id]})

    assert response.status_code == 200, response.text
    assert [item["name"] for item in response.json()] == ["second"]
    links = db.query(VpnConfigTagLink).filter(VpnConfigTagLink.vpn_config_id == env.config.id).all()
    assert [link.tag_id for link in links] == [second.id]


def test_assign_empty_list_clears_tags(client, db, env):
    tag = _tag(db, env.active, "vip")
    db.add(VpnConfigTagLink(vpn_config_id=env.config.id, tag_id=tag.id))
    db.commit()

    response = client.put(f"/api/config-tags/configs/{env.config.id}/tags", json={"tag_ids": []})

    assert response.status_code == 200, response.text
    assert response.json() == []
    assert db.query(VpnConfigTagLink).filter(VpnConfigTagLink.vpn_config_id == env.config.id).count() == 0


def test_assign_unknown_tag_is_400_and_keeps_existing_links(client, db, env):
    tag = _tag(db, env.active, "vip")
    db.add(VpnConfigTagLink(vpn_config_id=env.config.id, tag_id=tag.id))
    db.commit()

    response = client.put(
        f"/api/config-tags/configs/{env.config.id}/tags", json={"tag_ids": [tag.id, 999999]}
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Один или несколько тегов не найдены"
    links = db.query(VpnConfigTagLink).filter(VpnConfigTagLink.vpn_config_id == env.config.id).all()
    assert [link.tag_id for link in links] == [tag.id]


def test_assign_tag_of_another_node_is_400(client, db, env):
    foreign = _tag(db, env.other, "vip")

    response = client.put(
        f"/api/config-tags/configs/{env.config.id}/tags", json={"tag_ids": [foreign.id]}
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Один или несколько тегов не найдены"


def test_assign_to_another_node_config_is_404(client, db, env):
    tag = _tag(db, env.active, "vip")

    response = client.put(
        f"/api/config-tags/configs/{env.other_config.id}/tags", json={"tag_ids": [tag.id]}
    )

    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Конфигурация не найдена"


def test_update_reports_config_count_of_the_tag(client, db, env):
    tag = _tag(db, env.active, "vip")
    db.add(VpnConfigTagLink(vpn_config_id=env.config.id, tag_id=tag.id))
    db.commit()

    response = client.patch(f"/api/config-tags/{tag.id}", json={"color": "#123456"})

    assert response.status_code == 200, response.text
    assert response.json()["config_count"] == 1


# ── HA: запись только на primary ──────────────────────────────────────────


def _make_ha_group(db, primary: Node, replica: Node) -> None:
    db.add(
        NodeSyncGroup(
            name="main",
            shared_domain="vpn.example.com",
            primary_node_id=primary.id,
            replica_node_ids=f"[{replica.id}]",
            sync_mode="auto",
        )
    )
    db.commit()


def _activate(monkeypatch, node: Node) -> None:
    monkeypatch.setattr(config_tags_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr("app.services.node_manager.get_active_node", lambda _db: node)


def test_mutating_tags_on_ha_replica_is_forbidden(client, db, env, monkeypatch):
    _make_ha_group(db, env.active, env.other)
    _activate(monkeypatch, env.other)
    replica_tag = _tag(db, env.other, "vip")

    create = client.post("/api/config-tags", json={"name": "new"})
    update = client.patch(f"/api/config-tags/{replica_tag.id}", json={"name": "gold"})
    delete = client.delete(f"/api/config-tags/{replica_tag.id}")
    assign = client.put(
        f"/api/config-tags/configs/{env.other_config.id}/tags", json={"tag_ids": []}
    )

    for response in (create, update, delete, assign):
        assert response.status_code == 403, response.text
        assert "replica" in response.json()["detail"]
    db.expire_all()
    assert db.get(ConfigTag, replica_tag.id) is not None
    assert db.get(ConfigTag, replica_tag.id).name == "vip"


def test_list_tags_stays_readable_on_ha_replica(client, db, env, monkeypatch):
    _make_ha_group(db, env.active, env.other)
    _activate(monkeypatch, env.other)
    primary_tag = _tag(db, env.active, "vip")
    _tag(db, env.other, "replica-only")

    response = client.get("/api/config-tags")

    assert response.status_code == 200, response.text
    assert response.json() == [
        {"id": primary_tag.id, "name": "vip", "color": "#6366f1", "config_count": 0}
    ]


def test_mutating_tags_on_ha_primary_still_works(client, db, env, monkeypatch):
    _make_ha_group(db, env.active, env.other)
    _activate(monkeypatch, env.active)

    response = client.post("/api/config-tags", json={"name": "vip"})

    assert response.status_code == 201, response.text


def test_tag_mutations_write_action_log(client, db, env):
    created = client.post("/api/config-tags", json={"name": "vip"})
    assert created.status_code == 201, created.text
    tag_id = created.json()["id"]
    assert client.patch(f"/api/config-tags/{tag_id}", json={"name": "gold"}).status_code == 200
    assert (
        client.put(
            f"/api/config-tags/configs/{env.config.id}/tags", json={"tag_ids": [tag_id]}
        ).status_code
        == 200
    )
    assert client.delete(f"/api/config-tags/{tag_id}").status_code == 200

    db.expire_all()
    rows = db.query(UserActionLog).order_by(UserActionLog.id.asc()).all()
    assert [row.action for row in rows] == [
        "config_tag_create",
        "config_tag_update",
        "config_tag_assign",
        "config_tag_delete",
    ]
    assert all(row.user_id == env.admin.id and row.username == env.admin.username for row in rows)
    assert "vip" in rows[0].details
    assert f"config={env.config.id}" in rows[2].details
    assert "gold" in rows[3].details


# ── Область тегов в массовых операциях ───────────────────────────────────


def test_resolve_by_tags_intersects_explicit_config_ids(db, env):
    """Selection plus tag filter must not expand to hidden clients with the tag."""
    tag = _tag(db, env.active, "vip")
    selected = env.config
    other_with_tag = _config(db, env.active, env.owner, "petrov")
    hidden_with_tag = _config(db, env.active, env.owner, "sidorov")
    db.add_all(
        [
            VpnConfigTagLink(vpn_config_id=selected.id, tag_id=tag.id),
            VpnConfigTagLink(vpn_config_id=other_with_tag.id, tag_id=tag.id),
            VpnConfigTagLink(vpn_config_id=hidden_with_tag.id, tag_id=tag.id),
        ]
    )
    db.commit()

    assert resolve_config_ids_by_tags(
        db, env.active.id, [tag.id], base_config_ids=[selected.id]
    ) == [selected.id]
    assert resolve_config_ids_by_tags(db, env.active.id, [tag.id]) == sorted(
        [selected.id, other_with_tag.id, hidden_with_tag.id]
    )


def test_tag_mutations_log_resolved_client_ip(client, db, env, monkeypatch):
    import app.config as config_module

    monkeypatch.setattr(
        config_module,
        "get_settings",
        lambda: SimpleNamespace(trusted_proxy_ip_list=["testclient"]),
    )
    headers = {"X-Forwarded-For": "198.51.100.7, 203.0.113.5"}

    created = client.post("/api/config-tags", json={"name": "vip"}, headers=headers)
    assert created.status_code == 201, created.text
    tag_id = created.json()["id"]
    assert (
        client.patch(f"/api/config-tags/{tag_id}", json={"name": "gold"}, headers=headers).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/config-tags/configs/{env.config.id}/tags",
            json={"tag_ids": [tag_id]},
            headers=headers,
        ).status_code
        == 200
    )
    assert client.delete(f"/api/config-tags/{tag_id}", headers=headers).status_code == 200

    db.expire_all()
    rows = db.query(UserActionLog).order_by(UserActionLog.id.asc()).all()
    assert [row.remote_addr for row in rows] == ["203.0.113.5"] * 4
