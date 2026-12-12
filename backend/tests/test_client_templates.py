"""PATCH /client-templates: nullable fields can be cleared (core-02-F11).

`model_dump(exclude_none=True)` dropped explicit nulls, so clearing "Лимит трафика"
or "Описание" kept the old value and the next client created from the template
received the limit the admin tried to remove.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import ClientTemplate, VpnType
from app.routers import client_templates as client_templates_router
from app.schemas import ClientTemplateUpdate


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture(autouse=True)
def _active_node(monkeypatch):
    monkeypatch.setattr(client_templates_router, "_active_node_id", lambda _db: 1)


def _template(db, **fields) -> ClientTemplate:
    row = ClientTemplate(
        node_id=1,
        name=fields.pop("name", "standard"),
        vpn_type=VpnType.openvpn,
        is_builtin=False,
        sort_order=0,
        **fields,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_patch_clears_traffic_limit_and_description(db):
    row = _template(
        db,
        traffic_limit_value=10.0,
        traffic_limit_unit="gb",
        description_template="обычный",
    )

    response = client_templates_router.update_client_template(
        row.id,
        ClientTemplateUpdate(traffic_limit_value=None, description_template=None),
        db=db,
        _=None,
    )

    assert response.traffic_limit_value is None
    assert response.description_template is None
    db.expire_all()
    stored = db.get(ClientTemplate, row.id)
    assert stored.traffic_limit_value is None
    assert stored.description_template is None


def test_patch_keeps_fields_that_were_not_sent(db):
    row = _template(
        db,
        traffic_limit_value=10.0,
        traffic_limit_unit="gb",
        description_template="обычный",
    )

    response = client_templates_router.update_client_template(
        row.id,
        ClientTemplateUpdate(name="renamed"),
        db=db,
        _=None,
    )

    assert response.name == "renamed"
    assert response.traffic_limit_value == 10.0
    assert response.traffic_limit_unit == "gb"
    assert response.description_template == "обычный"


def test_patch_rejects_null_name(db):
    row = _template(db)

    with pytest.raises(HTTPException) as exc:
        client_templates_router.update_client_template(
            row.id,
            ClientTemplateUpdate(name=None),
            db=db,
            _=None,
        )

    assert exc.value.status_code == 400
    assert "имя" in exc.value.detail.lower()


def test_patch_rejects_null_sort_order(db):
    row = _template(db)

    with pytest.raises(HTTPException) as exc:
        client_templates_router.update_client_template(
            row.id,
            ClientTemplateUpdate(sort_order=None),
            db=db,
            _=None,
        )

    assert exc.value.status_code == 400
    db.expire_all()
    assert db.get(ClientTemplate, row.id).sort_order == 0
