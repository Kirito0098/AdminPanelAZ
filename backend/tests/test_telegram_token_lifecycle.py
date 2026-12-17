from __future__ import annotations

import asyncio

import pytest
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app.auth import require_admin
from app.database import Base, get_db
from app.models import Node, User, UserRole
from app.routers import settings_telegram as st
from app.routers.settings_telegram import router as settings_telegram_router
from app.routers.settings_telegram import update_telegram_settings
from app.schemas import TelegramRelayUpdate, TelegramSettingsUpdate
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.telegram_bot_handlers import settings as settings_handler
from app.services.telegram_bot_handlers import settings_fsm
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot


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
def admin(db: Session) -> User:
    user = User(
        username="tg_token_admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="424242",
    )
    db.add(user)
    db.commit()
    return user


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "PATCH",
            "path": "/api/settings/telegram",
            "headers": [],
            "scheme": "https",
            "server": ("panel.example", 443),
            "client": ("127.0.0.1", 0),
        }
    )


def _seed(db: Session, *, token: str = "old:token", interactive: bool = True) -> None:
    _set_setting(db, "telegram_bot_token", token)
    _set_setting(db, "telegram_bot_interactive_enabled", "true" if interactive else "false")
    _set_setting(db, "telegram_webhook_secret", "old-secret")
    _set_setting(db, "telegram_webhook_set_at", "2026-01-01T00:00:00+00:00")
    _set_setting(db, "telegram_webhook_secret_required", "true")
    db.commit()


def _client(db: Session, admin: User) -> TestClient:
    app = FastAPI()
    app.include_router(settings_telegram_router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: admin
    return TestClient(app)


def _patch_web_network(
    monkeypatch,
    *,
    get_me: tuple[bool, str] = (True, ""),
    delete: tuple[bool, str] = (True, ""),
    set_webhook: tuple[bool, str] = (True, ""),
) -> dict[str, list]:
    calls: dict[str, list] = {
        "get_me": [],
        "delete": [],
        "set_webhook": [],
        "menu": [],
        "sync": [],
    }
    monkeypatch.setattr(st, "get_me_sync", lambda token: calls["get_me"].append(token) or get_me)
    monkeypatch.setattr(st, "delete_webhook_sync", lambda token: calls["delete"].append(token) or delete)

    def fake_set_webhook(token, url, *, secret_token=None):
        calls["set_webhook"].append((token, url, secret_token))
        return set_webhook

    monkeypatch.setattr(st, "set_webhook_sync", fake_set_webhook)
    monkeypatch.setattr(st, "_configure_bot_menu", lambda _db, token: calls["menu"].append(token))
    monkeypatch.setattr(st, "_sync_bot_commands_best_effort", lambda token: calls["sync"].append(token))
    monkeypatch.setattr(st.admin_notify_service, "send_settings_change", lambda *a, **k: None)
    return calls


def test_web_token_change_validates_removes_old_webhook_and_registers_new(db: Session, admin: User, monkeypatch):
    _seed(db)
    calls = _patch_web_network(monkeypatch)

    response = _client(db, admin).patch("/api/settings/telegram", json={"bot_token": "new:token"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert calls["get_me"] == ["new:token"]
    assert calls["delete"] == ["old:token"]
    assert _get_setting(db, "telegram_bot_token") == "new:token"
    assert calls["set_webhook"], "new webhook was not registered"
    token, url, secret = calls["set_webhook"][0]
    assert token == "new:token"
    new_secret = _get_setting(db, "telegram_webhook_secret")
    assert new_secret and new_secret != "old-secret"
    assert new_secret in url
    assert secret == new_secret
    assert _get_setting(db, "telegram_webhook_set_at")
    assert _get_setting(db, "telegram_webhook_secret_required") == "true"
    assert body["webhook_registered"] is True
    assert body.get("webhook_error", "") == ""
    assert calls["sync"] == ["new:token"]


def test_web_invalid_token_is_rejected_without_touching_saved_state(db: Session, admin: User, monkeypatch):
    _seed(db)
    calls = _patch_web_network(monkeypatch, get_me=(False, "Не удалось проверить токен бота: Unauthorized"))

    response = _client(db, admin).patch("/api/settings/telegram", json={"bot_token": "bad:token"})

    assert response.status_code == 400
    assert "Unauthorized" in response.json()["detail"]
    assert calls["delete"] == []
    assert calls["set_webhook"] == []
    assert _get_setting(db, "telegram_bot_token") == "old:token"
    assert _get_setting(db, "telegram_webhook_secret") == "old-secret"
    assert _get_setting(db, "telegram_webhook_set_at") == "2026-01-01T00:00:00+00:00"


def test_disable_interactive_delete_webhook_failure_is_not_masked(db: Session, admin: User, monkeypatch):
    _seed(db, interactive=True)
    _patch_web_network(monkeypatch, delete=(False, "Не удалось отключить бота: boom"))

    response = _client(db, admin).patch("/api/settings/telegram", json={"interactive_enabled": False})

    assert response.status_code == 502
    assert "boom" in response.json()["detail"]
    assert _get_setting(db, "telegram_bot_interactive_enabled") == "true"
    assert _get_setting(db, "telegram_webhook_set_at") == "2026-01-01T00:00:00+00:00"
    assert _get_setting(db, "telegram_webhook_secret") == "old-secret"


def test_token_change_surfaces_old_webhook_delete_failure_and_saves_token(db: Session, admin: User, monkeypatch):
    _seed(db, interactive=False)
    calls = _patch_web_network(monkeypatch, delete=(False, "Не удалось отключить бота: Unauthorized"))

    response = _client(db, admin).patch("/api/settings/telegram", json={"bot_token": "new:token"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert _get_setting(db, "telegram_bot_token") == "new:token"
    assert calls["delete"] == ["old:token"]
    assert calls["set_webhook"] == []
    assert "Unauthorized" in body["webhook_error"]
    assert body["webhook_registered"] is False
    assert _get_setting(db, "telegram_webhook_set_at") == ""
    assert _get_setting(db, "telegram_webhook_secret") == ""
    assert _get_setting(db, "telegram_webhook_secret_required") == "false"


def test_token_change_with_new_webhook_failure_keeps_token_and_reports_error(db: Session, admin: User, monkeypatch):
    _seed(db, interactive=True)
    calls = _patch_web_network(monkeypatch, set_webhook=(False, "Не удалось подключить бота: bad url"))

    response = _client(db, admin).patch("/api/settings/telegram", json={"bot_token": "new:token"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert _get_setting(db, "telegram_bot_token") == "new:token"
    assert body["webhook_registered"] is False
    assert "bad url" in body["webhook_error"]
    assert _get_setting(db, "telegram_webhook_secret"), "generated secret must survive setWebhook failure"
    assert _get_setting(db, "telegram_webhook_set_at") == ""


def test_register_webhook_commits_secret_even_when_menu_sync_fails(db: Session, monkeypatch):
    checks: list[bool] = []

    def fake_set_webhook(token, url, *, secret_token=None):
        checks.append(db.in_transaction())
        return True, ""

    def failing_menu(_db, _token):
        checks.append(db.in_transaction())
        raise HTTPException(status_code=502, detail="menu failed")

    monkeypatch.setattr(st, "set_webhook_sync", fake_set_webhook)
    monkeypatch.setattr(st, "_configure_bot_menu", failing_menu)

    with pytest.raises(HTTPException) as excinfo:
        st._register_webhook(db, _request(), "123:token")

    assert excinfo.value.detail == "menu failed"
    assert checks == [False, False], "network calls must run without an open SQLite transaction"
    assert _get_setting(db, "telegram_webhook_secret")
    assert _get_setting(db, "telegram_webhook_secret_required") == "true"
    assert _get_setting(db, "telegram_webhook_set_at")


def test_update_interactive_disable_runs_delete_without_open_transaction(db: Session, admin: User, monkeypatch):
    _seed(db, interactive=True)
    delete_checks: list[bool] = []

    def fake_delete(token):
        delete_checks.append(db.in_transaction())
        return True, ""

    monkeypatch.setattr(st, "delete_webhook_sync", fake_delete)
    monkeypatch.setattr(st.admin_notify_service, "send_settings_change", lambda *a, **k: None)

    response = update_telegram_settings(
        TelegramSettingsUpdate(interactive_enabled=False),
        _request(),
        db=db,
        admin=admin,
    )

    assert response.interactive_enabled is False
    assert delete_checks == [False]
    assert _get_setting(db, "telegram_webhook_set_at") == ""


def test_relay_check_runs_after_read_transaction_closed(db: Session, admin: User, monkeypatch):
    _seed(db, interactive=True)
    node = Node(name="relay-1", host="1.2.3.4", is_local=False, node_kind="vpn", mtls_enabled=True)
    db.add(node)
    db.commit()
    checks: list[bool] = []

    from app.services import telegram_transport

    def fake_call_via_node(node_id, call):
        checks.append(db.in_transaction())
        return {"status": 200, "body": {"ok": True, "result": {"username": "bot"}}}, "relay-1"

    def fake_delete(token):
        checks.append(db.in_transaction())
        return True, ""

    def fake_menu(_db, _token):
        checks.append(db.in_transaction())

    monkeypatch.setattr(st, "call_via_node", fake_call_via_node)
    monkeypatch.setattr(st, "delete_webhook_sync", fake_delete)
    monkeypatch.setattr(st, "_configure_bot_menu", fake_menu)
    monkeypatch.setattr(st.admin_notify_service, "send_settings_change", lambda *a, **k: None)
    monkeypatch.setattr(st, "_telegram_settings_response", lambda _db, _req: __import__("types").SimpleNamespace())
    monkeypatch.setattr(telegram_transport, "current_relay_setting", lambda: "")
    monkeypatch.setattr(telegram_transport, "_failed_until", {})

    st.update_telegram_relay(
        TelegramRelayUpdate(node_ids=[node.id]),
        _request(),
        db=db,
        admin=admin,
    )

    assert checks and not any(checks), "network calls must run outside transactions"


def _bot_context(db: Session, admin: User) -> BotContext:
    snap = TelegramBotSettingsSnapshot(
        bot_token="old:token",
        interactive_enabled=True,
        bot_username="bot",
        webhook_set_at="2026-01-01T00:00:00+00:00",
        webhook_secret_set=True,
        token_set=True,
    )
    return BotContext(
        db=db,
        bot_token="old:token",
        chat_id=424242,
        telegram_user_id="424242",
        user=admin,
        settings=snap,
        mini_app_url="https://panel.example/api/tg-mini",
    )


def _patch_bot_network(monkeypatch, *, get_me: tuple[bool, str] = (True, "")):
    sent: list[tuple[str, str]] = []
    deleted: list[tuple] = []
    calls = _patch_web_network(monkeypatch, get_me=get_me)

    async def fake_send(token, chat_id, text, **kwargs):
        sent.append((token, text))
        return True

    async def fake_delete(token, chat_id, message_id):
        deleted.append((token, chat_id, message_id))
        return True

    async def fake_edit(ctx, text, *, markup=None, message_id=None):
        sent.append((ctx.bot_token, text))

    monkeypatch.setattr(settings_handler, "send_message", fake_send)
    monkeypatch.setattr(settings_handler, "delete_message", fake_delete)
    monkeypatch.setattr(settings_handler, "_send_or_edit", fake_edit)
    monkeypatch.setattr(settings_handler, "_log_bot_action", lambda *a, **k: None)
    return calls, sent, deleted


def test_bot_token_message_is_deleted_from_chat(db: Session, admin: User, monkeypatch):
    _seed(db)
    settings_fsm.set_pending(admin.telegram_id, "token")
    _calls, sent, deleted = _patch_bot_network(monkeypatch)

    handled = asyncio.run(
        settings_handler.handle_settings_text(_bot_context(db, admin), "new:token", message_id=555)
    )

    assert handled is True
    assert deleted == [("old:token", 424242, 555)]
    assert settings_fsm.get_pending(admin.telegram_id).value == "new:token"
    assert sent and "new:token" not in sent[0][1]


def test_bot_token_change_answers_with_new_token_and_syncs_commands(db: Session, admin: User, monkeypatch):
    _seed(db)
    settings_fsm.set_pending(admin.telegram_id, "token")
    settings_fsm.set_pending_value(admin.telegram_id, "new:token")
    calls, sent, _deleted = _patch_bot_network(monkeypatch)

    asyncio.run(settings_handler.handle_settings_callback(_bot_context(db, admin), "st:tg:do:token", message_id=42))

    assert calls["get_me"] == ["new:token"]
    assert calls["delete"] == ["old:token"]
    assert len(calls["set_webhook"]) == 1 and calls["set_webhook"][0][0] == "new:token"
    assert calls["sync"] == ["new:token"]
    assert _get_setting(db, "telegram_bot_token") == "new:token"
    assert settings_fsm.get_pending(admin.telegram_id) is None
    assert any(token == "new:token" for token, _text in sent)
    assert all(token != "old:token" for token, _text in sent), sent
    confirm = next(text for token, text in sent if token == "new:token")
    assert "Токен бота обновлён" in confirm


def test_bot_invalid_token_is_reported_and_not_saved(db: Session, admin: User, monkeypatch):
    _seed(db)
    settings_fsm.set_pending(admin.telegram_id, "token")
    settings_fsm.set_pending_value(admin.telegram_id, "bad:token")
    calls, sent, _deleted = _patch_bot_network(
        monkeypatch, get_me=(False, "Не удалось проверить токен бота: Unauthorized")
    )

    asyncio.run(settings_handler.handle_settings_callback(_bot_context(db, admin), "st:tg:do:token", message_id=42))

    assert calls["delete"] == []
    assert calls["set_webhook"] == []
    assert calls["sync"] == []
    assert _get_setting(db, "telegram_bot_token") == "old:token"
    assert any("Unauthorized" in text for _token, text in sent)
