"""`GET /settings/admin-notify`: пустой список получателей означает «все привязанные».

Серверная семантика (`telegram_recipients.filter_notify_recipients`) не меняется: пустая
настройка = все администраторы с Telegram ID. Панель должна получать явный флаг, чтобы
не выдавать «нет получателей» там, где рассылка идёт всем.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.auth import require_admin
from app.database import Base, get_db
from app.models import Node, User, UserActionLog, UserRole
from app.routers import settings_telegram as st
from app.routers.settings_telegram import router as settings_telegram_router
from app.schemas import TelegramRelayUpdate
from app.services.app_setting_store import _set_setting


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
    linked = User(
        username="ops",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="1002",
    )
    db.add_all([user, linked])
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def client(db, admin):
    app = FastAPI()
    app.include_router(settings_telegram_router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def _request(path: str = "/api/settings/telegram/relay") -> Request:
    return Request(
        {
            "type": "http",
            "method": "PUT",
            "path": path,
            "headers": [(b"host", b"panel.example")],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
            "query_string": b"",
        }
    )


@pytest.mark.parametrize(
    ("stored", "expected_ids", "expected_all"),
    [
        (None, [], True),
        ("[2]", [2], False),
    ],
)
def test_admin_notify_recipient_list_all_flag(db, client, stored, expected_ids, expected_all):
    if stored is not None:
        _set_setting(db, "telegram_notify_recipient_user_ids", stored, commit=True)

    response = client.get("/api/settings/admin-notify")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipient_user_ids"] == expected_ids
    assert body["recipient_user_ids_all"] is expected_all


def test_saving_empty_list_means_nobody_and_explicit_all_sets_all_flag(db, client):
    _set_setting(db, "telegram_notify_recipient_user_ids", "[2]", commit=True)

    response = client.patch("/api/settings/admin-notify", json={"recipient_user_ids": []})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipient_user_ids"] == []
    assert body["recipient_user_ids_all"] is False

    response = client.patch("/api/settings/admin-notify", json={"recipient_user_ids_all": True})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recipient_user_ids"] == []
    assert body["recipient_user_ids_all"] is True


def test_admin_notify_test_log_preserves_partial_outcome_and_cursor(db, client, monkeypatch):
    from app.services import telegram_preview, telegram_settings_service

    db.add(User(username="second", password_hash="x", role=UserRole.admin, telegram_id="30456789"))
    _set_setting(db, "telegram_bot_token", "private-token", commit=True)
    monkeypatch.setattr(telegram_preview, "_require_enabled", lambda: None)
    monkeypatch.setattr(
        telegram_settings_service, "send_tg_message_result",
        lambda token, chat, text, **kwargs: (False, 403) if chat == "30456789" else (True, None),
    )
    assert client.post("/api/settings/admin-notify/test").status_code == 200
    url = "/api/settings/admin-notify/history"
    first = client.get(url, params={"limit": 1, "result": "test"}).json()
    second = client.get(url, params={"before_id": first[0]["id"], "limit": 1, "result": "test"}).json()
    assert {row["who"]: row["state"] for row in first + second} == {"ops": "accepted", "second": "error"}
    assert all(row["user_id"] and not row["retry"] for row in first + second)
    assert "private-token" not in str(first + second) and "30456789" not in str(first + second)


def test_update_telegram_relay_writes_action_log(db, admin, monkeypatch):
    node = Node(
        name="relay-1",
        host="1.2.3.4",
        is_local=False,
        node_kind="vpn",
        mtls_enabled=True,
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    db.commit()

    monkeypatch.setattr(
        st,
        "call_via_node",
        lambda _node_id, _call: ({"status": 200, "body": {"ok": True, "result": {}}}, node.name),
    )
    monkeypatch.setattr(st, "delete_webhook_sync", lambda token: (True, ""))
    monkeypatch.setattr(st, "_configure_bot_menu", lambda _db, _token: None)
    monkeypatch.setattr(st.admin_notify_service, "send_settings_change", lambda *a, **k: None)
    monkeypatch.setattr(
        st,
        "_telegram_settings_response",
        lambda _db, _req: SimpleNamespace(webhook_error="", relay_check=[]),
    )

    st.update_telegram_relay(
        TelegramRelayUpdate(node_ids=[node.id]),
        _request(),
        db=db,
        admin=admin,
    )

    rows = db.query(UserActionLog).filter(UserActionLog.action == "settings_telegram_relay").all()
    assert len(rows) == 1
    assert "nodes=1" in (rows[0].details or "")
    assert rows[0].username == admin.username


def test_web_bot_token_save_writes_audit_without_secret(db, admin, monkeypatch):
    monkeypatch.setattr(st, "get_me_sync", lambda token: (True, ""))
    monkeypatch.setattr(st, "delete_webhook_sync", lambda token: (True, ""))
    monkeypatch.setattr(st, "set_webhook_sync", lambda token, url, *, secret_token=None: (True, ""))
    monkeypatch.setattr(st, "_configure_bot_menu", lambda _db, _token: None)
    monkeypatch.setattr(st, "_sync_bot_commands_best_effort", lambda _token: None)
    monkeypatch.setattr(st.admin_notify_service, "send_settings_change", lambda *a, **k: None)

    app = FastAPI()
    app.include_router(settings_telegram_router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    client = TestClient(app)

    secret = "123456:NEW-SECRET-TOKEN-VALUE"
    response = client.patch("/api/settings/telegram", json={"bot_token": secret})

    assert response.status_code == 200, response.text
    rows = db.query(UserActionLog).filter(UserActionLog.action == "settings_telegram_update").all()
    assert len(rows) == 1
    assert "bot_token" in (rows[0].details or "")
    assert secret not in (rows[0].details or "")
