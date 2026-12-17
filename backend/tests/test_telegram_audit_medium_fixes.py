"""Medium audit findings of the Telegram page (TG-03, TG-04, TG-05, TG-08)."""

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
from app.routers import users as users_router
from app.routers.settings_telegram import router as settings_telegram_router
from app.schemas import TelegramRelayUpdate, TelegramSettingsUpdate
from app.services import telegram_polling_worker as pw
from app.services import telegram_settings_service as tss
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.telegram_recipients import resolve_notify_recipient_users


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def admin(db: User) -> User:
    user = User(
        username="audit-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        panel_login_enabled=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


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


def test_telegram_linked_and_notify_recipients_skip_inactive_admins(db, admin, monkeypatch):
    inactive = User(
        username="disabled-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=False,
        telegram_id="777",
    )
    active = User(
        username="active-admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="888",
    )
    db.add_all([inactive, active])
    db.commit()

    linked = users_router.list_telegram_linked_users(db=db, _=admin)
    assert {row.username for row in linked} == {"active-admin"}

    recipients = resolve_notify_recipient_users(db, lambda key, default="": _get_setting(db, key, default))
    assert {row.username for row in recipients} == {"active-admin"}


def test_polling_config_uses_current_published_root(db, monkeypatch):
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_relay_node_ids", "1")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, "telegram_mini_app_url", "https://old.example/api/tg-mini")
    db.commit()

    factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(pw, "SessionLocal", factory)
    monkeypatch.setattr(pw, "_telegram_module_enabled", lambda: True)
    monkeypatch.setattr(tss, "resolve_published_url_root", lambda: "https://new.example/panel", raising=False)

    config = pw._polling_config()

    assert config == ("tok", "https://new.example/panel/api/tg-mini")


def test_polling_config_falls_back_to_saved_url(db, monkeypatch):
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_relay_node_ids", "1")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, "telegram_mini_app_url", "https://saved.example/api/tg-mini")
    db.commit()

    factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(pw, "SessionLocal", factory)
    monkeypatch.setattr(pw, "_telegram_module_enabled", lambda: True)
    monkeypatch.setattr(tss, "resolve_published_url_root", lambda: None, raising=False)

    assert pw._polling_config() == ("tok", "https://saved.example/api/tg-mini")


def test_saving_telegram_settings_updates_saved_mini_app_url(db, admin):
    result = tss.update_telegram_settings(
        TelegramSettingsUpdate(interactive_enabled=False),
        db=db,
        admin=admin,
        actor=SimpleNamespace(user_id=admin.id, username=admin.username, source="web", remote_addr=None, client_timezone=None),
        request_root="https://panel.example/panel",
        public_webhook_root=False,
        audit=False,
    )

    assert result.mini_app_url == "https://panel.example/panel/api/tg-mini"
    assert _get_setting(db, "telegram_mini_app_url") == "https://panel.example/panel/api/tg-mini"