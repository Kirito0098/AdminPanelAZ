from __future__ import annotations

import asyncio
import concurrent.futures
import fcntl
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


class _FakeRequest:
    def __init__(self, disconnected_after: int | None = None):
        self.calls = 0
        self.disconnected_after = disconnected_after

    async def is_disconnected(self) -> bool:
        self.calls += 1
        return self.disconnected_after is not None and self.calls >= self.disconnected_after


async def _collect_sse(response):
    events = []
    async for chunk in response.body_iterator:
        text = chunk.decode() if isinstance(chunk, bytes) else chunk
        for line in text.splitlines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


@pytest.fixture()
def agent_main(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.delenv("NODE_AGENT_ALLOWED_IPS", raising=False)
    import node_agent.main as agent_main

    monkeypatch.setattr(agent_main, "NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.setattr(agent_main, "NODE_AGENT_ALLOWED_IPS", [])
    monkeypatch.setattr(agent_main, "_AUTH_FAILURES", {})
    return agent_main


@pytest.fixture()
def no_mutation_file_lock(monkeypatch):
    monkeypatch.delenv("NODE_AGENT_STATE_DIR", raising=False)


def _headers(agent_main):
    return {"X-Node-Key": agent_main.NODE_AGENT_API_KEY}


def test_node_agent_rejects_non_ascii_key_and_counts_failure(agent_main, monkeypatch):
    monkeypatch.setattr(agent_main, "AUTH_FAILURE_LIMIT", 2)
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    first = client.get("/health", headers=[(b"X-Node-Key", b"\xe4\xe4\xe4")])
    second = client.get("/health", headers=[(b"X-Node-Key", b"\xe4\xe4\xe4")])
    blocked = client.get("/health", headers=_headers(agent_main))

    assert first.status_code == 401
    assert second.status_code == 401
    assert blocked.status_code == 429
    assert "Слишком много" in blocked.json()["detail"]


def test_node_agent_docs_and_openapi_are_disabled(agent_main):
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_policy_permission_403_detail_is_distinct_from_allowlist(agent_main, monkeypatch):
    def deny(*_args, **_kwargs):
        raise PermissionError("read-only")

    monkeypatch.setattr(agent_main, "update_antizapret_settings", deny)
    monkeypatch.setattr(agent_main, "ANTIZAPRET_PATH", Path("/tmp/antizapret"))
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.put(
        "/routing/antizapret-settings",
        json={"openvpn_host": "vpn.example.com"},
        headers=_headers(agent_main),
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "Нет прав на запись"


def test_tuning_and_mtu_mutations_do_not_lose_each_other(agent_main, monkeypatch, no_mutation_file_lock):
    class FakeService:
        def __init__(self):
            self.state = {}

        def apply_openvpn_tuning(self, *, duplicate, logs):
            snapshot = dict(self.state)
            time.sleep(0.05)
            snapshot.update({"duplicate": duplicate, "logs": logs})
            self.state = snapshot
            return {}

        def apply_mtu(self, *, openvpn_mtu, wireguard_mtu):
            snapshot = dict(self.state)
            time.sleep(0.05)
            snapshot.update({"openvpn": openvpn_mtu, "wireguard": wireguard_mtu})
            self.state = snapshot
            return {}

    service = FakeService()
    monkeypatch.setattr(agent_main, "service", service)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        tuning = pool.submit(
            agent_main.apply_openvpn_tuning,
            agent_main.OpenVpnTuningPayload(duplicate=True, logs=False),
            None,
        )
        mtu = pool.submit(
            agent_main.apply_openvpn_mtu,
            agent_main.OpenVpnMtuPayload(openvpn=1380, wireguard=1340),
            None,
        )
        tuning.result(timeout=5)
        mtu.result(timeout=5)

    assert service.state["duplicate"] is True
    assert service.state["openvpn"] == 1380
    assert service.state["wireguard"] == 1340


def test_mutation_lock_uses_state_dir_file(agent_main, monkeypatch, tmp_path):
    monkeypatch.setenv("NODE_AGENT_STATE_DIR", str(tmp_path))

    with agent_main._agent_mutation_lock():
        lock_file = tmp_path / "agent-mutations.lock"
        assert lock_file.is_file()
        with lock_file.open("a+", encoding="utf-8") as handle:
            with pytest.raises(BlockingIOError):
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_awg2_install_stream_times_out_silent_process_and_releases_lock(
    agent_main, monkeypatch, tmp_path
):
    lock_path = tmp_path / "awg2-install.lock"
    monkeypatch.setattr(agent_main.awg2_lib, "AWG2_INSTALL_LOCK", lock_path)
    monkeypatch.setattr(
        agent_main.awg2_lib,
        "build_install_argv",
        lambda *_args, **_kwargs: ["bash", "-c", "sleep 30"],
    )
    monkeypatch.setattr(agent_main, "SSE_STREAM_DEADLINE_SECONDS", 0.3)
    monkeypatch.setattr(agent_main, "SSE_POLL_INTERVAL_SECONDS", 0.05)

    async def run():
        response = await agent_main.awg2_install_stream(
            _FakeRequest(),
            mode="update",
            preset=None,
            template=None,
            mtu=None,
            _=None,
        )
        return await _collect_sse(response)

    started = time.monotonic()
    events = asyncio.run(run())
    elapsed = time.monotonic() - started

    assert elapsed < 5
    assert events[0]["event"] == "start"
    assert events[-1]["event"] == "error"
    assert "превысила лимит" in events[-1]["detail"]
    handle = agent_main._acquire_awg2_install_lock()
    assert handle is not None
    handle.close()


def test_awg2_install_stream_disconnect_does_not_kill_process(agent_main, monkeypatch, tmp_path):
    monkeypatch.setattr(agent_main.awg2_lib, "AWG2_INSTALL_LOCK", tmp_path / "awg2-install.lock")
    monkeypatch.setattr(
        agent_main.awg2_lib,
        "build_install_argv",
        lambda *_args, **_kwargs: ["bash", "-c", "sleep 0.8"],
    )
    monkeypatch.setattr(agent_main, "SSE_STREAM_DEADLINE_SECONDS", 10.0)
    monkeypatch.setattr(agent_main, "SSE_POLL_INTERVAL_SECONDS", 0.05)

    async def run():
        response = await agent_main.awg2_install_stream(
            _FakeRequest(disconnected_after=2),
            mode="update",
            preset=None,
            template=None,
            mtu=None,
            _=None,
        )
        iterator = response.body_iterator
        try:
            async for chunk in iterator:
                text = chunk.decode() if isinstance(chunk, bytes) else chunk
                for line in text.splitlines():
                    if line.startswith("data: "):
                        return json.loads(line[6:])
                raise AssertionError(f"unexpected chunk without SSE event: {chunk!r}")
        finally:
            aclose = getattr(iterator, "aclose", None)
            if aclose is not None:
                await aclose()
        raise AssertionError("stream ended without events")

    started = time.monotonic()
    first = asyncio.run(run())

    assert first["event"] == "start"
    # Обрыв SSE на узле не убивает install.sh/update: операция продолжается в фоне.
    handle = agent_main._acquire_awg2_install_lock()
    if handle is not None:
        handle.close()
        raise AssertionError("install lock released right after the stream disconnected")

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        handle = agent_main._acquire_awg2_install_lock()
        if handle is not None:
            handle.close()
            break
        time.sleep(0.05)
    else:
        raise AssertionError("install job did not release lock after process exit")
    assert time.monotonic() - started < 5.0


def test_awg2_routes_refresh_endpoint_runs_on_node_agent(agent_main, monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(
        agent_main.awg2_routes,
        "refresh_client_routes",
        lambda *, dry_run=False: calls.append(dry_run)
        or {"dry_run": dry_run, "summary": {"total": 0}},
    )
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.post(
        "/awg2/clients/routes/refresh",
        json={"dry_run": True},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200
    assert response.json()["dry_run"] is True
    assert calls == [True]


def test_awg2_routes_refresh_endpoint_maps_not_installed(agent_main, monkeypatch):
    def _not_installed(*, dry_run=False):
        raise agent_main.Awg2NotInstalledError("AZ-AWG2 не установлен на узле")

    monkeypatch.setattr(agent_main.awg2_routes, "refresh_client_routes", _not_installed)
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.post(
        "/awg2/clients/routes/refresh",
        json={"dry_run": False},
        headers=_headers(agent_main),
    )

    assert response.status_code == 409


class _FakeWarperService:
    command = ["bash", "-c", "sleep 30"]

    def __init__(self):
        self.after_updates = 0

    def _updates_method(self, name):
        assert name == "update_stream"

        def start():
            proc = subprocess.Popen(
                self.command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                start_new_session=True,
            )
            return proc, None

        return start

    def _after_update(self):
        self.after_updates += 1


def test_warper_update_stream_rejects_parallel_update_and_handles_success(
    agent_main, monkeypatch
):
    monkeypatch.setattr(agent_main, "WarperService", _FakeWarperService)
    monkeypatch.setattr(agent_main, "is_update_pending", lambda: False)
    monkeypatch.setattr(agent_main, "SSE_STREAM_DEADLINE_SECONDS", 5.0)
    monkeypatch.setattr(agent_main, "SSE_POLL_INTERVAL_SECONDS", 0.05)

    assert agent_main._WARPER_UPDATE_LOCK.acquire(blocking=False)
    try:
        async def run_busy():
            response = await agent_main.warper_updates_stream(_FakeRequest(), _=None)
            return await _collect_sse(response)

        busy_events = asyncio.run(run_busy())
    finally:
        agent_main._WARPER_UPDATE_LOCK.release()

    assert busy_events == [{"event": "error", "detail": "Обновление AZ-WARP уже выполняется"}]

    _FakeWarperService.command = ["bash", "-c", "echo update-line"]

    async def run_ok():
        response = await agent_main.warper_updates_stream(_FakeRequest(), _=None)
        return await _collect_sse(response)

    events = asyncio.run(run_ok())

    assert {"event": "log", "line": "update-line"} in events
    assert events[-1] == {"event": "done", "return_code": 0, "success": True}
    assert agent_main._WARPER_UPDATE_LOCK.acquire(blocking=False)
    agent_main._WARPER_UPDATE_LOCK.release()


def test_warper_update_stream_timeout_releases_lock(agent_main, monkeypatch):
    _FakeWarperService.command = ["bash", "-c", "sleep 30"]
    monkeypatch.setattr(agent_main, "WarperService", _FakeWarperService)
    monkeypatch.setattr(agent_main, "is_update_pending", lambda: False)
    monkeypatch.setattr(agent_main, "SSE_STREAM_DEADLINE_SECONDS", 0.3)
    monkeypatch.setattr(agent_main, "SSE_POLL_INTERVAL_SECONDS", 0.05)

    async def run_timeout():
        response = await agent_main.warper_updates_stream(_FakeRequest(), _=None)
        return await _collect_sse(response)

    started = time.monotonic()
    events = asyncio.run(run_timeout())
    elapsed = time.monotonic() - started

    assert elapsed < 5
    assert events[-1]["event"] == "error"
    assert "превысило лимит" in events[-1]["detail"]
    assert agent_main._WARPER_UPDATE_LOCK.acquire(blocking=False)
    agent_main._WARPER_UPDATE_LOCK.release()


def test_awg2_list_unknown_tunnel_is_bad_request(agent_main):
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.get(
        "/clients/amneziawg2",
        params={"tunnel": "bogus"},
        headers=_headers(agent_main),
    )

    assert response.status_code == 400
    assert "unknown tunnel" in response.json()["detail"]


def test_awg2_delete_invalid_client_name_is_bad_request(agent_main):
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.delete("/clients/amneziawg2/bad!", headers=_headers(agent_main))

    assert response.status_code == 400
    assert "Некорректное имя клиента" in response.json()["detail"]


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_text"),
    [
        (None, 409, "AZ-AWG2 не установлен"),
        (RuntimeError("boom"), 500, "Ошибка AZ-AWG2: boom"),
        (subprocess.TimeoutExpired(["awg-client"], 120), 504, "Таймаут операции AZ-AWG2"),
    ],
    ids=["not-installed", "runtime", "timeout"],
)
def test_awg2_delete_maps_domain_errors(
    agent_main, monkeypatch, exc, expected_status, expected_text
):
    from app.services.awg2 import Awg2NotInstalledError

    error = Awg2NotInstalledError("AZ-AWG2 не установлен") if exc is None else exc

    class FakeService:
        def delete_client(self, _name):
            raise error

    monkeypatch.setattr(agent_main, "Awg2Service", FakeService)
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.delete("/clients/amneziawg2/alice", headers=_headers(agent_main))

    assert response.status_code == expected_status
    assert expected_text in response.json()["detail"]


def test_backup_create_timeout_returns_504(agent_main, monkeypatch):
    class FakeService:
        def create_antizapret_backup(self):
            raise subprocess.TimeoutExpired(["client.sh", "8"], 600)

    monkeypatch.setattr(agent_main, "service", FakeService())
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.post("/backups/antizapret", headers=_headers(agent_main))

    assert response.status_code == 504
    assert "Таймаут" in response.json()["detail"]


def test_backup_restore_timeout_returns_504(agent_main, monkeypatch):
    class FakeService:
        def restore_antizapret_backup(self, _path):
            raise subprocess.TimeoutExpired(["client.sh", "7"], 600)

        def restore_antizapret_backup_for_ha_replica(self, _path):
            raise AssertionError("not expected")

    monkeypatch.setattr(agent_main, "service", FakeService())
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.post(
        "/backups/antizapret/restore",
        files={"archive": ("backup.tar.gz", b"archive", "application/gzip")},
        headers=_headers(agent_main),
    )

    assert response.status_code == 504
    assert "Таймаут" in response.json()["detail"]


@pytest.mark.parametrize(
    ("path", "func_name"),
    [
        ("/clients/wireguard/runtime/block-batch", "wg_block_clients_runtime"),
        ("/clients/amneziawg2/runtime/block-batch", "awg2_block_clients_runtime"),
    ],
)
def test_block_batch_timeout_returns_per_client_errors(agent_main, monkeypatch, path, func_name):
    def timeout(_names):
        raise subprocess.TimeoutExpired(["wg"], 10)

    monkeypatch.setattr(agent_main, func_name, timeout)
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.post(
        path,
        json={"client_names": ["alice", "bob"]},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200
    results = response.json()["results"]
    assert set(results) == {"alice", "bob"}
    assert all(item["success"] is False and item["error_count"] == 1 for item in results.values())
    assert all("Таймаут" in item["errors"][0]["stderr"] for item in results.values())


def test_single_block_timeout_returns_504(agent_main, monkeypatch):
    def timeout(_name):
        raise subprocess.TimeoutExpired(["wg"], 10)

    monkeypatch.setattr(agent_main, "block_client_runtime", timeout)
    client = TestClient(agent_main.app, raise_server_exceptions=False)

    response = client.post(
        "/clients/wireguard/alice/block",
        headers=_headers(agent_main),
    )

    assert response.status_code == 504
    assert "Таймаут выполнения WireGuard" in response.json()["detail"]


def test_provision_mtls_oserror_returns_russian_500(agent_main, monkeypatch):
    def fail(**_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(agent_main, "provision_mtls", fail)
    monkeypatch.setattr(agent_main, "resolve_repo_root", lambda: None)
    client = TestClient(agent_main.app, raise_server_exceptions=False)
    pem = "-----BEGIN CERTIFICATE-----\n" + "a" * 64

    response = client.post(
        "/system/provision-mtls",
        json={
            "ca_pem": pem,
            "agent_cert_pem": pem,
            "agent_key_pem": "-----BEGIN PRIVATE KEY-----\n" + "b" * 64,
            "restart": False,
        },
        headers=_headers(agent_main),
    )

    assert response.status_code == 500
    assert "mTLS" in response.json()["detail"]
    assert "disk full" in response.json()["detail"]
