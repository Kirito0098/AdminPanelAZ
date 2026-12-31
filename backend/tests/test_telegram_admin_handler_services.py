"""Admin bot handlers use service operations with explicit actor context (ADM-07, ADM-09)."""

from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import Node, User, UserActionLog, UserRole, UserTrafficStatProtocol, VpnConfig, VpnType
from app.schemas import MessageResponse, TelegramSettingsUpdate
from app.services import admin_maintenance_operations, backup_operations
from app.services import telegram_settings_service
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.telegram_bot_handlers import settings as settings_handler
from app.services.telegram_bot_handlers import settings_backups as sb
from app.services.telegram_bot_handlers import settings_fsm
from app.services.telegram_bot_handlers import settings_monitor as sm
from app.services.telegram_bot_handlers import settings_security as sec
from app.services.telegram_bot_handlers.base import BotContext, TelegramBotSettingsSnapshot
from app.services.telegram_bot_handlers.ui import confirm_button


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


@pytest.fixture(autouse=True)
def _clear_fsm():
    settings_fsm.clear_all()
    yield
    settings_fsm.clear_all()


def _ctx(db: Session, admin: User, *, telegram_user_id: str = "424242") -> BotContext:
    return BotContext(
        db=db,
        bot_token="123:token",
        chat_id=int(telegram_user_id),
        telegram_user_id=telegram_user_id,
        user=admin,
        settings=TelegramBotSettingsSnapshot(
            bot_token="123:token",
            interactive_enabled=True,
            bot_username="bot",
            webhook_set_at="",
            webhook_secret_set=True,
            token_set=True,
        ),
        mini_app_url="https://panel.example/api/tg-mini",
    )


@pytest.fixture()
def admin(db: Session) -> User:
    user = User(
        username="bot_admin",
        password_hash="x",
        role=UserRole.admin,
        is_active=True,
        telegram_id="424242",
    )
    db.add(user)
    db.commit()
    return user


@pytest.fixture()
def quiet_bot(monkeypatch):
    sent: list[str] = []

    async def fake_send(_token, _chat_id, text, **_kwargs):
        sent.append(str(text))
        return True

    async def fake_edit(_ctx, _text, *, markup=None, message_id=None):
        return None

    async def admin_ok(*_a, **_k):
        return True

    monkeypatch.setattr(settings_handler, "send_message", fake_send)
    monkeypatch.setattr(settings_handler, "_send_or_edit", fake_edit)
    monkeypatch.setattr(sb, "send_message", fake_send)
    monkeypatch.setattr(sb, "_send_or_edit", fake_edit)
    monkeypatch.setattr(sec, "send_message", fake_send)
    monkeypatch.setattr(sec, "_send_or_edit", fake_edit)
    monkeypatch.setattr(sb, "_require_admin_ctx", admin_ok)
    monkeypatch.setattr(sec, "_require_admin_ctx", admin_ok)
    monkeypatch.setattr(settings_handler, "_require_admin_ctx", admin_ok)
    return sent


def _audit_rows(db: Session) -> list[UserActionLog]:
    return db.query(UserActionLog).order_by(UserActionLog.id).all()


def test_bot_settings_toggle_writes_single_audit_without_router(db: Session, admin: User, monkeypatch, quiet_bot):
    from app.routers import settings_telegram as router_module

    def _fail(*_a, **_k):
        raise AssertionError("bot handler must not call FastAPI router functions")

    for name in (
        "update_telegram_settings",
        "test_telegram",
        "register_telegram_webhook",
        "unregister_telegram_webhook",
        "_telegram_settings_response",
    ):
        monkeypatch.setattr(router_module, name, _fail)
    monkeypatch.setattr(router_module.admin_notify_service, "send_settings_change", lambda *_a, **_k: None)

    asyncio.run(settings_handler.handle_settings_callback(_ctx(db, admin), "st:tg:ne:1", message_id=5))

    rows = [row for row in _audit_rows(db) if row.action == "settings_telegram_update"]
    assert len(rows) == 1
    assert rows[0].remote_addr == "telegram:424242"
    assert "source=telegram_bot" in (rows[0].details or "")
    assert _get_setting(db, "telegram_notify_enabled") == "true"


def test_bot_apply_telegram_patch_uses_explicit_actor_timezone(db: Session, admin: User, monkeypatch):
    admin.timezone = "Europe/Moscow"
    db.commit()
    captured: dict[str, object] = {}

    def fake_notify(db_arg, actor, settings_key, **kwargs):
        captured["actor"] = actor
        captured["settings_key"] = settings_key

    monkeypatch.setattr(
        "app.services.telegram_settings_service.notify_admin_settings_change", fake_notify
    )

    settings_handler._apply_telegram_patch(
        _ctx(db, admin),
        TelegramSettingsUpdate(notify_on_backup=True),
        log_details="field=notify_on_backup; value=True",
    )

    actor = captured["actor"]
    assert actor.source == "telegram_bot"
    assert actor.remote_addr == "telegram:424242"
    assert actor.client_timezone == "Europe/Moscow"


def test_bot_security_update_writes_single_audit_without_router(db: Session, admin: User, monkeypatch, quiet_bot):
    from app.routers import security as router_module

    def _fail(*_a, **_k):
        raise AssertionError("bot handler must not call FastAPI router functions")

    monkeypatch.setattr(router_module, "update_security", _fail)
    monkeypatch.setattr(router_module, "add_temp_whitelist", _fail)
    monkeypatch.setattr(router_module, "remove_temp_whitelist", _fail)
    monkeypatch.setattr(router_module, "unban_scanner_ip", _fail)
    monkeypatch.setattr(
        "app.services.security.SecurityService.sync_whitelist_port_firewall",
        lambda self, _db: False,
    )

    asyncio.run(sec.handle_security_callback(_ctx(db, admin), "st:sec:ip:0", message_id=5))
    asyncio.run(sec.handle_security_callback(_ctx(db, admin), "st:sec:scan:0", message_id=5))

    rows = [row for row in _audit_rows(db) if row.action == "security_settings_update"]
    assert len(rows) == 2
    assert all(row.remote_addr == "telegram:424242" for row in rows)
    assert not [row for row in _audit_rows(db) if row.action == "settings_security_update"]


def test_bot_backup_settings_update_writes_single_audit_without_router(db: Session, admin: User, monkeypatch, quiet_bot):
    from app.routers import backups as router_module

    def _fail(*_a, **_k):
        raise AssertionError("bot handler must not call FastAPI router functions")

    monkeypatch.setattr(router_module, "update_backup_settings", _fail)
    monkeypatch.setattr(sb, "_list_backups", lambda: [])

    asyncio.run(sb.handle_backups_callback(_ctx(db, admin), "st:bk:az:1", message_id=5))

    rows = [row for row in _audit_rows(db) if row.action == "settings_backup_update"]
    assert len(rows) == 1
    assert rows[0].remote_addr == "telegram:424242"
    assert _get_setting(db, "backup_az_enabled") == "true"


@pytest.mark.parametrize("az_enabled,awg2_enabled", [(True, True), (True, False), (False, False)])
def test_manual_backup_from_bot_honors_configured_toggles(
    db: Session, admin: User, monkeypatch, quiet_bot, az_enabled: bool, awg2_enabled: bool
):
    _set_setting(db, "backup_az_enabled", "true" if az_enabled else "false")
    _set_setting(db, "backup_awg2_enabled", "true" if awg2_enabled else "false")
    db.commit()
    captured: dict[str, object] = {}

    def fake_create(db_arg, payload, actor):
        captured["payload"] = payload
        captured["actor"] = actor
        return SimpleNamespace(file_name="adminpanelaz_test.tar.gz", warnings=[])

    monkeypatch.setattr(backup_operations, "create_backup", fake_create)
    monkeypatch.setattr(sb, "_list_backups", lambda: [])
    from app.routers import backups as router_module

    monkeypatch.setattr(
        router_module,
        "create_backup",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("router must not be called")),
    )

    confirm_button(_ctx(db, admin), "", "st:bk:do:create")
    asyncio.run(sb.handle_backups_callback(_ctx(db, admin), "st:bk:do:create", message_id=5))

    payload = captured["payload"]
    assert payload.include_antizapret_backup is az_enabled
    assert payload.include_awg2_backup is awg2_enabled
    assert payload.include_configs is True
    assert captured["actor"].source == "telegram_bot"


def test_bot_telegram_test_uses_service_without_router(db: Session, admin: User, monkeypatch, quiet_bot):
    from app.routers import settings_telegram as router_module

    def _fail(*_a, **_k):
        raise AssertionError("bot handler must not call FastAPI router functions")

    monkeypatch.setattr(router_module, "test_telegram", _fail)
    monkeypatch.setattr(router_module, "register_telegram_webhook", _fail)
    monkeypatch.setattr(router_module, "unregister_telegram_webhook", _fail)
    monkeypatch.setattr(router_module.admin_notify_service, "send_settings_change", lambda *_a, **_k: None)
    monkeypatch.setattr(
        telegram_settings_service,
        "send_test_telegram_message",
        lambda _db: MessageResponse(message="Тестовое сообщение отправлено (1 из 1)"),
    )

    asyncio.run(settings_handler.handle_settings_callback(_ctx(db, admin), "st:tg:test", message_id=5))

    assert quiet_bot
    rows = [row for row in _audit_rows(db) if row.action == "settings_telegram_test"]
    assert len(rows) == 1
    assert rows[0].remote_addr == "telegram:424242"


def test_backup_create_handler_does_not_block_event_loop(db: Session, admin: User, monkeypatch, quiet_bot):
    on_loop_thread: list[bool] = []

    def fake_create(_db, _payload, _actor):
        on_loop_thread.append(threading.current_thread() is threading.main_thread())
        return SimpleNamespace(file_name="slow.tar.gz", warnings=[])

    monkeypatch.setattr(backup_operations, "create_backup", fake_create)
    monkeypatch.setattr(sb, "_list_backups", lambda: [])
    _set_setting(db, "backup_az_enabled", "false")
    _set_setting(db, "backup_awg2_enabled", "false")
    db.commit()

    confirm_button(_ctx(db, admin), "", "st:bk:do:create")
    asyncio.run(sb.handle_backups_callback(_ctx(db, admin), "st:bk:do:create", message_id=5))

    assert on_loop_thread == [False]


def test_reboot_from_bot_does_not_call_router_and_runs_in_service(db: Session, admin: User, monkeypatch, quiet_bot):
    from app.routers import settings_reboot as router_module

    def _fail(*_a, **_k):
        raise AssertionError("bot handler must not call FastAPI router functions")

    monkeypatch.setattr(router_module, "schedule_server_reboot", _fail)
    monkeypatch.setattr(router_module, "cancel_server_reboot", _fail)
    called: dict[str, object] = {}

    def fake_schedule(_db, payload, actor):
        called["payload"] = payload
        called["actor"] = actor
        return SimpleNamespace(
            reboot_id="r-1",
            node_id=payload.node_id,
            node_name="node-1",
            scheduled_by=actor.username,
            created_at=__import__("datetime").datetime(2026, 1, 1),
            execute_at=__import__("datetime").datetime(2026, 1, 1),
            delay_seconds=15,
            warning=None,
        )

    monkeypatch.setattr(admin_maintenance_operations, "schedule_server_reboot", fake_schedule)
    node = SimpleNamespace(id=7, name="node-1")
    db.get = MagicMock(return_value=node)
    from app.services.telegram_bot_handlers import settings_maintenance as smnt

    monkeypatch.setattr(smnt, "_get_node", lambda _db, _id: node)
    monkeypatch.setattr(smnt, "send_message", AsyncMock())
    monkeypatch.setattr(smnt, "_require_admin_ctx", AsyncMock(return_value=True))

    confirm_button(_ctx(db, admin), "", "st:mnt:reboot:do:7")
    asyncio.run(smnt.handle_maintenance_callback(_ctx(db, admin), "st:mnt:reboot:do:7", message_id=5))

    assert called["payload"].node_id == 7
    assert called["actor"].remote_addr == "telegram:424242"


@pytest.mark.parametrize(
    ("operation", "suffix"), [("run_doall", "doall"), ("recreate_profiles", "recreate"), ("restart_service", "rst:0")]
)
def test_maintenance_runs_only_on_the_node_named_in_the_question(
    db: Session, admin: User, monkeypatch, operation, suffix
):
    from app.services.telegram_bot_handlers import settings_maintenance as smnt

    asked, other = Node(id=1, name="berlin", host="h1"), Node(id=2, name="paris", host="h2")
    db.add_all([asked, other])
    db.commit()
    active = {"node": asked}
    run = MagicMock(return_value={"message": "ok"} if suffix != "rst:0" else MessageResponse(message="ok"))
    monkeypatch.setattr(admin_maintenance_operations, operation, run)
    monkeypatch.setattr(smnt, "get_active_node", lambda _db: active["node"])
    monkeypatch.setattr(smnt, "_require_admin_ctx", AsyncMock(return_value=True))
    monkeypatch.setattr(smnt, "send_message", AsyncMock())
    edit = AsyncMock()
    monkeypatch.setattr(smnt, "_send_or_edit", edit)

    def ask() -> str:
        asyncio.run(smnt.handle_maintenance_callback(_ctx(db, admin), f"st:mnt:cfrm:{suffix}", message_id=5))
        assert active["node"].name in edit.call_args.args[1]
        return edit.call_args.kwargs["markup"]["inline_keyboard"][0][0]["callback_data"]

    button = ask()
    active["node"] = other
    asyncio.run(smnt.handle_maintenance_callback(_ctx(db, admin), button, message_id=5))
    run.assert_not_called()

    asyncio.run(smnt.handle_maintenance_callback(_ctx(db, admin), ask(), message_id=5))
    run.assert_called_once()


def test_subscriber_traffic_covers_every_node_with_their_configs(db: Session, monkeypatch):
    from app.services.telegram_bot_handlers import traffic

    user = User(username="ivan", password_hash="x", role=UserRole.user, is_active=True)
    db.add_all([user, Node(id=1, name="berlin", host="h1"), Node(id=2, name="paris", host="h2")])
    db.flush()
    for node_id, owner_id in ((1, user.id), (2, user.id)):
        db.add(VpnConfig(node_id=node_id, client_name="ivan", vpn_type=VpnType.openvpn, owner_id=owner_id))
    for node_id, name, total in ((1, "ivan", 10), (2, "ivan", 200), (2, "stranger", 5000)):
        db.add(
            UserTrafficStatProtocol(
                node_id=node_id, common_name=name, protocol_type="openvpn", total_received=total, total_sent=0
            )
        )
    db.commit()
    monkeypatch.setattr(
        traffic, "live_active_names_by_protocol_for_node", lambda _db, node: traffic.db_active_names_by_protocol(_db, node.id)
    )

    clients, nodes, reason = traffic.collect_traffic(db, user)

    assert reason == ""
    assert [node.name for node in nodes] == ["berlin", "paris"]
    assert {(item["node_id"], item["total_bytes"]) for item in clients} == {(1, 10), (2, 200)}


def test_monitor_update_uses_service_without_router(db: Session, admin: User, monkeypatch, quiet_bot):
    from app.routers import settings as router_module

    def _fail(*_a, **_k):
        raise AssertionError("bot handler must not call FastAPI router functions")

    monkeypatch.setattr(router_module, "update_monitor_settings", _fail)
    monkeypatch.setattr(router_module.admin_notify_service, "send_settings_change", lambda *_a, **_k: None)
    captured: dict[str, object] = {}

    def fake_update(db_arg, payload, actor):
        captured["payload"] = payload
        captured["actor"] = actor
        return SimpleNamespace(
            cpu_threshold=payload.cpu_threshold or 90,
            ram_threshold=payload.ram_threshold or 85,
            interval_seconds=payload.interval_seconds or 60,
            cooldown_minutes=payload.cooldown_minutes or 10,
            sustained_seconds=payload.sustained_seconds or 30,
        )

    monkeypatch.setattr(admin_maintenance_operations, "update_monitor_settings", fake_update)
    monkeypatch.setattr(sm, "handle_settings_monitor", AsyncMock())
    settings_fsm.set_pending(admin.telegram_id, "mon_cpu")

    asyncio.run(sm.handle_monitor_text(_ctx(db, admin), "77"))

    assert captured["payload"].cpu_threshold == 77
    assert captured["actor"].source == "telegram_bot"


def test_operator_extension_is_single_use_and_stale_buttons_cannot_spend_new_confirmation(db, admin, monkeypatch):
    from datetime import datetime, timedelta

    from app.services.telegram_bot import _dispatch_callback
    from app.services.telegram_bot_handlers import menu, operator_menu as op
    from app.services.telegram_bot_handlers.fsm_reset import reset_user_flows

    ctx = _ctx(db, admin)
    initial = datetime.utcnow() + timedelta(days=5)
    user = User(username="sample", role=UserRole.user, password_hash="x", access_until=initial)
    db.add(user)
    db.commit()
    monkeypatch.setattr(menu, "_feature_on", lambda key: True)
    monkeypatch.setattr(op, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda name: True))
    send = AsyncMock()
    monkeypatch.setattr(op, "send_or_edit", send)
    monkeypatch.setattr("app.services.user_access_extend.send_tg_message", MagicMock())
    monkeypatch.setattr("app.services.user_subscription.sync_owned_clients_access_until", lambda *_a, **_kw: {})

    def callback(data):
        asyncio.run(_dispatch_callback(ctx, data, message_id=1))

    def prompt():
        callback(f"nav:extend30:{user.id}")
        rows = send.await_args.kwargs["markup"]["inline_keyboard"]
        return rows[0][0]["callback_data"]

    first = prompt()
    callback(f"nav:subscriber:{user.id}")
    callback(first)
    second = prompt()
    reset_user_flows(ctx.telegram_user_id)
    callback(second)
    old = prompt()
    current = prompt()
    callback(old)
    assert user.access_until == initial
    callback(current)
    callback(current)
    db.refresh(user)
    assert user.access_until == initial + timedelta(days=30)
    assert db.query(UserActionLog).filter_by(action="user_extend", target_user_id=user.id).count() == 1


def test_operator_search_does_not_expose_admin_or_deleted_subscribers(db, admin, monkeypatch):
    from app.services.telegram_bot_handlers import operator_menu as op

    ctx = _ctx(db, admin)
    user = User(username="bot_sub", role=UserRole.user, password_hash="x", telegram_id="9020")
    db.add_all([user, User(username="bot_removed", role=UserRole.user, password_hash="x",
                           provision_state="pending_deletion")])
    db.commit()
    monkeypatch.setattr(op, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda name: True))
    send = AsyncMock()
    monkeypatch.setattr(op, "send_or_edit", send)
    asyncio.run(op.handle_operator(ctx, "subscribers"))
    try:
        for query in ("bot_", "9020", f"#{user.id}"):
            assert asyncio.run(op.handle_search_text(ctx, query))
            rows = send.await_args.kwargs["markup"]["inline_keyboard"]
            results = [b["callback_data"] for row in rows for b in row if b["callback_data"].startswith("nav:subscriber:")]
            assert results == [f"nav:subscriber:{user.id}"]
    finally:
        op.clear_search(ctx.telegram_user_id)


def test_node_link_checks_admin_and_feature_before_opening_node(db, admin, monkeypatch):
    from app.services.telegram_bot_handlers import nodes, start

    ctx = _ctx(db, admin)
    enabled = {"value": False}
    feature = SimpleNamespace(is_enabled=lambda key: enabled["value"])
    monkeypatch.setattr(nodes, "get_feature_service", lambda: feature)
    monkeypatch.setattr(nodes, "send_message", AsyncMock())
    monkeypatch.setattr("app.services.telegram_widgets.send_hub", AsyncMock(return_value=True))
    lookup = MagicMock(return_value=None)
    monkeypatch.setattr(nodes, "_get_node", lookup)
    asyncio.run(start.handle_start(ctx, payload="node_42"))
    lookup.assert_not_called()
    enabled["value"] = True
    asyncio.run(start.handle_start(ctx, payload="node_123456789012345678901234"))
    lookup.assert_not_called()
    asyncio.run(start.handle_start(ctx, payload="node_42"))
    lookup.assert_called_once_with(db, 42)
    admin.role = UserRole.user
    asyncio.run(start.handle_start(ctx, payload="node_42"))
    lookup.assert_called_once()
