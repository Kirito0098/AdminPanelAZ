"""Node agent security: streamed uploads, key strength, lockout, rotation and env permissions."""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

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


@pytest.mark.parametrize(("key", "valid"), [(WEAK_KEY, False), (NEW_KEY, True)])
def test_production_node_key_strength(key, valid):
    if valid:
        validate_node_agent_key(key, production=True)
    else:
        with pytest.raises(SystemExit):
            validate_node_agent_key(key, production=True)


def test_agent_locks_out_source_after_repeated_wrong_keys(agent_main, monkeypatch):
    monkeypatch.setattr(agent_main, "AUTH_FAILURE_LIMIT", 3, raising=False)
    client = TestClient(agent_main.app)

    for _ in range(3):
        response = client.get("/health", headers={"X-Node-Key": "wrong-key"})
        assert response.status_code == 401

    blocked = client.get("/health", headers={"X-Node-Key": agent_main.NODE_AGENT_API_KEY})

    assert blocked.status_code == 429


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
    assert caplog.records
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