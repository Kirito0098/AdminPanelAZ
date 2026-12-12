"""``POST /api/configs/import`` rejects an oversized CSV before reading it (core-03-F5).

The endpoint read the whole multipart body into memory before any check, so a 200-300 MB upload on a
1 GB VPS grew uvicorn by the file size and could get the panel OOM-killed for everyone. The size is
now checked from the upload metadata first and answered with 413 and a Russian message.
"""

from __future__ import annotations

import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.auth import get_current_user, require_admin
from app.database import Base, get_db
from app.models import User, UserRole
from app.routers import configs as configs_router
from app.services.node_sync.groups import require_ha_primary_for_client_ops

TOO_LARGE_MB = 11
LIMIT_MB = 10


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
def client(db, monkeypatch):
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    db.add(admin)
    db.commit()
    db.refresh(admin)

    app = FastAPI()
    app.include_router(configs_router.router, prefix="/api")

    def _get_db():
        yield db

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[require_admin] = lambda: admin
    app.dependency_overrides[get_current_user] = lambda: admin
    monkeypatch.setattr(configs_router, "require_ha_primary_for_client_ops", lambda _db: None)
    monkeypatch.setattr(configs_router, "_active_node_id", lambda _db: 1)
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_oversized_import_is_rejected_before_parsing(client, monkeypatch):
    def _must_not_parse(_content):
        raise AssertionError("parse_import_csv must not be reached for an oversized file")

    monkeypatch.setattr(configs_router, "parse_import_csv", _must_not_parse)

    payload = b"client_name,vpn_type\n" + b"a" * (TOO_LARGE_MB * 1024 * 1024)
    response = client.post(
        "/api/configs/import",
        files={"file": ("clients.csv", payload, "text/csv")},
    )

    assert response.status_code == 413, response.text
    assert f"больше {LIMIT_MB} МБ" in response.json()["detail"]


def test_import_threshold_is_ten_megabytes():
    assert configs_router.MAX_CONFIG_CSV_IMPORT_BYTES == LIMIT_MB * 1024 * 1024


class _BoundedReader(io.BytesIO):
    def __init__(self, data: bytes) -> None:
        super().__init__(data)
        self.read_sizes: list[int] = []

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            raise AssertionError("an unbounded read would load the whole upload into memory")
        self.read_sizes.append(size)
        return super().read(size)


def test_handler_never_reads_more_than_the_limit_plus_one_byte(db, monkeypatch):
    reader = _BoundedReader(b"client_name,vpn_type\n" + b"a" * (TOO_LARGE_MB * 1024 * 1024))
    upload = StarletteUploadFile(file=reader, filename="clients.csv")
    admin = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    monkeypatch.setattr(configs_router, "require_ha_primary_for_client_ops", lambda _db: None)
    monkeypatch.setattr(configs_router, "_active_node_id", lambda _db: 1)

    with pytest.raises(configs_router.HTTPException) as exc_info:
        configs_router.import_configs_csv(file=upload, db=db, admin=admin)

    assert exc_info.value.status_code == 413
    assert reader.read_sizes == [configs_router.MAX_CONFIG_CSV_IMPORT_BYTES + 1]
