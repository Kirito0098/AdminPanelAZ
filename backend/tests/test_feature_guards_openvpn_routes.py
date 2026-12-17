"""Фича-тоггл OpenVPN закрывает все API страницы OpenVPN, включая ручки на /api/nodes."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, User, UserRole
from app.routers import nodes as nodes_router
from app.services.feature_guards import _modules_for_path, check_path_access
from app.services.feature_toggles import FeatureToggleService

OPENVPN_PAGE_API = (
    "/api/openvpn-tuning",
    "/api/openvpn-tuning/mtu",
    "/api/openvpn-tuning/patch",
    "/api/dns-servers",
    "/api/dns-aaaa",
    "/api/openvpn-buffer-guard/settings",
    "/api/openvpn-buffer-guard/scan",
)


def _service(tmp_path, *, openvpn: bool) -> FeatureToggleService:
    env_file = tmp_path / ".env"
    env_file.write_text(f"FEATURE_OPENVPN_ENABLED={str(openvpn).lower()}\n", encoding="utf-8")
    return FeatureToggleService(env_file)


@pytest.mark.parametrize("path", OPENVPN_PAGE_API)
def test_openvpn_page_api_paths_belong_to_openvpn_toggle(path):
    assert _modules_for_path(path) == ("openvpn",)


@pytest.mark.parametrize("path", OPENVPN_PAGE_API)
def test_openvpn_page_api_is_blocked_when_openvpn_toggle_disabled(tmp_path, path):
    service = _service(tmp_path, openvpn=False)

    blocked = check_path_access(path, service=service)

    assert blocked is not None
    assert blocked[0] == "openvpn"


@pytest.mark.parametrize("path", OPENVPN_PAGE_API)
def test_openvpn_page_api_is_available_when_openvpn_toggle_enabled(tmp_path, path):
    service = _service(tmp_path, openvpn=True)

    assert check_path_access(path, service=service) is None


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _admin(db):
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return SimpleNamespace(id=admin.id, username=admin.username)


def _node(db):
    node = Node(
        name="vpn-1",
        host="10.0.0.2",
        port=9100,
        api_key_hash="hash",
        api_key_encrypted="enc",
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


@pytest.mark.parametrize("handler", ["remote_hosts", "multihome"])
def test_nodes_openvpn_handlers_reject_when_openvpn_disabled(db, monkeypatch, handler):
    node = _node(db)
    admin = _admin(db)
    monkeypatch.setattr(nodes_router, "is_openvpn_enabled", lambda db=None: False)

    with pytest.raises(HTTPException) as exc:
        if handler == "remote_hosts":
            nodes_router.get_remote_hosts(node_id=node.id, _=admin, db=db)
        else:
            nodes_router.get_openvpn_multihome(node_id=node.id, _=admin, db=db)

    assert exc.value.status_code == 403
    assert "отключён" in exc.value.detail
