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