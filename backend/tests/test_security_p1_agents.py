"""Security fixes for node agent, env files, AZ-WARP paths and HA gate (p1-agents)."""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import Node, NodeStatus, NodeSyncGroup, User, UserRole
from app.routers import warper as warper_router
from app.services import warper as warper_service
from app.services.node_agent_provision import _write_env_updates
from app.services.security_bootstrap import validate_node_agent_key

OLD_KEY = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
NEW_KEY = "9f8e7d6c5b4a39281706f5e4d3c2b1a098765432"
WEAK_KEY = "adminpanelaz-node-key-2024"


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


@pytest.fixture()
def agent_main(monkeypatch, tmp_path):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    os.environ.pop("NODE_AGENT_ALLOWED_IPS", None)
    import node_agent.main as agent_main

    monkeypatch.setattr(agent_main, "_AUTH_FAILURES", {}, raising=False)
    monkeypatch.setattr(agent_main, "NODE_AGENT_ENV_FILE", tmp_path / "node_agent.env")
    monkeypatch.setattr(agent_main, "build_health_payload", lambda *_a, **_k: {})
    monkeypatch.setattr(agent_main, "is_awg2_installed", lambda: False)
    return agent_main


# ── SEC-agents-F1: chunked upload without Content-Length ──────────────────


def test_awg2_state_archive_rejects_oversized_chunked_body(agent_main, monkeypatch):
    monkeypatch.setattr(agent_main, "MAX_ARCHIVE_UPLOAD_BYTES", 1024)
    received: list[int] = []

    class FakeAwg2:
        def import_state_archive(self, data: bytes) -> None:
            received.append(len(data))

    monkeypatch.setattr(agent_main, "Awg2Service", FakeAwg2)

    def chunks():
        for _ in range(4):
            yield b"x" * 512

    response = TestClient(agent_main.app).post(
        "/awg2/state/archive",
        content=chunks(),
        headers={"X-Node-Key": agent_main.NODE_AGENT_API_KEY},
    )

    assert response.status_code == 413, response.text
    assert received == []


def test_awg2_state_archive_accepts_small_chunked_body(agent_main, monkeypatch):
    received: list[tuple[Path, bytes]] = []

    def fake_import(archive_path):
        path = Path(archive_path)
        received.append((path, path.read_bytes()))

    monkeypatch.setattr(
        agent_main.archive_import_lib, "import_awg2_state_archive_from_path", fake_import
    )

    def chunks():
        yield b"abc"
        yield b"def"

    response = TestClient(agent_main.app).post(
        "/awg2/state/archive",
        content=chunks(),
        headers={"X-Node-Key": agent_main.NODE_AGENT_API_KEY},
    )

    assert response.status_code == 200, response.text
    assert received[0][1] == b"abcdef"
    assert not received[0][0].exists()


# ── SEC-agents-F4: archive cap reduced ────────────────────────────────────


def test_archive_upload_cap_is_at_most_512_mib(agent_main):
    assert agent_main.MAX_ARCHIVE_UPLOAD_BYTES <= 512 * 1024 * 1024


# ── SEC-agents-F2: key strength in prod and per-IP lockout ────────────────


def test_production_rejects_low_entropy_long_node_key():
    with pytest.raises(SystemExit):
        validate_node_agent_key(WEAK_KEY, production=True)


def test_production_accepts_random_hex_node_key():
    validate_node_agent_key(NEW_KEY, production=True)


def test_agent_locks_out_source_after_repeated_wrong_keys(agent_main, monkeypatch):
    monkeypatch.setattr(agent_main, "AUTH_FAILURE_LIMIT", 3, raising=False)
    client = TestClient(agent_main.app)

    for _ in range(3):
        response = client.get("/health", headers={"X-Node-Key": "wrong-key"})
        assert response.status_code == 401

    blocked = client.get("/health", headers={"X-Node-Key": agent_main.NODE_AGENT_API_KEY})

    assert blocked.status_code == 429
    assert "Слишком много" in blocked.json()["detail"]


def test_agent_successful_auth_clears_failures(agent_main, monkeypatch):
    monkeypatch.setattr(agent_main, "AUTH_FAILURE_LIMIT", 3, raising=False)
    client = TestClient(agent_main.app)
    headers = {"X-Node-Key": agent_main.NODE_AGENT_API_KEY}

    for _ in range(2):
        assert client.get("/health", headers={"X-Node-Key": "wrong-key"}).status_code == 401
    assert client.get("/health", headers=headers).status_code == 200

    for _ in range(2):
        assert client.get("/health", headers={"X-Node-Key": "wrong-key"}).status_code == 401
    assert client.get("/health", headers=headers).status_code == 200


# ── SEC-agents-F8: rotation key strength and audit log ────────────────────


def test_prod_rotate_api_key_rejects_weak_key_and_keeps_old(agent_main, monkeypatch):
    monkeypatch.setattr(agent_main, "NODE_AGENT_MODE", "prod")
    monkeypatch.setattr(agent_main, "NODE_AGENT_API_KEY", OLD_KEY)
    env_file = agent_main.NODE_AGENT_ENV_FILE
    env_file.write_text(f"NODE_AGENT_API_KEY={OLD_KEY}\n", encoding="utf-8")

    response = TestClient(agent_main.app).post(
        "/system/rotate-api-key",
        json={"new_api_key": WEAK_KEY},
        headers={"X-Node-Key": OLD_KEY},
    )

    assert response.status_code == 400, response.text
    assert agent_main.NODE_AGENT_API_KEY == OLD_KEY
    assert env_file.read_text(encoding="utf-8") == f"NODE_AGENT_API_KEY={OLD_KEY}\n"


def test_rotate_api_key_logs_event_without_secret(agent_main, monkeypatch, caplog):
    monkeypatch.setattr(agent_main, "NODE_AGENT_API_KEY", OLD_KEY)
    env_file = agent_main.NODE_AGENT_ENV_FILE
    env_file.write_text(f"NODE_AGENT_API_KEY={OLD_KEY}\n", encoding="utf-8")

    with caplog.at_level(logging.INFO, logger="node_agent"):
        response = TestClient(agent_main.app).post(
            "/system/rotate-api-key",
            json={"new_api_key": NEW_KEY},
            headers={"X-Node-Key": OLD_KEY},
        )

    assert response.status_code == 200, response.text
    assert "API-ключ узла" in caplog.text
    assert NEW_KEY not in caplog.text
    assert OLD_KEY not in caplog.text


# ── SEC-agents-F3: node_agent.env writes are serialized ───────────────────


def test_env_updates_serialize_between_rotation_and_mtls_provision(agent_main, tmp_path, monkeypatch):
    import app.services.node_agent_provision as provision

    env_file = tmp_path / "node_agent.env"
    env_file.write_text("PLACEHOLDER=1\n", encoding="utf-8")
    monkeypatch.setattr(agent_main, "NODE_AGENT_ENV_FILE", env_file)
    monkeypatch.setattr(agent_main, "NODE_AGENT_API_KEY", OLD_KEY)

    a_in_write = threading.Event()
    b_written = threading.Event()
    real_agent_write = agent_main.atomic_write_text
    real_prov_write = provision.atomic_write_text

    def agent_write(path, text):
        a_in_write.set()
        b_written.wait(timeout=0.5)
        real_agent_write(path, text)

    def prov_write(path, text):
        real_prov_write(path, text)
        b_written.set()

    monkeypatch.setattr(agent_main, "atomic_write_text", agent_write)
    monkeypatch.setattr(provision, "atomic_write_text", prov_write)

    errors: list[BaseException] = []

    def rotate():
        try:
            agent_main._persist_api_key(NEW_KEY)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    def provision_mtls():
        try:
            _write_env_updates(env_file, {"NODE_AGENT_MTLS_ENABLED": "true"})
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    first = threading.Thread(target=rotate)
    first.start()
    assert a_in_write.wait(timeout=5)
    second = threading.Thread(target=provision_mtls)
    second.start()
    first.join(timeout=5)
    second.join(timeout=5)

    assert not errors
    text = env_file.read_text(encoding="utf-8")
    assert f"NODE_AGENT_API_KEY={NEW_KEY}" in text
    assert "NODE_AGENT_MTLS_ENABLED=true" in text


# ── SEC-OPS-F6: startup permission tightening ─────────────────────────────


def test_panel_startup_includes_agent_env_ddns_and_mtls_keys(tmp_path, monkeypatch):
    from app import main

    monkeypatch.setattr(
        "app.services.node_agent_env.node_agent_env_targets",
        lambda: [tmp_path / "node_agent.env"],
    )
    monkeypatch.setattr(
        "app.services.ddns_settings.ddns_config_path",
        lambda: tmp_path / "ddns.env",
    )
    monkeypatch.setattr(
        main,
        "settings",
        SimpleNamespace(
            node_agent_mtls_dir=tmp_path / "mtls",
            node_agent_mtls_client_key=str(tmp_path / "mtls" / "panel.key"),
            backup_root=tmp_path / "backups",
        ),
    )

    paths = [
        str(path)
        for path in main._startup_sensitive_paths(
            tmp_path, tmp_path / ".env", tmp_path / "adminpanel.db", tmp_path / "cidr.db"
        )
    ]

    assert str(tmp_path / "node_agent.env") in paths
    assert str(tmp_path / "backend" / "proxy_agent.env") in paths
    assert str(tmp_path / "ddns.env") in paths
    assert str(tmp_path / "mtls" / "panel.key") in paths
    assert str(tmp_path / "mtls" / "agent.key") in paths


def test_node_agent_startup_tightens_env_and_mtls_key(agent_main, tmp_path, monkeypatch):
    env_file = tmp_path / "node_agent.env"
    key_file = tmp_path / "agent.key"
    for path in (env_file, key_file):
        path.write_text("x", encoding="utf-8")
        path.chmod(0o644)
    monkeypatch.setattr(agent_main, "NODE_AGENT_ENV_FILE", env_file)
    monkeypatch.setattr(agent_main, "NODE_AGENT_MTLS_SERVER_KEY", str(key_file))
    monkeypatch.setattr(
        "app.services.node_agent_env.node_agent_env_targets", lambda: [env_file]
    )
    monkeypatch.setattr(
        "app.services.systemd_refresh.migrate_stale_systemd_units_on_startup",
        lambda *_args, **_kwargs: None,
    )

    async def run():
        async with agent_main._node_agent_lifespan(agent_main.app):
            pass

    asyncio.run(run())

    assert _mode(env_file) == 0o600
    assert _mode(key_file) == 0o600


def test_proxy_agent_startup_tightens_env_and_mtls_key(tmp_path, monkeypatch):
    monkeypatch.setenv("PROXY_AGENT_MODE", "dev")
    import proxy_agent.main as proxy_main

    env_file = tmp_path / "backend" / "proxy_agent.env"
    env_file.parent.mkdir(parents=True)
    key_file = tmp_path / "agent.key"
    for path in (env_file, key_file):
        path.write_text("x", encoding="utf-8")
        path.chmod(0o644)
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_SERVER_KEY", str(key_file))
    monkeypatch.setattr(proxy_main, "_agent_sensitive_paths", lambda: [env_file, key_file])
    monkeypatch.setattr(
        "app.services.systemd_refresh.migrate_stale_systemd_units_on_startup",
        lambda *_args, **_kwargs: None,
    )

    async def run():
        async with proxy_main._proxy_agent_lifespan(proxy_main.app):
            pass

    asyncio.run(run())

    assert _mode(env_file) == 0o600
    assert _mode(key_file) == 0o600


def test_proxy_agent_sensitive_paths_include_repo_env_and_key(tmp_path, monkeypatch):
    monkeypatch.setenv("PROXY_AGENT_MODE", "dev")
    import proxy_agent.main as proxy_main

    key_file = tmp_path / "agent.key"
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_SERVER_KEY", str(key_file))
    monkeypatch.setattr("app.services.node_update.resolve_repo_root", lambda: tmp_path)

    paths = [str(path) for path in proxy_main._agent_sensitive_paths()]

    assert str(tmp_path / "backend" / "proxy_agent.env") in paths
    assert str(key_file) in paths


# ── SEC-agents-F7: WG/OVPN config paths restricted ────────────────────────


@pytest.fixture()
def warper_roots(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "warper").mkdir(parents=True)
    monkeypatch.setattr(warper_service, "WARPER_CONFIG_ROOTS", (root, root / "warper"), raising=False)
    return root


def _warper_api_stub(calls: list[tuple[str, tuple]]):
    result = lambda *_args: SimpleNamespace(ok=True, data=None, message="OK")  # noqa: E731

    def record(name):
        def call(*args):
            calls.append((name, args))
            return result()

        return call

    return SimpleNamespace(
        set_mode_wg=record("set_mode_wg"),
        set_mode_openvpn=record("set_mode_openvpn"),
        forget_ovpn_credentials=record("forget_ovpn_credentials"),
    )


def test_warper_wg_rejects_path_outside_warper_dirs(warper_roots, tmp_path, monkeypatch):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))
    outside = tmp_path / "secret.conf"
    outside.write_text("[Interface]\n", encoding="utf-8")

    with pytest.raises(HTTPException) as exc:
        service.set_mode_wg(str(outside))

    assert exc.value.status_code == 400
    assert "root" in exc.value.detail
    assert calls == []


def test_warper_wg_rejects_traversal_and_wrong_suffix(warper_roots, monkeypatch):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))

    with pytest.raises(HTTPException) as traversal:
        service.set_mode_wg(str(warper_roots / ".." / "secret.conf"))
    with pytest.raises(HTTPException) as suffix:
        service.set_mode_wg(str(warper_roots / "client.txt"))

    assert traversal.value.status_code == 400
    assert suffix.value.status_code == 400
    assert calls == []


def test_warper_wg_rejects_symlink_escape(warper_roots, tmp_path, monkeypatch):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))
    outside = tmp_path / "outside.conf"
    outside.write_text("[Interface]\n", encoding="utf-8")
    link = warper_roots / "escape.conf"
    link.symlink_to(outside)

    with pytest.raises(HTTPException) as exc:
        service.set_mode_wg(str(link))

    assert exc.value.status_code == 400
    assert calls == []


def test_warper_wg_accepts_file_in_allowed_dir(warper_roots, monkeypatch):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))
    config = warper_roots / "client.conf"
    config.write_text("[Interface]\n", encoding="utf-8")

    result = service.set_mode_wg(str(config))

    assert result == {"message": "OK"}
    assert calls == [("set_mode_wg", (str(config.resolve()),))]


def test_warper_ovpn_rejects_path_outside_and_wrong_suffix(warper_roots, tmp_path, monkeypatch):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))
    outside = tmp_path / "outside.ovpn"
    outside.write_text("client\n", encoding="utf-8")
    wrong_suffix = warper_roots / "donor.conf"
    wrong_suffix.write_text("client\n", encoding="utf-8")

    with pytest.raises(HTTPException) as outside_exc:
        service.set_mode_openvpn(str(outside))
    with pytest.raises(HTTPException) as suffix_exc:
        service.set_mode_openvpn(str(wrong_suffix))
    with pytest.raises(HTTPException) as forget_exc:
        service.forget_ovpn_credentials(str(outside))

    assert outside_exc.value.status_code == 400
    assert suffix_exc.value.status_code == 400
    assert forget_exc.value.status_code == 400
    assert calls == []


def test_warper_ovpn_accepts_file_in_allowed_dir(warper_roots, monkeypatch):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))
    config = warper_roots / "warper" / "donor.ovpn"
    config.write_text("client\n", encoding="utf-8")

    result = service.set_mode_openvpn(str(config))

    assert result == {"message": "OK"}
    assert calls == [("set_mode_openvpn", (str(config.resolve()), None, None))]


# ── SEC-authz-F1: AZ-WARP mutations require HA primary ────────────────────


@pytest.fixture()
def ha_env():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    primary = Node(
        name="primary",
        host="10.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    replica = Node(
        name="replica",
        host="10.0.0.2",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        is_local=False,
        node_kind="vpn",
        status=NodeStatus.online,
        node_metadata="{}",
    )
    admin = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add_all([primary, replica, admin])
    db.commit()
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
    for node in (primary, replica, admin):
        db.refresh(node)
    try:
        yield SimpleNamespace(db=db, primary=primary, replica=replica, admin=admin)
    finally:
        db.close()
        engine.dispose()


@pytest.fixture()
def warper_client(ha_env, monkeypatch):
    adapter = MagicMock()
    adapter.get_warper_health.return_value = {"installed": True, "active": False}
    adapter.get_warper_domains_bundle.return_value = {"domains": [], "lists": {}, "user_text": ""}
    adapter.warper_toggle.return_value = {"message": "AZ-WARP переключён", "success": True}
    monkeypatch.setattr(warper_router, "get_active_adapter", lambda _db: adapter)
    app = FastAPI()
    app.include_router(warper_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: ha_env.db
    app.dependency_overrides[require_admin] = lambda: ha_env.admin

    def make(node):
        monkeypatch.setattr(warper_router, "get_active_node", lambda _db: node)
        return TestClient(app)

    return SimpleNamespace(client_for=make, adapter=adapter)


WARPER_MUTATIONS = [
    ("post", "/api/warper/toggle", {"json": {}}),
    ("post", "/api/warper/domains", {"json": {"domain": "example.com"}}),
    ("post", "/api/warper/domains/lists/gemini", {"json": {"enable": True}}),
    ("put", "/api/warper/domains/text", {"json": {"text": ""}}),
    ("delete", "/api/warper/domains/example.com", {}),
    ("post", "/api/warper/ip-ranges", {"json": {"cidr": "10.224.0.0/24"}}),
    ("put", "/api/warper/ip-ranges/text", {"json": {"text": ""}}),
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


@pytest.mark.parametrize(("method", "path", "kwargs"), WARPER_MUTATIONS)
def test_warper_mutation_on_ha_replica_is_forbidden(warper_client, ha_env, method, path, kwargs):
    client = warper_client.client_for(ha_env.replica)

    response = getattr(client, method)(path, **kwargs)

    assert response.status_code == 403, response.text
    assert "replica" in response.json()["detail"]
    assert not warper_client.adapter.method_calls


def test_warper_mutation_on_ha_primary_still_works(warper_client, ha_env):
    client = warper_client.client_for(ha_env.primary)

    response = client.post("/api/warper/toggle", json={"enable": True})

    assert response.status_code == 200, response.text
    warper_client.adapter.warper_toggle.assert_called_once()


def test_warper_read_stays_available_on_ha_replica(warper_client, ha_env):
    client = warper_client.client_for(ha_env.replica)

    response = client.get("/api/warper/domains")

    assert response.status_code == 200, response.text
