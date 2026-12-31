"""Hub-виджет: меню по ролям и защита админских действий."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from unittest.mock import AsyncMock, MagicMock

from app.models import User, UserRole
from app.services.telegram_widgets import access_request, hub


class _Query:
    def __init__(self, db):
        self.db = db

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def count(self):
        return self.db.pending

    def first(self):
        return self.db.row

    def all(self):
        return []

    def update(self, *args, **kwargs):
        return 0

    def delete(self, **kwargs):
        return 0


class _FakeDb:
    def __init__(self, *, user=None, row=None, pending=0):
        self.user = user
        self.row = row
        self.pending = pending
        self.active = False
        self.commits = 0
        self.deleted = []

    def commit(self):
        self.commits += 1
        self.active = False

    def rollback(self):
        self.active = False

    def in_transaction(self):
        return self.active

    def get(self, model, pk):
        return self.user if model is User else self.row

    def query(self, model):
        self.active = True
        return _Query(self)

    def add(self, obj):
        self.active = True

    def delete(self, obj):
        self.deleted.append(obj)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _new_session_for(db):
    return lambda: db


def _row():
    return SimpleNamespace(
        id=7,
        kind=hub.KIND_HUB,
        telegram_id="42",
        chat_id="42",
        message_id=100,
        last_state='{"v":"menu","r":"admin"}',
    )


def _query(data: str):
    return {
        "id": "wq-1",
        "from": {"id": 42, "username": "admin"},
        "chat": {"id": 42, "type": "private"},
        "message_id": 100,
        "data": data,
    }


def _wire(monkeypatch):
    answered = AsyncMock(return_value=True)
    edited = AsyncMock(return_value=True)
    monkeypatch.setattr(hub, "answer_widget_query", answered)
    monkeypatch.setattr("app.services.telegram_widgets.common.edit_widget_data", edited)

    async def fake_build_state(db, **kwargs):
        return {"v": kwargs.get("view", "menu")}

    monkeypatch.setattr(hub, "build_state", fake_build_state)
    return answered, edited


def _admin_user():
    return SimpleNamespace(role=UserRole.admin, username="admin", access_until=None)


def _plain_user():
    return SimpleNamespace(role=UserRole.user, username="ivan", access_until=None, suspended_at=None, traffic_limit_blocked=False)


def test_admin_menu_lists_queue_and_modules(monkeypatch):
    monkeypatch.setattr("app.services.user_messages.unread_total", lambda db: 2)
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    monkeypatch.setattr(hub, "_pending_count", lambda db: 3)

    state = asyncio.run(hub.build_state(_FakeDb(), telegram_id="42", view="menu"))

    assert state["r"] == "admin"
    assert "pc" not in state
    assert state["m"][1][3] == 2
    assert [item[2] for item in state["m"][:7]] == [
        "v:requests", "a:inbox", "v:status", "a:configs", "v:nodes", "v:traffic", "a:settings"
    ]
    assert state["m"][0][3] == 3


@pytest.mark.parametrize(("status", "can_request"), [("none", True), ("pending", False), ("expired", True)])
def test_guest_menu_hides_admin_actions(monkeypatch, status, can_request):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: None)
    monkeypatch.setattr(hub, "_accept_requests", lambda db: True)
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    monkeypatch.setattr(hub, "_guest_status", lambda db, tid: status)

    state = asyncio.run(hub.build_state(_FakeDb(), telegram_id="42", view="menu"))

    assert state["r"] == "guest"
    actions = {item[2] for item in state["m"]}
    assert ("a:request_access" in actions) == can_request
    assert "v:status" in actions
    assert "a:settings" not in actions


def test_guest_cannot_run_admin_action(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: None)
    monkeypatch.setattr(hub, "_accept_requests", lambda db: True)
    dispatch_action = AsyncMock()
    monkeypatch.setattr(
        "app.services.telegram_bot_handlers.menu._dispatch_action", dispatch_action
    )
    answered, _ = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("a:settings"), bot_token="t"))

    dispatch_action.assert_not_awaited()
    assert answered.await_args.kwargs["data"] == '{"e":"forbidden"}'


def test_guest_cannot_decide_requests(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: None)
    decided = MagicMock()
    monkeypatch.setattr(hub, "_decide", decided)
    answered, _ = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("q:a:5"), bot_token="t"))

    decided.assert_not_called()
    assert answered.await_args.kwargs["data"] == '{"e":"forbidden"}'


def test_admin_approves_from_queue_and_refreshes_view(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    monkeypatch.setattr(hub, "_decide", lambda *args, **kwargs: "ok")
    answered, edited = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("q:a:5"), bot_token="t"))

    assert answered.await_args.kwargs["data"] == '{"ok":1}'
    edited.assert_awaited_once()


def test_admin_reject_reports_already_decided(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    monkeypatch.setattr(hub, "_decide", lambda *args, **kwargs: "decided")
    answered, edited = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("q:r:5"), bot_token="t"))

    assert answered.await_args.kwargs["data"] == '{"e":"decided"}'
    edited.assert_not_awaited()


def test_view_switch_edits_state_without_new_message(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _plain_user())
    answered, edited = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("v:traffic"), bot_token="t"))

    assert answered.await_args.kwargs["data"] == '{"ok":1}'
    edited.assert_awaited_once()
    assert "traffic" in edited.await_args.kwargs["chat_data"]


def test_guest_cannot_open_role_views(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: None)
    answered, edited = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("v:nodes"), bot_token="t"))
    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("v:configs"), bot_token="t"))

    assert answered.await_args.kwargs["data"] == '{"e":"forbidden"}'
    edited.assert_not_awaited()


def test_user_cannot_open_admin_nodes_view(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _plain_user())
    answered, edited = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("v:nodes"), bot_token="t"))

    assert answered.await_args.kwargs["data"] == '{"e":"forbidden"}'
    edited.assert_not_awaited()


def test_user_can_open_configs_view(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _plain_user())
    answered, edited = _wire(monkeypatch)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("v:configs"), bot_token="t"))

    assert answered.await_args.kwargs["data"] == '{"ok":1}'
    edited.assert_awaited_once()


def test_configs_view_lists_config_with_traffic(monkeypatch):
    from datetime import datetime

    user = _plain_user()
    user.id = 5
    db = _FakeDb(user=user)
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: user)
    monkeypatch.setattr(hub, "_new_session", _new_session_for(db))
    config = SimpleNamespace(
        id=12,
        client_name="ivan-phone",
        vpn_type=SimpleNamespace(value="wireguard"),
        node_id=1,
        expires_at=datetime(2026, 12, 31),
        cert_expires_at=None,
    )
    monkeypatch.setattr(
        "app.services.telegram_bot_data.list_user_configs", lambda db, user: [config]
    )
    monkeypatch.setattr(
        "app.services.telegram_bot_data.node_labels", lambda db, ids: {1: "nl-1"}
    )
    monkeypatch.setattr(
        "app.services.telegram_bot_handlers.traffic.traffic_by_client",
        lambda db, user: {(1, "ivan-phone"): 1024},
    )

    state = asyncio.run(hub.build_state(db, telegram_id="42", view="configs"))

    item = state["cf"]["c"][0]
    assert item["n"] == "ivan-phone"
    assert item["p"] == "WG/AWG 1.5"
    assert item["nd"] == "nl-1"
    assert item["d"] == "31.12.26"
    assert item["t"] == "1.0 КБ"


def test_awg2_module_label_is_unified(monkeypatch):
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)

    more_items = [item[1] for item in hub._more_items()]
    help_items = [item[1] for item in hub._help_items(_FakeDb(), "admin")]

    assert "AWG 2.0" in more_items
    assert any(label.startswith("/awg2") and "AWG 2.0" in label for label in help_items)


def test_nodes_view_marks_active_node(monkeypatch):
    from app.models import NodeStatus

    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_pending_count", lambda db: 0)
    nodes = [
        SimpleNamespace(id=1, name="nl-1", status=NodeStatus.online),
        SimpleNamespace(id=2, name="msk-1", status=NodeStatus.offline),
    ]
    monkeypatch.setattr(
        "app.services.telegram_bot_handlers.nodes._list_nodes", lambda db: nodes
    )
    monkeypatch.setattr("app.services.node_manager.get_active_node_id", lambda db: 1)

    state = asyncio.run(hub.build_state(_FakeDb(), telegram_id="42", view="nodes"))

    assert state["nl"]["c"][0] == {"i": 1, "n": "nl-1", "s": "on", "a": 1}
    assert state["nl"]["c"][1]["s"] == "off"
    assert state["nl"]["c"][1]["a"] == 0


# Всё, что виджет может показать сам. Новый пункт меню обязан быть видом (v:),
# обновлением (r) или осознанно добавленным исключением из списка ниже.
_MESSAGE_ACTIONS = {
    "a:inbox",
    "a:requests",
    "a:configs",  # полный список с фильтрами/пагинацией
    "a:nodes",  # полный список узлов
    "a:settings",  # формы настроек
    "a:unlock",  # FSM: срок и протоколы вводятся текстом
    "a:redeem_unlock",  # FSM активации ключа
    "a:pay_request",  # заявка + фото чека
    "a:admin_chat",  # режим переписки
    "a:request_more_config",  # действие-заявка, не экран
    "a:request_access",  # отправляет карточку-виджет заявки
    "a:portal",  # отдельная карточка-виджет ссылки портала
}


def _all_items(monkeypatch, role: str) -> list[list[str]]:
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    monkeypatch.setattr(hub, "_accept_requests", lambda db: True)
    items = hub._menu_items(_FakeDb(), role, 0)
    if role == "admin":
        items = items + hub._more_items()
    items = items + hub._help_items(_FakeDb(), role)
    return items


def test_every_widget_target_is_a_view_or_known_message_action(monkeypatch):
    monkeypatch.setattr("app.services.user_messages.unread_total", lambda db: 2)
    for role in ("admin", "user", "guest"):
        for item in _all_items(monkeypatch, role):
            target = item[2]
            assert target.startswith("v:") or target in ("r", "a:home") or target in _MESSAGE_ACTIONS, (
                role,
                item,
            )


# --- telegram-03-F1: снимок узла не блокирует bot-loop и не держит сессию ---

def test_status_snapshot_runs_off_the_bot_session(monkeypatch):
    user = _admin_user()
    user.id = 5
    db = _FakeDb(user=user)
    seen: list[bool] = []

    def fake_summary(session, _user):
        seen.append(threading.current_thread() is not threading.main_thread())
        return {
            "total_configs": 2,
            "connected_openvpn": 1,
            "connected_wireguard": 1,
            "server_ip": "10.0.0.1",
            "node_name": "nl-1",
        }

    monkeypatch.setattr("app.services.telegram_bot_data.build_dashboard_summary", fake_summary)
    monkeypatch.setattr(hub, "_new_session", _new_session_for(db))
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: user)
    monkeypatch.setattr(hub, "_pending_count", lambda db: 0)

    state = asyncio.run(hub.build_state(db, telegram_id="42", view="status"))

    assert seen == [True]
    assert state["st"]["node"] == "nl-1"
    assert state["st"]["on"] == 2


def test_status_snapshot_timeout_renders_no_data(monkeypatch):
    user = _admin_user()
    user.id = 5
    db = _FakeDb(user=user)

    def slow_summary(_session, _user):
        time.sleep(0.5)
        return {}

    monkeypatch.setattr("app.services.telegram_bot_data.build_dashboard_summary", slow_summary)
    monkeypatch.setattr(hub, "_new_session", _new_session_for(db))
    monkeypatch.setattr(hub, "_SNAPSHOT_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: user)
    monkeypatch.setattr(hub, "_pending_count", lambda db: 0)

    state = asyncio.run(hub.build_state(db, telegram_id="42", view="status"))

    assert "st" not in state


# --- HW-02: чтение вида хаба не пишет и не коммитит заявки ---

def test_hub_build_state_does_not_purge_or_commit_on_read(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_pending_count", lambda db: 0)
    db = _FakeDb()

    asyncio.run(hub.build_state(db, telegram_id="42", view="menu"))
    asyncio.run(hub.build_state(db, telegram_id="42", view="requests"))

    assert db.commits == 0


# --- telegram-03-F2: старую карточку убираем только после успешной отправки ---

def _send_widget_fixture(monkeypatch, result):
    monkeypatch.setattr(hub, "widgets_enabled", lambda: True)
    sent = AsyncMock(return_value=result)
    deleted = AsyncMock(return_value=True)
    monkeypatch.setattr(hub, "send_widget", sent)
    monkeypatch.setattr(hub, "delete_message", deleted)

    async def fake_build_state(db, **kwargs):
        return {"v": kwargs.get("view", "menu"), "r": "admin"}

    monkeypatch.setattr(hub, "build_state", fake_build_state)
    return sent, deleted


@pytest.mark.parametrize(
    ("result", "expected_ok", "old_card_replaced"),
    [
        ({}, False, False),
        ({"message_id": 101}, True, True),
    ],
)
def test_send_hub_replaces_old_card_only_after_widget_is_sent(
    monkeypatch, result, expected_ok, old_card_replaced
):
    old = _row()
    db = _FakeDb(row=old)
    sent, deleted = _send_widget_fixture(monkeypatch, result)

    ok = asyncio.run(hub.send_hub(db, bot_token="t", chat_id="42", telegram_id="42"))

    assert ok is expected_ok
    if old_card_replaced:
        sent.assert_awaited_once()
        deleted.assert_awaited_once()
        assert db.deleted == [old]
    else:
        assert db.deleted == []
        deleted.assert_not_awaited()


# --- telegram-03-F11: /portal доступен админу ---

def test_admin_can_open_portal_action(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    answered = AsyncMock(return_value=True)
    monkeypatch.setattr(hub, "answer_widget_query", answered)
    monkeypatch.setattr(hub, "_set_view", AsyncMock())
    monkeypatch.setattr(
        "app.services.telegram_bot.load_telegram_bot_settings_snapshot",
        lambda _db: SimpleNamespace(bot_token="t"),
    )
    monkeypatch.setattr(
        "app.services.telegram_bot.resolve_user", lambda db, tid: _admin_user()
    )
    portal = AsyncMock()
    monkeypatch.setattr("app.services.telegram_bot_handlers.portal.handle_portal", portal)

    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("a:portal"), bot_token="t"))

    assert answered.await_args.kwargs["data"] == '{"ok":1}'
    portal.assert_awaited_once()


# --- telegram-03-F12: матрица видов уважает фича-тоглы ---

def test_view_matrix_honors_feature_toggles(monkeypatch):
    monkeypatch.setattr(hub, "_feature_on", lambda key: key != "routing")

    assert hub._view_allowed("admin", "cidr") is False
    assert hub._view_allowed("admin", "warper") is True
    labels = [item[1] for item in hub._help_items(_FakeDb(), "admin")]
    assert not any("/cidr" in label for label in labels)
    assert any("/warper" in label for label in labels)


def test_nodes_view_hidden_when_nodes_module_disabled(monkeypatch):
    monkeypatch.setattr("app.services.user_messages.unread_total", lambda db: 2)
    monkeypatch.setattr(hub, "_feature_on", lambda key: key != "nodes")
    monkeypatch.setattr(hub, "_accept_requests", lambda db: True)

    assert hub._view_allowed("admin", "nodes") is False
    assert hub._view_allowed("admin", "more") is True
    targets = [item[2] for item in hub._menu_items(_FakeDb(), "admin", 0) + hub._help_items(_FakeDb(), "admin")]
    assert "v:nodes" not in targets
    assert "nodes" not in hub._allowed_actions(_FakeDb(), None, "admin")

    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    assert hub._view_allowed("admin", "nodes") is True
    assert "nodes" in hub._allowed_actions(_FakeDb(), None, "admin")


# --- telegram-03-F10: истёкшая заявка видна гостю ---

def test_expired_guest_request_is_reported_as_expired(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: None)
    monkeypatch.setattr(hub, "_guest_status", lambda db, tid: "expired")

    state = asyncio.run(hub.build_state(_FakeDb(), telegram_id="42", view="status"))

    assert state["g"] == "expired"
    assert "expired" in access_request._STATUS_CAPTION


@pytest.mark.parametrize("data", ["v:requests", "q:a:5", "q:r:5", "a:requests", "a:inbox"])
def test_disabled_admin_modules_block_menu_refresh_and_old_buttons(monkeypatch, data):
    db = _FakeDb()
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_feature_on", lambda key: key not in {"user_provisioning", "user_messaging"})
    decided = MagicMock()
    monkeypatch.setattr(hub, "_decide", decided)
    state = asyncio.run(hub.build_state(db, telegram_id="42", view="requests"))
    assert state["v"] == "menu" and "q" not in state
    assert not {"v:requests", "a:inbox"}.intersection(item[2] for item in state["m"])
    answered, edited = _wire(monkeypatch)
    asyncio.run(hub.handle_query(db, _row(), _query(data), bot_token="t"))
    assert answered.await_args.kwargs["data"] == '{"e":"forbidden"}'
    edited.assert_not_awaited()
    decided.assert_not_called()


def test_widget_inbox_is_admin_only(monkeypatch):
    monkeypatch.setattr("app.services.user_messages.unread_total", lambda db: 2)
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    monkeypatch.setattr(hub, "_accept_requests", lambda db: True)
    for role in ("guest", "user", "admin"):
        db = _FakeDb()
        actions = {item[2] for item in hub._menu_items(db, role, 0)}
        assert ("a:inbox" in actions) == (role == "admin")
        assert ("inbox" in hub._allowed_actions(db, None, role)) == (role == "admin")


def test_widget_full_queue_opens_page_zero_without_reopening_hub(monkeypatch):
    monkeypatch.setattr(hub, "resolve_user", lambda db, tid: _admin_user())
    monkeypatch.setattr(hub, "_feature_on", lambda key: True)
    ctx = object()
    monkeypatch.setattr("app.services.telegram_bot._build_context", lambda *args, **kwargs: ctx)
    dispatch = AsyncMock()
    monkeypatch.setattr("app.services.telegram_bot_handlers.menu._dispatch_action", dispatch)
    _wire(monkeypatch)
    asyncio.run(hub.handle_query(_FakeDb(), _row(), _query("a:requests"), bot_token="t"))
    dispatch.assert_awaited_once_with(ctx, "requests", argument=0)


def test_guest_status_ignores_other_request_types_and_expired_pending():
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.models import UserAccessRequest
    from app.services.user_access_requests import PENDING_REQUEST_TTL_DAYS

    engine = create_engine("sqlite://")
    UserAccessRequest.__table__.create(engine)
    with Session(engine) as db:
        now = datetime.now(UTC).replace(tzinfo=None)
        guest = UserAccessRequest(telegram_id="42", request_type="new_user", created_at=now)
        db.add_all([guest, UserAccessRequest(telegram_id="42", request_type="extend_access", created_at=now)])
        db.flush()
        assert hub._guest_status(db, "42") == "pending"
        guest.created_at = now - timedelta(days=PENDING_REQUEST_TTL_DAYS + 1)
        db.flush()
        assert hub._guest_status(db, "42") == "expired"
        assert guest.status == "pending"
