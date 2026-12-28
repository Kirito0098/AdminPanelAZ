from __future__ import annotations

import concurrent.futures
import io
import tarfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def agent_main(monkeypatch):
    monkeypatch.setenv("NODE_AGENT_MODE", "dev")
    monkeypatch.setenv("NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.delenv("NODE_AGENT_ALLOWED_IPS", raising=False)
    monkeypatch.delenv("NODE_AGENT_STATE_DIR", raising=False)
    import node_agent.main as agent_main

    monkeypatch.setattr(agent_main, "NODE_AGENT_API_KEY", "n" * 32)
    monkeypatch.setattr(agent_main, "NODE_AGENT_ALLOWED_IPS", [])
    monkeypatch.setattr(agent_main, "_AUTH_FAILURES", {})
    return agent_main


def _headers(agent_main) -> dict[str, str]:
    return {"X-Node-Key": agent_main.NODE_AGENT_API_KEY}


def _tar_gz(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, content in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


# --- 44: disable mTLS contract -------------------------------------------------


def test_provision_mtls_disable_payload_calls_disable(agent_main, monkeypatch):
    def fake_disable(*, restart: bool = True, repo_root=None):
        return {"success": True, "message": "ok", "mtls_enabled": False, "restart": None}

    def fail_provision(**_kwargs):
        raise AssertionError("provision_mtls must not run for enabled=false")

    monkeypatch.setattr(agent_main, "disable_mtls_provision", fake_disable)
    monkeypatch.setattr(agent_main, "provision_mtls", fail_provision)
    monkeypatch.setattr(agent_main, "resolve_repo_root", lambda: Path("/repo"))

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        "/system/provision-mtls",
        json={"enabled": False, "restart": True},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200, response.text
    assert response.json()["mtls_enabled"] is False


def test_provision_mtls_enable_still_requires_pems(agent_main):
    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        "/system/provision-mtls",
        json={"enabled": True, "restart": False},
        headers=_headers(agent_main),
    )

    assert response.status_code == 422


def test_provision_mtls_disable_oserror_returns_500(agent_main, monkeypatch):
    def fail(**_kwargs):
        raise OSError("read-only fs")

    monkeypatch.setattr(agent_main, "disable_mtls_provision", fail)
    monkeypatch.setattr(agent_main, "resolve_repo_root", lambda: None)

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        "/system/provision-mtls",
        json={"enabled": False, "restart": False},
        headers=_headers(agent_main),
    )

    assert response.status_code == 500
    assert "read-only fs" in response.json()["detail"]


# --- 63: every mutating route is serialized -----------------------------------


def test_routing_mutations_are_serialized(agent_main, monkeypatch):
    state = {"active": 0, "overlap": False}

    class FakeCidrService:
        def _work(self):
            if state["active"]:
                state["overlap"] = True
            state["active"] += 1
            time.sleep(0.05)
            state["active"] -= 1
            return {"ok": True}

        def save_provider_content(self, _filename, _content):
            return self._work()

        def set_provider_enabled(self, _filename, _enabled):
            return self._work()

        def sync_providers(self):
            return self._work()

        def write_route_file(self, _file_key, _content):
            return self._work()

    monkeypatch.setattr(agent_main, "cidr_service", FakeCidrService())
    calls = [
        lambda: agent_main.routing_provider_put(
            "AP-1-include-ips.txt", agent_main.ConfigContent(content="1.2.3.4"), None
        ),
        lambda: agent_main.routing_provider_enabled(
            "AP-1-include-ips.txt", {"enabled": True}, None
        ),
        lambda: agent_main.routing_sync(None),
        lambda: agent_main.routing_file_put("custom", agent_main.ConfigContent(content="x"), None),
    ]

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(call) for call in calls]
        for future in futures:
            future.result(timeout=5)

    assert state["overlap"] is False


def test_system_rotate_and_provision_are_serialized(agent_main, monkeypatch, tmp_path):
    state = {"active": 0, "overlap": False}

    def work(fn):
        if state["active"]:
            state["overlap"] = True
        state["active"] += 1
        time.sleep(0.05)
        state["active"] -= 1
        return fn()

    monkeypatch.setattr(agent_main, "_persist_api_key", lambda _key: work(lambda: None))
    monkeypatch.setattr(
        agent_main,
        "provision_mtls",
        lambda **_kwargs: work(lambda: {"success": True, "message": "ok"}),
    )
    monkeypatch.setattr(agent_main, "resolve_repo_root", lambda: tmp_path)
    request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
    pem = "-----BEGIN CERTIFICATE-----\n" + "a" * 64
    key_pem = "-----BEGIN PRIVATE KEY-----\n" + "b" * 64

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        rotate = pool.submit(
            agent_main.rotate_api_key,
            agent_main.RotateApiKeyRequest(new_api_key="b" * 40),
            request,
            None,
        )
        provision = pool.submit(
            agent_main.system_provision_mtls,
            agent_main.ProvisionMtlsRequest(
                ca_pem=pem,
                agent_cert_pem=pem,
                agent_key_pem=key_pem,
                restart=False,
            ),
            None,
        )
        rotate.result(timeout=5)
        provision.result(timeout=5)

    assert state["overlap"] is False


# --- 66: cert status walk is bounded and panel timeout is derived -------------


def test_collect_profile_cert_statuses_stops_at_deadline(monkeypatch):
    import app.services.openvpn_pki as pki

    clock = {"now": 0.0}

    class ClockAdapter:
        def get_profile_files(self, client_name, _vpn_type):
            return [{"path": f"/profiles/{client_name}.ovpn"}]

        def read_profile_file(self, _path):
            clock["now"] += 50.0
            return "client\ndev tun\n"

    monkeypatch.setattr(pki, "monotonic", lambda: clock["now"], raising=False)
    monkeypatch.setattr(pki, "PROFILE_CERT_STATUS_TIMEOUT_SECONDS", 100.0, raising=False)

    statuses = pki.collect_profile_cert_statuses(ClockAdapter(), ["a", "b", "c"])

    assert [status.error is None for status in statuses] == [True, True, False]


def test_cert_status_adapter_timeout_outlives_agent_budget(monkeypatch):
    from app.services.node_adapter import RemoteNodeAdapter
    from app.services.openvpn_pki import PROFILE_CERT_STATUS_TIMEOUT_SECONDS

    adapter = RemoteNodeAdapter("10.0.0.5", 9100, "k" * 32, mtls_enabled=False)
    captured: dict[str, object] = {}

    def fake_request(method, path, **kwargs):
        captured.update({"method": method, "path": path, **kwargs})
        return {"profiles": []}

    monkeypatch.setattr(adapter, "_request", fake_request)

    assert adapter.get_profile_cert_statuses(["alice"]) == []
    assert captured["timeout"] > PROFILE_CERT_STATUS_TIMEOUT_SECONDS


# --- 74: archive imports stream from a temp file, never whole RAM -------------


def test_easyrsa3_import_streams_to_temp_file(agent_main, monkeypatch, tmp_path, no_full_read):
    from app.services import antizapret as antizapret_lib

    root = tmp_path / "easyrsa3"
    monkeypatch.setattr(antizapret_lib, "EASYRSA3_ROOT", root)
    payload = _tar_gz({"easyrsa3/pki/index.txt": b"V\t2030\t\tserial\tunknown\t/CN=alice\n"})

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        "/openvpn/easyrsa3/import",
        files={"archive": ("easyrsa3.tar.gz", payload, "application/gzip")},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200, response.text
    assert (root / "pki" / "index.txt").read_text(encoding="utf-8").startswith("V\t2030")


@pytest.mark.parametrize(
    ("endpoint", "subpath"),
    [
        pytest.param("/profiles/wireguard/import", "wireguard/antizapret/alice-wg.conf", id="wireguard"),
        pytest.param("/profiles/openvpn/import", "openvpn/antizapret/alice.ovpn", id="openvpn"),
    ],
)
def test_profile_import_streams_to_temp_file(agent_main, monkeypatch, tmp_path, endpoint, subpath, no_full_read):
    service = SimpleNamespace(client_dir=tmp_path / "client")
    monkeypatch.setattr(agent_main, "service", service)
    payload = _tar_gz({f"client/{subpath}": b"profile-body\n"})

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        endpoint,
        files={"archive": ("profiles.tar.gz", payload, "application/gzip")},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200, response.text
    assert (tmp_path / "client" / subpath).is_file()


# --- 15: empty profile archives clear target dirs through streamed import ----


@pytest.mark.parametrize(
    ("endpoint", "targets", "untouched"),
    [
        pytest.param(
            "/profiles/openvpn/import",
            ("openvpn",),
            {"wireguard": "stale-wg.conf", "amneziawg": "stale-awg.conf"},
            id="openvpn",
        ),
        pytest.param(
            "/profiles/wireguard/import",
            ("wireguard", "amneziawg"),
            {"openvpn": "stale.ovpn"},
            id="wireguard",
        ),
    ],
)
def test_empty_profile_archive_clears_target_dirs(
    agent_main, monkeypatch, tmp_path, endpoint, targets, untouched
, no_full_read):
    service = SimpleNamespace(client_dir=tmp_path / "client")
    for sub in targets:
        path = service.client_dir / sub / "antizapret" / f"stale-{sub}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("old", encoding="utf-8")
    for sub, filename in untouched.items():
        path = service.client_dir / sub / "antizapret" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(agent_main, "service", service)

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        endpoint,
        files={"archive": ("profiles.tar.gz", _tar_gz({}), "application/gzip")},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200, response.text
    for sub in targets:
        assert not any(p.is_file() for p in (service.client_dir / sub).rglob("*"))
    for sub, filename in untouched.items():
        assert (service.client_dir / sub / "antizapret" / filename).read_text(encoding="utf-8") == "keep"


@pytest.mark.parametrize(
    ("endpoint", "target_subdir"),
    [
        pytest.param("/profiles/openvpn/import", "openvpn", id="openvpn"),
        pytest.param("/profiles/wireguard/import", "wireguard", id="wireguard"),
    ],
)
@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(_tar_gz({"unrelated/readme.txt": b"nope"}), id="unrelated"),
        pytest.param(b"not a gzip tar archive", id="malformed"),
    ],
)
def test_invalid_profile_archive_rejected_and_keeps_existing(
    agent_main, monkeypatch, tmp_path, endpoint, target_subdir, payload
):
    service = SimpleNamespace(client_dir=tmp_path / "client")
    existing = service.client_dir / target_subdir / "antizapret" / "alice.conf"
    existing.parent.mkdir(parents=True)
    existing.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(agent_main, "service", service)

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        endpoint,
        files={"archive": ("profiles.tar.gz", payload, "application/gzip")},
        headers=_headers(agent_main),
    )

    assert response.status_code == 400, response.text
    assert existing.read_text(encoding="utf-8") == "keep"
    assert not list(service.client_dir.glob(".import-*"))


def _configure_awg2_paths(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path]:
    from app.services import awg2 as awg2_lib

    client_bin = tmp_path / "awg-client"
    client_bin.write_text("", encoding="utf-8")
    overlay = tmp_path / "overlay"
    overlay.mkdir()
    amnezia = tmp_path / "amnezia"
    amnezia.mkdir()
    expiry = overlay / "expiry.tsv"
    monkeypatch.setattr(awg2_lib, "AWG2_CLIENT_BIN", client_bin)
    monkeypatch.setattr(awg2_lib, "AWG2_OVERLAY_DIR", overlay)
    monkeypatch.setattr(awg2_lib, "AWG2_CLIENT_DIR", overlay / "clients")
    monkeypatch.setattr(awg2_lib, "AWG2_AMNEZIA_DIR", amnezia)
    monkeypatch.setattr(awg2_lib, "AWG2_EXPIRY_TSV", expiry)
    return overlay, amnezia, expiry


def test_awg2_restore_streams_upload_to_temp_file(agent_main, monkeypatch, tmp_path, no_full_read):
    overlay, amnezia, expiry = _configure_awg2_paths(tmp_path, monkeypatch)
    applied: list[bool] = []

    class FakeAwg2Service:
        def apply_runtime(self):
            applied.append(True)
            return {"success": True}

    monkeypatch.setattr(agent_main, "Awg2Service", FakeAwg2Service)
    payload = _tar_gz(
        {
            "MANIFEST": b"kind=az-awg2-narrow-backup\n",
            "amneziawg/antizapret.conf": b"[Interface]\n",
            "clients/antizapret/alice/alice.conf": b"[Interface]\n",
            "awgstate/expiry.tsv": b"alice\t2030-01-01\n",
        }
    )

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        "/awg2/restore",
        files={"archive": ("backup.tar.gz", payload, "application/gzip")},
        headers=_headers(agent_main),
    )

    assert response.status_code == 200, response.text
    assert applied == [True]
    assert (amnezia / "antizapret.conf").is_file()
    assert (overlay / "clients" / "antizapret" / "alice" / "alice.conf").is_file()
    assert expiry.read_text(encoding="utf-8").startswith("alice")


def test_awg2_state_archive_streams_body_to_temp_file(agent_main, monkeypatch, tmp_path, no_full_read):
    overlay, amnezia, expiry = _configure_awg2_paths(tmp_path, monkeypatch)
    payload = _tar_gz(
        {
            "amneziawg/server.conf": b"[Interface]\n",
            "clients/antizapret/alice/alice.conf": b"[Interface]\n",
            "awgstate/expiry.tsv": b"alice\t2030-01-01\n",
        }
    )

    response = TestClient(agent_main.app, raise_server_exceptions=False).post(
        "/awg2/state/archive",
        content=payload,
        headers=_headers(agent_main),
    )

    assert response.status_code == 200, response.text
    assert (amnezia / "server.conf").is_file()
    assert (overlay / "clients" / "antizapret" / "alice" / "alice.conf").is_file()
    assert expiry.read_text(encoding="utf-8").startswith("alice")


@pytest.mark.parametrize("held_by", ["thread", "process"])
def test_mutation_is_refused_when_the_node_stays_busy(agent_main, monkeypatch, tmp_path, held_by):
    """The panel stops waiting after 30 s; the agent must not run the command later."""
    import fcntl

    monkeypatch.setenv("NODE_AGENT_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(agent_main, "MUTATION_LOCK_WAIT_SECONDS", 0.2)
    calls: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        if held_by == "thread":
            with agent_main._agent_mutation_lock():
                error = pool.submit(agent_main._run_mutation, calls.append, "block").exception(timeout=5)
        else:
            with (tmp_path / "agent-mutations.lock").open("a+") as other:
                fcntl.flock(other.fileno(), fcntl.LOCK_EX)
                error = pool.submit(agent_main._run_mutation, calls.append, "block").exception(timeout=5)
        assert error.status_code == 503
        assert calls == []

        pool.submit(agent_main._run_mutation, calls.append, "later").result(timeout=5)
    assert calls == ["later"]


def test_agent_restart_waits_for_the_running_operation(agent_main, monkeypatch, tmp_path):
    """systemd kills the scripts of the agent together with it: a restart must not cut doall or a restore."""
    import threading
    import time as _time

    from app.services import node_update

    order: list[str] = []
    done = threading.Event()
    monkeypatch.setattr(node_update, "systemd_restart", lambda *_a: (order.append("restart"), done.set()))
    with agent_main._agent_mutation_lock():
        node_update.schedule_agent_restart(tmp_path, delay_seconds=0)
        _time.sleep(0.2)
        order.append("operation finished")
    assert done.wait(5)
    assert order == ["operation finished", "restart"]
