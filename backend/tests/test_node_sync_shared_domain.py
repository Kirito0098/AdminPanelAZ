"""HA group shared domain must be a bare host (or IPv4), not a URL.

The value is written to OPENVPN_HOST/WIREGUARD_HOST on every node of the group;
a copied browser address produced client configs with a broken `remote`.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import node_sync as node_sync_router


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


@pytest.fixture()
def admin(db):
    user = User(username="root", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.mark.parametrize(
    "value",
    [
        "https://ovpn.example.com/",
        "ovpn example.com",
        "ovpn.example.com/panel",
        "ovpn.example.com:443",
        "https://10.0.0.5",
        ".example.com",
        "example..com",
    ],
)
def test_reject_non_host_values(value):
    with pytest.raises(HTTPException) as excinfo:
        node_sync_router._validate_shared_domain_input(value)
    assert excinfo.value.status_code == 400
    assert "домен" in str(excinfo.value.detail).lower()


@pytest.mark.parametrize(
    "value",
    ["ovpn.example.com", "10.0.0.5", "vpn", "пример.рф", "ha-1.example.com"],
)
def test_accept_hosts_and_ipv4(value):
    node_sync_router._validate_shared_domain_input(value)


def test_existing_dirty_value_stays_editable():
    node_sync_router._validate_shared_domain_input("https://old.example.com/", previous="https://old.example.com/")


def test_route_rejects_url_before_touching_nodes(db, admin):
    app = FastAPI()
    app.include_router(node_sync_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin

    response = TestClient(app).post(
        "/api/nodes/sync-groups",
        json={
            "name": "ha",
            "shared_domain": "https://ovpn.example.com/",
            "primary_node_id": 1,
            "replica_node_ids": [2],
        },
    )

    assert response.status_code == 400, response.text
