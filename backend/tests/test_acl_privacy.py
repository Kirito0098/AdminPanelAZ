"""ACL privacy: grants, enumeration 404, node scrub, settings redaction, owner PII."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    AdminPanelNotification,
    User,
    UserConfigAccess,
    UserRole,
    VpnType,
)
from app.routers import client_portal as portal_router
from app.routers import configs as configs_router
from app.routers import nodes as nodes_router
from app.routers import settings as settings_router
from app.routers.tg_mini import configs as mini_configs
from app.routers.tg_mini import helpers as mini_helpers
from app.routers.tg_mini import settings as mini_settings
from app.schemas import VpnConfigResponse
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.config_access import (
    _grant_matches,
    matches_user_config_grant,
    migrate_grants_to_explicit_prefix,
    revert_grant_prefix_rewrite,
)


class _FakeGrantQuery:
    def __init__(self, grants: list[str]):
        self._grants = grants

    def filter_by(self, **_kwargs):
        return self

    def all(self):
        return [SimpleNamespace(config_group=g) for g in self._grants]


class _FakeDb:
    def __init__(self, grants: list[str] | None = None):
        self.grants = grants or []

    def query(self, *models):
        model = models[0] if models else None
        name = getattr(model, "__name__", str(model))
        if "UserConfigAccess" in name or name.endswith("UserConfigAccess"):
            return _FakeGrantQuery(self.grants)
        return _FakeGrantQuery([])


# --- C3 grants ---


def test_grant_ivan_does_not_match_ivanov():
    assert _grant_matches("ivanov", "ivan") is False
    assert matches_user_config_grant(_FakeDb(["ivan"]), 1, "ivanov") is False


def test_grant_ivan_matches_exact_and_base_n():
    assert _grant_matches("ivan", "ivan") is True
    assert _grant_matches("ivan-2", "ivan") is True
    assert _grant_matches("ivan-20", "ivan") is True
    assert _grant_matches("ivan-1", "ivan") is False
    assert _grant_matches("ivan-21", "ivan") is False


def test_grant_explicit_star_is_prefix():
    assert _grant_matches("ivanov", "ivan*") is True
    assert _grant_matches("ivan-2", "ivan*") is True
    assert _grant_matches("petr", "ivan*") is False
    assert _grant_matches("ivan", "*") is False


@pytest.fixture()
def acl_db():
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


def _acl_user(db, username: str) -> User:
    user = User(username=username, password_hash="x", role=UserRole.user)
    db.add(user)
    db.flush()
    return user


def _acl_grants(db, user_id: int) -> list[str]:
    return sorted(r.config_group for r in db.query(UserConfigAccess).filter_by(user_id=user_id).all())


def test_migrate_grants_keeps_grants_and_sets_marker(acl_db):
    """The marker alone preserves access: the matcher keeps exact + base-N semantics."""
    user = _acl_user(acl_db, "grantee")
    acl_db.add(UserConfigAccess(user_id=user.id, config_group="ivan"))
    acl_db.add(UserConfigAccess(user_id=user.id, config_group="fam*"))
    acl_db.commit()

    assert migrate_grants_to_explicit_prefix(acl_db) == 0
    assert _acl_grants(acl_db, user.id) == ["fam*", "ivan"]
    assert _get_setting(acl_db, "config_access_explicit_prefix", "") == "1"
    assert migrate_grants_to_explicit_prefix(acl_db) == 0
    assert _acl_grants(acl_db, user.id) == ["fam*", "ivan"]


def test_revert_grant_prefix_rewrite_restores_names_and_posts_one_bell(acl_db):
    user = _acl_user(acl_db, "grantee")
    _set_setting(acl_db, "config_access_explicit_prefix", "1")
    acl_db.add(UserConfigAccess(user_id=user.id, config_group="ivan*"))
    acl_db.add(UserConfigAccess(user_id=user.id, config_group="fam*"))
    acl_db.commit()

    assert revert_grant_prefix_rewrite(acl_db) == 2
    assert _acl_grants(acl_db, user.id) == ["fam", "ivan"]
    assert _get_setting(acl_db, "config_access_prefix_rewrite_reverted", "") == "1"

    rows = acl_db.query(AdminPanelNotification).all()
    assert len(rows) == 1
    assert rows[0].category == "security"
    assert rows[0].level == "warning"
    assert "grantee" in rows[0].message
    assert "ivan* → ivan" in rows[0].message
    assert "fam* → fam" in rows[0].message

    assert revert_grant_prefix_rewrite(acl_db) == 0
    assert acl_db.query(AdminPanelNotification).count() == 1
    assert _acl_grants(acl_db, user.id) == ["fam", "ivan"]


def test_revert_grant_prefix_rewrite_keeps_manual_prefix_on_fresh_install(acl_db):
    """A fresh install never ran the old rewrite: grants typed with ``*`` stay as they are."""
    user = _acl_user(acl_db, "grantee")
    acl_db.add(UserConfigAccess(user_id=user.id, config_group="team*"))
    acl_db.commit()

    assert revert_grant_prefix_rewrite(acl_db) == 0
    assert _acl_grants(acl_db, user.id) == ["team*"]
    assert _get_setting(acl_db, "config_access_prefix_rewrite_reverted", "") == "1"
    assert acl_db.query(AdminPanelNotification).count() == 0

    migrate_grants_to_explicit_prefix(acl_db)
    assert revert_grant_prefix_rewrite(acl_db) == 0
    assert _acl_grants(acl_db, user.id) == ["team*"]


def test_revert_grant_prefix_rewrite_merges_duplicate_name(acl_db):
    user = _acl_user(acl_db, "grantee")
    _set_setting(acl_db, "config_access_explicit_prefix", "1")
    acl_db.add(UserConfigAccess(user_id=user.id, config_group="Ivan"))
    acl_db.add(UserConfigAccess(user_id=user.id, config_group="ivan*"))
    acl_db.commit()

    assert revert_grant_prefix_rewrite(acl_db) == 1
    assert _acl_grants(acl_db, user.id) == ["Ivan"]
    assert acl_db.query(AdminPanelNotification).count() == 1


# --- C1 / C2 nodes ---


def test_active_node_response_scrubs_host_for_user(monkeypatch):
    node = SimpleNamespace(
        id=1,
        name="n1",
        host="203.0.113.10",
        port=9100,
        status="online",
        is_local=True,
        transport="https",
        mtls_enabled=False,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
        last_seen_at=None,
        version=None,
        node_kind="vpn",
        agent_version=None,
        ssh_host="203.0.113.10",
        ssh_port=22,
        ssh_username="root",
        ssh_private_key_encrypted="x",
        ssh_remote_agent_host="127.0.0.1",
        ssh_remote_agent_port=9100,
        destination_ip="203.0.113.10",
        node_metadata="{}",
        panel_url=None,
        linked_vpn_node_id=None,
        portal_label=None,
    )
    monkeypatch.setattr(nodes_router, "build_ha_node_context", lambda *_a, **_k: None)
    user = SimpleNamespace(role=UserRole.user)
    resp = nodes_router._active_node_response(MagicMock(), node, user)
    assert resp.node.host == "hidden"
    assert resp.node.port == 1
    assert resp.node.ssh_host is None
    assert resp.node.destination_ip is None


# --- C4 enumeration ---


_NOT_FOUND = "Конфигурация не найдена"


def test_get_config_foreign_and_missing_same_404(monkeypatch):
    foreign = SimpleNamespace(id=9, owner_id=99, client_name="secret", vpn_type=VpnType.wireguard)
    user = SimpleNamespace(id=2, role=UserRole.user)
    monkeypatch.setattr(configs_router, "_get_config_for_active_node", lambda *_a: foreign)
    monkeypatch.setattr(configs_router, "_can_access_config", lambda *_a: False)

    with pytest.raises(HTTPException) as foreign_exc:
        configs_router.get_config(9, True, MagicMock(), user)
    monkeypatch.setattr(configs_router, "_get_config_for_active_node", lambda *_a: None)
    with pytest.raises(HTTPException) as missing_exc:
        configs_router.get_config(9, True, MagicMock(), user)

    assert foreign_exc.value.status_code == 404
    assert missing_exc.value.status_code == 404
    assert foreign_exc.value.detail == missing_exc.value.detail == _NOT_FOUND


def test_update_delete_foreign_config_is_404_not_403(monkeypatch):
    foreign = SimpleNamespace(id=9, owner_id=99, client_name="secret", vpn_type=VpnType.wireguard)
    user = SimpleNamespace(id=2, role=UserRole.user, can_manage_configs=True, username="u")
    monkeypatch.setattr(configs_router, "_get_config_for_active_node", lambda *_a: foreign)
    monkeypatch.setattr(configs_router, "_can_access_config", lambda *_a: False)

    with pytest.raises(HTTPException) as upd:
        configs_router.update_config(9, MagicMock(), MagicMock(), user)
    with pytest.raises(HTTPException) as dele:
        configs_router.delete_config(9, MagicMock(), MagicMock(), user)

    assert upd.value.status_code == 404
    assert dele.value.status_code == 404
    assert upd.value.detail == dele.value.detail == _NOT_FOUND


def test_mini_helper_foreign_config_is_404(monkeypatch):
    foreign = SimpleNamespace(id=9, owner_id=99, client_name="secret")
    user = SimpleNamespace(id=2, role=UserRole.user)
    monkeypatch.setattr(
        mini_helpers,
        "get_active_node",
        lambda _db: SimpleNamespace(id=1),
        raising=False,
    )
    # Patch inside the function's import path
    import app.services.node_manager as nm

    monkeypatch.setattr(nm, "get_active_node", lambda _db: SimpleNamespace(id=1))

    class _CfgQ:
        def filter(self, *_a, **_k):
            return self

        def first(self):
            return foreign

    monkeypatch.setattr(MagicMock(), "query", lambda *_a: _CfgQ())
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = foreign
    monkeypatch.setattr(
        "app.services.config_access.can_view_config",
        lambda *_a: False,
    )

    with pytest.raises(HTTPException) as exc:
        mini_helpers._get_accessible_config(db, 9, user)
    assert exc.value.status_code == 404
    assert exc.value.detail == _NOT_FOUND


def test_portal_foreign_client_is_404(monkeypatch):
    configs = [SimpleNamespace(owner_id=1, client_name="alice")]
    monkeypatch.setattr(portal_router, "_configs_for_client", lambda *_a: configs)

    with pytest.raises(HTTPException) as exc:
        portal_router._assert_can_manage_client(
            SimpleNamespace(id=2, role=UserRole.user), MagicMock(), "alice"
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == "Клиент не найден"


# --- C5 / C6 settings redaction ---


def test_get_settings_hides_antizapret_path_for_user(monkeypatch):
    monkeypatch.setattr(
        settings_router,
        "get_active_adapter",
        lambda _db: SimpleNamespace(read_file=lambda *_a, **_k: ""),
    )
    monkeypatch.setattr(
        settings_router,
        "_read_config_files_parallel",
        lambda *_a, **_k: {
            "include-hosts.txt": "h",
            "exclude-hosts.txt": "h",
            "include-ips.txt": "h",
            "exclude-ips.txt": "h",
            "allow-ips.txt": "h",
        },
    )
    monkeypatch.setattr(
        settings_router,
        "get_active_node",
        lambda _db: SimpleNamespace(id=1, name="local"),
    )
    monkeypatch.setattr(
        settings_router,
        "get_node_antizapret_path",
        lambda _db: "/secret/antizapret",
    )
    user = SimpleNamespace(
        role=SimpleNamespace(value="user"),
        theme="dark",
        timezone="",
        noc_daily_time="",
        noc_weekly_dow="",
        noc_weekly_time="",
    )
    resp = settings_router.get_settings(user, MagicMock())
    assert resp.antizapret_path == ""
    assert resp.include_hosts == ""


def test_mini_notify_hides_admin_fields_for_user(monkeypatch):
    full = SimpleNamespace(
        telegram_id="1",
        recipient_user_ids=[1, 2],
        notify_enabled=True,
        bot_token_set=True,
        events=[],
        groups=[],
        node_offline_grace_seconds=999,
    )
    monkeypatch.setattr(mini_settings, "_admin_notify_settings_response", lambda *_a: full)
    user = SimpleNamespace(
        id=5,
        role=UserRole.user,
        merged_tg_notify_events=lambda: {},
    )
    resp = mini_settings._mini_notify_settings_response(MagicMock(), user)
    assert resp.bot_token_set is False
    assert resp.notify_enabled is False
    assert resp.node_offline_grace_seconds == 0
    assert resp.recipient_user_ids == []


# --- C7 owner PII ---


def test_to_response_hides_owner_username_from_grantee(monkeypatch):
    owner = SimpleNamespace(id=1, username="alice")
    viewer = SimpleNamespace(id=2, role=UserRole.user)
    config = SimpleNamespace(
        id=10,
        client_name="alice",
        vpn_type=VpnType.wireguard,
        owner_id=1,
        cert_expire_days=None,
        cert_expires_at=None,
        expires_at=None,
        description=None,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
        sync_group_id=None,
    )

    class _UQ:
        def filter(self, *_a, **_k):
            return self

        def first(self):
            return owner

    db = MagicMock()
    db.query.return_value = _UQ()
    monkeypatch.setattr(configs_router, "_ha_info_for_config", lambda *_a: None)

    resp = configs_router._to_response(config, db, viewer=viewer)
    assert isinstance(resp, VpnConfigResponse)
    assert resp.owner_username is None
    assert resp.owner_id is None

    owner_viewer = SimpleNamespace(id=1, role=UserRole.user)
    own = configs_router._to_response(config, db, viewer=owner_viewer)
    assert own.owner_username == "alice"
    assert own.owner_id == 1


def test_mini_configs_hide_owner_pii_for_grantee(monkeypatch):
    owner = SimpleNamespace(id=1, username="alice", telegram_id="999")
    other = SimpleNamespace(
        id=10,
        client_name="alice",
        vpn_type=VpnType.wireguard,
        owner_id=1,
        owner=owner,
    )
    mine = SimpleNamespace(
        id=11,
        client_name="bob",
        vpn_type=VpnType.wireguard,
        owner_id=2,
        owner=SimpleNamespace(id=2, username="bob", telegram_id="111"),
    )
    viewer = SimpleNamespace(id=2, role=UserRole.user)
    monkeypatch.setattr(mini_configs, "get_active_node", lambda _db: SimpleNamespace(id=1))
    monkeypatch.setattr(
        "app.services.config_access.list_accessible_configs",
        lambda *_a: [other, mine],
    )
    monkeypatch.setattr(
        mini_configs,
        "resolve_effective_visible_vpn_profiles",
        lambda *_a: {},
    )
    monkeypatch.setattr(mini_configs, "can_create_vpn_type", lambda *_a: True)

    db = MagicMock()
    db.query.return_value.filter.return_value.options.return_value = MagicMock()
    payload = mini_configs.mini_configs(viewer, db)
    by_id = {c["id"]: c for c in payload["configs"]}
    assert by_id[10]["owner_username"] is None
    assert by_id[10]["owner_telegram_linked"] is False
    assert by_id[11]["owner_username"] == "bob"
    assert by_id[11]["owner_telegram_linked"] is True
