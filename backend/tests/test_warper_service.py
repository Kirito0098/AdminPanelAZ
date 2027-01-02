"""AZ-WARP service path allowlist and HA primary gate for mutations."""

from __future__ import annotations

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


# ── SEC-agents-F7: WG/OVPN config paths restricted ────────────────────────


@pytest.fixture()
def warper_roots(tmp_path, monkeypatch):
    monkeypatch.setattr(warper_service, "WARPER_UPDATE_LOCK", tmp_path / "update.lock")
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


def test_warper_wg_rejects_path_outside_traversal_and_wrong_suffix(warper_roots, tmp_path, monkeypatch):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))
    outside = tmp_path / "secret.conf"
    outside.write_text("[Interface]\n", encoding="utf-8")
    wrong_suffix = warper_roots / "client.txt"
    wrong_suffix.write_text("[Interface]\n", encoding="utf-8")

    for path in (outside, warper_roots / ".." / "secret.conf", wrong_suffix):
        with pytest.raises(HTTPException) as exc:
            service.set_mode_wg(str(path))
        assert exc.value.status_code == 400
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


@pytest.mark.parametrize(
    ("method_name", "relative", "expected_args"),
    [
        ("set_mode_wg", "client.conf", None),
        ("set_mode_openvpn", "warper/donor.ovpn", (None, None)),
    ],
)
def test_warper_accepts_file_in_allowed_dir(warper_roots, monkeypatch, method_name, relative, expected_args):
    calls: list[tuple[str, tuple]] = []
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: _warper_api_stub(calls))
    config = warper_roots / relative
    config.write_text("[Interface]\n", encoding="utf-8")

    result = getattr(service, method_name)(str(config))

    assert result == {"message": "OK"}
    expected_call = (method_name, (str(config.resolve()),)) if expected_args is None else (
        method_name,
        (str(config.resolve()), *expected_args),
    )
    assert calls == [expected_call]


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


def test_warper_is_configured_on_a_replica_too(warper_client, ha_env):
    """AZ-WARP settings belong to one node and are not copied, so a replica must accept them."""
    client = warper_client.client_for(ha_env.replica)

    response = client.post("/api/warper/toggle", json={"enable": True})

    assert response.status_code == 200, response.text
    warper_client.adapter.warper_toggle.assert_called_once()


def test_warper_read_stays_available_on_ha_replica(warper_client, ha_env):
    client = warper_client.client_for(ha_env.replica)

    response = client.get("/api/warper/domains")

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("action", "payload"),
    [
        ("test_exit", {"exit_id": "west", "url": "https://example.test/"}),
        ("test_exit", {"exit_id": "west", "timeout": 61}),
        ("remove_exit", {"exit_id": "../west"}),
        ("add_exit", {"exit_id": "west", "protocol": "wg", "source": "/tmp/outside.conf"}),
        ("update_exit", {"exit_id": "west", "protocol": "warp", "source": "/tmp/outside.conf"}),
        ("update_exit", {"exit_id": "west", "protocol": "openvpn", "source": "/tmp/outside.ovpn"}),
        ("bind_exit_catalog", {"exit_id": "west", "catalog_name": "../other"}),
        ("save_exit_ips_text", {"exit_id": "west", "text": "192.0.2.0/24\n0.0.0.0/0"}),
        ("restart_kresd", {}),
    ],
)
def test_exit_agent_rejects_unexpected_operations_and_sources(monkeypatch, warper_roots, action, payload):
    api = MagicMock()
    monkeypatch.setattr(warper_service.WarperService, "_api_client", lambda self: api)
    with pytest.raises(HTTPException) as exc:
        warper_service.run_warper_action("exits_action", action=action, payload=payload)
    assert exc.value.status_code == 400
    assert not api.mock_calls


def test_exit_response_excludes_credentials_and_raw_errors(monkeypatch):
    secret = "ss://example.test/hidden"
    entry = {
        "id": "west", "name": secret, "source": secret, "password": secret,
        "conflicts": [{"severity": "info", "message": secret, "key": secret}],
    }
    api = MagicMock()
    api.list_exits.return_value = SimpleNamespace(ok=True, data=[entry], message=secret)
    api.test_exit.return_value = SimpleNamespace(
        ok=False, data={"error": secret, "ip": "not-an-address", "http_code": 503}, message=secret
    )
    api.enable_exit.side_effect = RuntimeError(secret)
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: api)
    result = service.exits_action("list_exits", {})
    assert result["data"] == [{"id": "west", "conflicts": [{"severity": "info"}]}]
    assert secret not in str(result)
    test = service.exits_action("test_exit", {"exit_id": "west"})
    api.test_exit.assert_called_once_with(exit_id="west")
    assert test["data"] == {"ok": False, "http_code": 503}
    assert secret not in str(test)
    with pytest.raises(HTTPException) as exc:
        service.exits_action("enable_exit", {"exit_id": "west"})
    assert exc.value.status_code == 502
    assert secret not in exc.value.detail


def test_exit_version_fallback_and_dns_contract(monkeypatch):
    api = SimpleNamespace(get_dns_transport=lambda: "udp")
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: api)
    assert service.exits_action("get_dns_transport", {})["data"] == "udp"
    with pytest.raises(HTTPException) as exc:
        service.exits_action("list_exits", {})
    assert exc.value.status_code == 501


def test_bulk_append_preserves_other_writers_and_rejects_concurrent_changes(monkeypatch, warper_roots):
    service = warper_service.WarperService()
    api = MagicMock()
    monkeypatch.setattr(service, "_api_client", lambda: api)
    api.save_exit_domains_text.return_value = SimpleNamespace(ok=True, data=None)

    def read(**kwargs):
        with pytest.raises(HTTPException) as busy:
            service.exits_action("add_exit_domain", {"exit_id": "west", "domain": "other.example"})
        assert busy.value.status_code == 409
        return SimpleNamespace(ok=True, data="# keep\nexisting.example")

    api.get_exit_domains_text.side_effect = read
    service.exits_action("append_exit_domains_text", {"exit_id": "west", "text": "existing.example\nnew.example"})
    api.save_exit_domains_text.assert_called_once_with(exit_id="west", text="# keep\nexisting.example\nnew.example\n")
    api.add_exit_domain.assert_not_called()


def test_resolve_failure_is_independent_of_warp_activity(monkeypatch):
    service = warper_service.WarperService()
    monkeypatch.setattr(service, "_api_client", lambda: SimpleNamespace(get_status=lambda: {"active": True}))
    run = MagicMock(return_value=SimpleNamespace(returncode=0, stdout="ActiveState=failed\nResult=timeout"))
    monkeypatch.setattr("app.services.service_failure.subprocess.run", run)
    assert service.get_status() == {"active": True, "resolve_failure": {"result": "timeout"}}
    run.side_effect = FileNotFoundError()
    assert service.get_status() == {"active": True, "resolve_failure": None}
