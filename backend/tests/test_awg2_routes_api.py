"""AZ-AWG2 routes refresh API: remote nodes and HA result propagation."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import User, UserRole
from app.routers import awg2 as awg2_router
from app.schemas import Awg2RoutesRefresh


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(admin)
    session.commit()
    session.refresh(admin)
    try:
        yield session, SimpleNamespace(id=admin.id, username=admin.username)
    finally:
        session.close()
        engine.dispose()


def _routes_result() -> dict:
    return {
        "dry_run": False,
        "routes": ["10.0.0.0/8"],
        "clients": [],
        "summary": {"total": 0, "updated": 0, "unchanged": 0, "failed": 0, "routes": 1},
    }


def test_refresh_routes_works_on_remote_node(db, monkeypatch):
    session, admin = db
    remote = SimpleNamespace(id=2, name="remote", host="10.0.0.2", is_local=False)
    adapter = MagicMock()
    adapter.awg2_refresh_client_routes.return_value = _routes_result()
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: remote)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)
    monkeypatch.setattr(
        awg2_router,
        "_enqueue_ha_awg2_from_active",
        lambda *_a, **_k: {"attempted": False, "errors": [], "queued": False},
    )

    result = awg2_router.awg2_refresh_client_routes(
        payload=Awg2RoutesRefresh(dry_run=False),
        db=session,
        admin=admin,
    )

    adapter.awg2_refresh_client_routes.assert_called_once_with(dry_run=False)
    assert result["summary"]["routes"] == 1
    assert result["node_id"] == 2
    assert result["ha"]["queued"] is False


def test_refresh_routes_returns_ha_task_and_errors(db, monkeypatch):
    session, admin = db
    node = SimpleNamespace(id=1, name="primary", host="10.0.0.1", is_local=True)
    adapter = MagicMock()
    adapter.awg2_refresh_client_routes.return_value = _routes_result()
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)

    def _boom(**_kwargs):
        raise RuntimeError("HA queue unavailable")

    monkeypatch.setattr(awg2_router, "enqueue_ha_awg2_sync", _boom)

    result = awg2_router.awg2_refresh_client_routes(
        payload=Awg2RoutesRefresh(dry_run=False),
        db=session,
        admin=admin,
    )

    assert result["ha"]["attempted"] is True
    assert result["ha"]["queued"] is False
    assert result["ha"]["errors"] == [{"node_name": None, "error": "HA queue unavailable"}]


def test_refresh_routes_dry_run_skips_ha(db, monkeypatch):
    session, admin = db
    node = SimpleNamespace(id=1, name="primary", host="10.0.0.1", is_local=True)
    adapter = MagicMock()
    adapter.awg2_refresh_client_routes.return_value = {**_routes_result(), "dry_run": True}
    monkeypatch.setattr(awg2_router, "get_active_node", lambda _db: node)
    monkeypatch.setattr(awg2_router, "get_active_adapter", lambda _db: adapter)
    ha = MagicMock()
    monkeypatch.setattr(awg2_router, "_enqueue_ha_awg2_from_active", ha)

    result = awg2_router.awg2_refresh_client_routes(
        payload=Awg2RoutesRefresh(dry_run=True),
        db=session,
        admin=admin,
    )

    ha.assert_not_called()
    assert result["ha"] is None
