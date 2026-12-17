"""Switching the Telegram relay must keep relay mode, webhook and Bot API menu consistent (TG-02)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.database import Base
from app.models import Node
from app.routers import settings_telegram as st
from app.schemas import TelegramRelayUpdate
from app.services.app_setting_store import _get_setting, _set_setting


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


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "PUT",
            "path": "/api/settings/telegram/relay",
            "headers": [("host", "panel.example")],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
        }
    )


def _relay_node(db) -> Node:
    node = Node(name="relay-1", host="1.2.3.4", is_local=False, node_kind="vpn", mtls_enabled=True)
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _stub_side_effects(monkeypatch) -> None:
    monkeypatch.setattr(st.admin_notify_service, "send_settings_change", lambda *a, **k: None)
    monkeypatch.setattr(
        st,
        "_telegram_settings_response",
        lambda _db, _req: SimpleNamespace(webhook_error="", relay_check=[]),
    )
    monkeypatch.setattr(st, "_webhook_url", lambda _request, secret: f"https://panel/api/telegram/webhook/{secret}")


def test_clearing_relay_keeps_direct_mode_when_menu_sync_fails(monkeypatch, db):
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, st.RELAY_NODES_SETTING, "1")
    _set_setting(db, "telegram_webhook_set_at", "")
    db.commit()
    _stub_side_effects(monkeypatch)
    monkeypatch.setattr(st, "set_webhook_sync", lambda token, url, *, secret_token=None: (True, ""))

    def failing_menu(_db, _token):
        raise HTTPException(status_code=502, detail="menu failed")

    monkeypatch.setattr(st, "_configure_bot_menu", failing_menu)

    response = st.update_telegram_relay(
        TelegramRelayUpdate(node_ids=[]), _request(), db, SimpleNamespace(username="admin")
    )

    assert _get_setting(db, st.RELAY_NODES_SETTING) == ""
    assert _get_setting(db, "telegram_webhook_set_at")
    assert _get_setting(db, "telegram_webhook_secret_required") == "true"
    assert response.webhook_error == "menu failed"


def test_clearing_relay_rolls_back_when_webhook_registration_fails(monkeypatch, db):
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, st.RELAY_NODES_SETTING, "1")
    _set_setting(db, "telegram_webhook_set_at", "")
    db.commit()
    _stub_side_effects(monkeypatch)
    monkeypatch.setattr(st, "set_webhook_sync", lambda token, url, *, secret_token=None: (False, "set failed"))

    with pytest.raises(HTTPException) as excinfo:
        st.update_telegram_relay(
            TelegramRelayUpdate(node_ids=[]), _request(), db, SimpleNamespace(username="admin")
        )

    assert excinfo.value.detail == "set failed"
    assert _get_setting(db, st.RELAY_NODES_SETTING) == "1"
    assert _get_setting(db, "telegram_webhook_set_at") == ""
    assert _get_setting(db, "telegram_webhook_secret_required") == ""


def test_enabling_relay_keeps_relay_mode_when_menu_sync_fails(monkeypatch, db):
    node = _relay_node(db)
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, "telegram_webhook_set_at", "2026-01-01T00:00:00+00:00")
    _set_setting(db, "telegram_webhook_secret_required", "true")
    db.commit()
    _stub_side_effects(monkeypatch)
    monkeypatch.setattr(
        st,
        "call_via_node",
        lambda _node_id, _call: ({"status": 200, "body": {"ok": True, "result": {}}}, node.name),
    )
    monkeypatch.setattr(st, "delete_webhook_sync", lambda token: (True, ""))

    def failing_menu(_db, _token):
        raise HTTPException(status_code=502, detail="menu failed")

    monkeypatch.setattr(st, "_configure_bot_menu", failing_menu)

    response = st.update_telegram_relay(
        TelegramRelayUpdate(node_ids=[node.id]), _request(), db, SimpleNamespace(username="admin")
    )

    assert _get_setting(db, st.RELAY_NODES_SETTING) == str(node.id)
    assert _get_setting(db, "telegram_webhook_set_at") == ""
    assert response.webhook_error == "menu failed"


def test_enabling_relay_rolls_back_when_webhook_delete_fails(monkeypatch, db):
    node = _relay_node(db)
    _set_setting(db, "telegram_bot_token", "tok")
    _set_setting(db, "telegram_bot_interactive_enabled", "true")
    _set_setting(db, "telegram_webhook_set_at", "2026-01-01T00:00:00+00:00")
    _set_setting(db, "telegram_mini_app_url", "https://panel.example/api/tg-mini")
    db.commit()
    _stub_side_effects(monkeypatch)
    monkeypatch.setattr(
        st,
        "call_via_node",
        lambda _node_id, _call: ({"status": 200, "body": {"ok": True, "result": {}}}, node.name),
    )
    monkeypatch.setattr(st, "delete_webhook_sync", lambda token: (False, "delete failed"))

    with pytest.raises(HTTPException) as excinfo:
        st.update_telegram_relay(
            TelegramRelayUpdate(node_ids=[node.id]), _request(), db, SimpleNamespace(username="admin")
        )

    assert excinfo.value.detail == "delete failed"
    assert _get_setting(db, st.RELAY_NODES_SETTING) == ""
    assert _get_setting(db, "telegram_webhook_set_at") == "2026-01-01T00:00:00+00:00"
