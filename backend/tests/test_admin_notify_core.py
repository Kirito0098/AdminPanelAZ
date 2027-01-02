from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AppSetting, User, UserRole
from app.services import admin_notify, event_webhooks, resource_alert_sustained
from app.services.admin_notify import AdminNotifyService
from app.services.resource_alert_sustained import SustainedMetricSource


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


def _user(
    user_id: int,
    username: str,
    role: UserRole = UserRole.admin,
    *,
    telegram_id: str | None = "1001",
    is_active: bool = True,
    timezone_name: str = "",
) -> User:
    return User(
        id=user_id,
        username=username,
        password_hash="x",
        role=role,
        telegram_id=telegram_id,
        is_active=is_active,
        timezone=timezone_name,
    )


def _patch_telegram(monkeypatch, *, enabled: bool = True) -> None:
    settings = {
        "telegram_notify_enabled": "true" if enabled else "false",
        "telegram_bot_token": "token",
    }
    monkeypatch.setattr(
        admin_notify,
        "_get_setting",
        lambda _db, key, default="": settings.get(key, default),
    )
    monkeypatch.setattr(
        admin_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: True),
    )
    monkeypatch.setattr(admin_notify, "write_admin_panel_notification", MagicMock())
    monkeypatch.setattr(admin_notify, "dispatch_admin_notify", MagicMock())
    monkeypatch.setattr(
        admin_notify, "filter_notify_recipients", lambda users, _getter: list(users)
    )


def test_traffic_limit_event_has_telegram_text():
    text = admin_notify.admin_notify_service._build_text(
        "traffic_limit",
        "user_traffic_limit",
        "ivan",
        None,
        None,
        "user_traffic_limit exceeded limit=10 GB",
        None,
    )

    assert text is not None
    assert "ivan" in text
    assert "10 GB" in text


def test_long_notify_fields_are_bounded_to_telegram_limit():
    long_details = "x" * 8000
    text = admin_notify.admin_notify_service._build_text(
        "node_offline",
        None,
        "n" * 500,
        None,
        None,
        long_details,
        None,
        node_name="node" * 300,
    )

    assert text is not None
    assert len(text) <= admin_notify.TELEGRAM_MESSAGE_MAX

    login_text = admin_notify.admin_notify_service._build_text(
        "login_failed",
        "a" * 10000,
        None,
        None,
        "203.0.113.1",
        None,
        None,
    )
    assert login_text is not None
    assert len(login_text) <= admin_notify.TELEGRAM_MESSAGE_MAX


def test_reminder_details_escape_html_but_keep_allowed_markup():
    text = admin_notify.admin_notify_service._build_text(
        "user_temp_block_reminder",
        "vpnuser",
        "demo-ovpn",
        "openvpn",
        None,
        "До: <code>2026-07-12</code><script>alert(1)</script>",
        "vpnuser",
    )

    assert text is not None
    assert "<code>2026-07-12</code>" in text
    assert "<script>" not in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text


def test_bell_uses_own_session_and_does_not_commit_or_rollback_caller(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'notify.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    caller = factory()
    other = factory()
    try:
        caller.add(_user(1, "pending", UserRole.admin, telegram_id=None))
        caller.flush()
        assert other.query(User).filter(User.id == 1).first() is None

        monkeypatch.setattr(admin_notify, "can_send_admin_telegram", lambda _db: False)
        admin_notify.admin_notify_service.send(caller, "login_success", actor_username="root")

        assert other.query(User).filter(User.id == 1).first() is None
        assert caller.in_transaction()
        assert caller.get(User, 1) is not None
        caller.commit()
        assert other.query(User).filter(User.id == 1).first() is not None
        assert other.query(admin_notify.AdminPanelNotification).count() == 1
    finally:
        caller.close()
        other.close()
        engine.dispose()


def test_bell_failure_does_not_rollback_caller_pending_row(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'notify.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    try:
        db.add(_user(1, "pending", UserRole.admin, telegram_id=None))
        db.flush()

        def broken(*_args, **_kwargs):
            raise RuntimeError("bell db error")

        monkeypatch.setattr(admin_notify, "_write_bell_in_caller_savepoint", broken)
        monkeypatch.setattr(admin_notify, "can_send_admin_telegram", lambda _db: False)
        admin_notify.admin_notify_service.send(db, "login_success", actor_username="root")

        assert db.get(User, 1) is not None
        db.commit()
    finally:
        db.close()
        engine.dispose()


def test_broadcast_text_uses_each_recipient_timezone_not_owner_timezone(db, monkeypatch):
    _patch_telegram(monkeypatch)
    first = _user(1, "moscow", telegram_id="1001", timezone_name="Europe/Moscow")
    second = _user(2, "ekb", telegram_id="1002", timezone_name="Asia/Yekaterinburg")
    db.add_all([first, second])
    db.commit()
    monkeypatch.setattr(admin_notify, "format_notify_when", lambda tz: f"WHEN:{tz}")
    calls: list[dict] = []
    monkeypatch.setattr(
        admin_notify,
        "dispatch_admin_notify",
        lambda _db, **kwargs: calls.append(kwargs),
    )

    admin_notify.admin_notify_service.send(
        db,
        "unlock_redeem",
        actor_username="subscriber",
        target_name="CODE-1",
        target_type="30 дн.",
        client_timezone="America/New_York",
    )

    by_user = {call["recipients"][0].username: call["text"] for call in calls}
    assert set(by_user) == {"moscow", "ekb"}
    assert "WHEN:Europe/Moscow" in by_user["moscow"]
    assert "WHEN:Asia/Yekaterinburg" in by_user["ekb"]
    assert all("America/New_York" not in text for text in by_user.values())


def test_resource_alert_cooldown_is_per_source_and_persists_across_instances(
    db, monkeypatch, tmp_path
):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(admin_notify, "_open_notify_state_session", lambda: factory())
    monkeypatch.setattr(
        admin_notify, "_state_lock_path", lambda _db: tmp_path / "resource-state.lock"
    )
    monkeypatch.setattr(
        admin_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: True),
    )
    monkeypatch.setattr(
        admin_notify,
        "get_settings",
        lambda: SimpleNamespace(
            monitor_cooldown_minutes=30,
            monitor_cpu_threshold=80,
            monitor_ram_threshold=80,
            monitor_sustained_seconds=0,
            monitor_check_interval_seconds=60,
            resource_metrics_interval_seconds=60,
            panel_resource_metrics_interval_seconds=60,
        ),
    )
    monkeypatch.setattr(resource_alert_sustained, "is_sustained_high", lambda *_a, **_k: (True, None))

    calls: list[dict] = []

    def fake_send(_db, _event_type, **kwargs):
        calls.append(kwargs)

    service = AdminNotifyService()
    service.send = fake_send
    now_sources = [
        SustainedMetricSource.panel_host_cpu,
        SustainedMetricSource.panel_host_cpu,
        SustainedMetricSource.panel_backend_cpu,
    ]
    for source in now_sources:
        service.maybe_send_resource_alert(
            db, cpu_percent=95.0, node_id=None, cpu_source=source
        )

    assert [call["node_name"] for call in calls] == ["Хост панели", "Процесс панели"]

    restarted = AdminNotifyService()
    restarted.send = fake_send
    restarted.maybe_send_resource_alert(
        db,
        cpu_percent=95.0,
        node_id=None,
        cpu_source=SustainedMetricSource.panel_host_cpu,
    )
    assert len(calls) == 2
    db.close()
    engine.dispose()


def test_bell_is_committed_by_own_session_when_caller_is_clean(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'clean.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    caller = factory()
    other = factory()
    try:
        monkeypatch.setattr(admin_notify, "can_send_admin_telegram", lambda _db: False)
        admin_notify.admin_notify_service.send(caller, "login_success", actor_username="root")

        assert other.query(admin_notify.AdminPanelNotification).count() == 1
    finally:
        caller.close()
        other.close()
        engine.dispose()


def test_admin_telegram_backend_logs_queue_rejection(caplog, monkeypatch):
    import logging

    queued = []
    monkeypatch.setattr(admin_notify, "send_tg_message", lambda *_a, **_k: False)
    monkeypatch.setattr(event_webhooks, "queue_telegram_retry", lambda event, chat_id, _text, **_k: queued.append((event, chat_id)))
    user = SimpleNamespace(id=42, telegram_id="1001")

    with caplog.at_level(logging.WARNING, logger=admin_notify.logger.name):
        admin_notify._telegram_notify_backend(
            db=None,
            event_type="node_offline",
            text="down",
            recipients=[user],
            bot_token="token",
        )

    assert "node_offline" in caplog.text
    assert "42" in caplog.text
    assert queued == [("node_offline", "1001")]


def test_can_send_admin_telegram_requires_feature_switch_and_token(db, monkeypatch):
    db.add(AppSetting(key="telegram_notify_enabled", value="false"))
    db.add(AppSetting(key="telegram_bot_token", value="token"))
    db.commit()
    monkeypatch.setattr(
        admin_notify,
        "get_feature_service",
        lambda: SimpleNamespace(is_enabled=lambda _name: True),
    )
    assert admin_notify.can_send_admin_telegram(db) is False

    db.query(AppSetting).filter(AppSetting.key == "telegram_notify_enabled").update({"value": "true"})
    db.commit()
    assert admin_notify.can_send_admin_telegram(db) is True


def test_preview_covers_every_notify_event_key():
    from app.services.admin_notify import TG_NOTIFY_EVENT_LABELS, build_notify_event_preview_text

    for key, _label in TG_NOTIFY_EVENT_LABELS:
        text = build_notify_event_preview_text(key)
        assert text, key
        assert len(text) <= admin_notify.TELEGRAM_MESSAGE_MAX


@pytest.mark.parametrize("interactive, username, expected", [
    ("true", "@sample_bot", True), ("false", "sample_bot", False), ("true", "invalid?t=1", False),
])
def test_node_event_link_requires_interactive_bot_and_valid_username(db, monkeypatch, interactive, username, expected):
    _patch_telegram(monkeypatch)
    db.add(_user(1, "operator"))
    db.commit()
    settings = {
        "telegram_bot_interactive_enabled": interactive,
        "telegram_bot_username": username,
        "telegram_notify_enabled": "true",
        "telegram_bot_token": "token",
    }
    monkeypatch.setattr(admin_notify, "_get_setting", lambda _db, key, default="": settings.get(key, default))
    admin_notify.admin_notify_service.send_node_offline(db, node_id=27, node_name="test")
    text = admin_notify.dispatch_admin_notify.call_args.kwargs["text"]
    assert ("https://t.me/sample_bot?start=node_27" in text) is expected


def test_private_preview_only_uses_authenticated_admin_and_history_has_no_chat_ids(db, monkeypatch):
    from app.services import telegram_preview

    admin = _user(1, "caller", telegram_id="777555")
    db.add_all([admin, _user(2, "other", telegram_id="777556"), AppSetting(key="telegram_bot_token", value="token")])
    db.commit()
    send = MagicMock(return_value=(True, None))
    monkeypatch.setattr(telegram_preview, "send_tg_message_result", send)
    monkeypatch.setattr(telegram_preview, "_require_enabled", lambda: None)
    telegram_preview.preview(db, admin, "test")
    send.assert_not_called()
    telegram_preview.preview(db, admin, "test", send=True)
    send.assert_called_once()
    assert send.call_args.args[1] == "777555"
    history = telegram_preview.history(db)
    assert history[0]["test"] and history[0]["ok"]
    assert "777555" not in str(history)


@pytest.mark.parametrize("suffix,registered,expected", [
    ("/panel/api/telegram/webhook/key", True, True),
    ("/api/telegram/webhook/key", True, False),
    ("/panel/api/telegram/webhook/old", True, False),
    ("/panel/api/telegram/webhook/key", False, False),
    (None, True, None),
])
def test_diagnostics_checks_full_registered_webhook(db, monkeypatch, suffix, registered, expected):
    from app.services import telegram_preview as preview

    monkeypatch.setattr(preview, "_require_enabled", lambda: None)
    db.add_all([AppSetting(key="telegram_bot_token", value="fake"), AppSetting(key="telegram_webhook_secret", value="key")])
    db.commit()
    monkeypatch.setattr(preview.telegram_api, "get_me_sync", lambda _: (True, {}))
    monkeypatch.setattr(preview.telegram_api, "get_webhook_info_sync",
                        lambda _: (suffix is not None, {"url": "https://panel.test" + (suffix or "")}))
    settings = SimpleNamespace(relay_nodes=[], relay_node_ids=[], interactive_enabled=True, webhook_registered=registered)
    report = preview.diagnostics(db, settings, None, root="https://panel.test/panel/")
    assert report["webhook"] is expected
    assert "panel.test" not in str(report)


@pytest.mark.parametrize("event", ["high_cpu", "high_ram"])
def test_resource_preview_scopes_maintenance_and_cooldown_to_source(db, event):
    import json
    from datetime import datetime, timezone

    from app.models import Node
    from app.services import notification_policy as policy

    db.add_all([Node(id=i, name=f"VPN {i}", host="localhost") for i in (5, 6)])
    db.add(AppSetting(key=policy.KEY, value=json.dumps({
        "work": [{"node_id": 5, "end": policy.stamp() + 300, "count": 0}],
    })))
    key = f"{event}:6:node_{event.removeprefix('high_')}"
    db.add(AppSetting(key="resource_alert_cooldowns", value=json.dumps({key: datetime.now(timezone.utc).isoformat()})))
    db.commit()
    assert policy.preview(db, event, None)["reason"] is None
    assert policy.preview(db, event, None, node_id=5)["reason"] == "work"
    assert policy.preview(db, event, None, node_id=6)["reason"] == "cooldown"
    assert policy.read(db)["work"][0]["count"] == 0


@pytest.mark.parametrize("mode", ["quiet", "limit", "work", "merge", "group"])
def test_policy_preview_matches_delivery_without_spending_quota(db, monkeypatch, mode):
    import json

    from app.models import AlertRule, AlertRuleMetric, Node
    from app.services import notification_policy as policy

    now = 1767225600
    monkeypatch.setattr(policy, "stamp", lambda: now)
    db.add(Node(id=5, name="Test", host="localhost"))
    db.flush()
    db.add(AlertRule(id=11, name="probe", node_id=5, metric=AlertRuleMetric.cpu_sustained, threshold=90))
    data = {"policy": {"enabled": True, "clock": "UTC", "limit": 1 if mode == "limit" else 10,
                       "quiet": mode == "quiet", "group": mode == "group", "merge": mode == "merge"},
            "sent": [{"at": now - 60, "event": "alert_rule", "node_id": 5, "target": "probe"}],
            "work": [{"node_id": 5, "end": now + 60, "count": 0}] if mode == "work" else []}
    db.add(AppSetting(key=policy.KEY, value=json.dumps(data)))
    db.commit()
    assert policy.preview(db, "alert_rule", 11)["reason"] == mode
    assert policy.read(db) == data
    assert not policy.admit(db, "alert_rule", 5, "probe", own=True)
    assert policy.read(db)["history"][0]["reason"] == mode


def test_ops_policy_delays_digest_and_cancels_recovered_node(db, monkeypatch):
    from datetime import datetime, timezone

    from app.models import AdminPanelNotification, Node, NodeStatus
    from app.services import notification_policy as policy

    node = Node(name="lab", host="192.0.2.7", status=NodeStatus.offline)
    db.add(node)
    db.commit()
    # Friday night through Saturday morning in Moscow.
    now = int(datetime(2026, 12, 11, 22, tzinfo=timezone.utc).timestamp())
    monkeypatch.setattr(policy, "stamp", lambda: now)
    plan = policy.Policy(enabled=True, quiet=True, days="week", escalate=True, repeat=1, everyone=5)
    policy.change(db, policy.Change(policy=plan, revision=0))
    assert policy.quiet(plan, now)
    assert not policy.quiet(plan, now + 86400)
    assert not policy.admit(db, "high_cpu", node.id, None, own=True)
    assert policy.admit(db, "login_success", None, None, own=True)
    assert policy.admit(db, "node_offline", node.id, None, own=True)
    notify = MagicMock()
    monkeypatch.setattr(admin_notify.admin_notify_service, "send", notify)
    now += 60
    policy.tick(db)
    policy.tick(db)
    assert notify.call_count == 1
    assert notify.call_args.kwargs["escalation"] == "first"
    node.status = NodeStatus.online
    db.commit()
    policy.admit(db, "node_online", node.id, None, own=True)
    now += 8 * 3600
    policy.tick(db)
    policy.tick(db)
    assert notify.call_count == 1
    assert not policy.status(db)["pending"]
    assert db.query(AdminPanelNotification).filter_by(event_type="quiet_summary").count() == 1


def test_ops_policy_limits_and_maintenance_do_not_hide_security_events(db, monkeypatch):
    from fastapi import HTTPException

    from app.models import AdminPanelNotification, Node
    from app.services import notification_policy as policy

    node = Node(name="test", host="192.0.2.12")
    db.add(node)
    db.commit()
    plan = policy.Change(policy=policy.Policy(enabled=True, merge=True, limit=1), revision=0)
    policy.change(db, plan)
    with pytest.raises(HTTPException) as changed:
        policy.change(db, plan)
    assert changed.value.status_code == 409
    db.rollback()
    now = policy.stamp()
    monkeypatch.setattr(policy, "stamp", lambda: now)
    monkeypatch.setattr(admin_notify, "can_send_admin_telegram", lambda _: False)
    policy.start_work(db, policy.Work(node_id=node.id, minutes=1, reason="upgrade"))
    admin_notify.admin_notify_service.send(db, "node_offline", node_id=node.id)
    assert not db.query(AdminPanelNotification).count()
    assert policy.status(db)["work"][0]["count"] == 1
    now += 61
    policy.tick(db)
    assert not policy.status(db)["work"]
    admin_notify.admin_notify_service.send(db, "node_offline", node_id=node.id)
    admin_notify.admin_notify_service.send(db, "high_cpu", node_id=node.id)
    admin_notify.admin_notify_service.send(db, "login_success")
    assert [n.event_type for n in db.query(AdminPanelNotification).order_by(AdminPanelNotification.id)] == [
        "maintenance_report",
        "node_offline",
        "login_success",
    ]
    assert policy.status(db)["history"][0]["reason"] == "limit"


def test_escalation_filters_selected_recipient_before_sending(db, monkeypatch):
    _patch_telegram(monkeypatch)
    db.add_all([_user(1, "operator"), _user(2, "oncall", telegram_id="1002"),
                _user(3, "guest", UserRole.user, telegram_id="1003")])
    db.commit()
    for stage, chosen, expected in (("first", 2, [2]), ("first", 3, [1]), ("all", 2, [1, 2])):
        admin_notify.admin_notify_service.send(
            db, "node_offline", node_id=27, node_name="test", escalation=stage, recipient_user_id=chosen
        )
        users = admin_notify.dispatch_admin_notify.call_args.kwargs["recipients"]
        assert sorted(u.id for u in users) == expected


def test_delivery_pages_filter_before_cursor_and_count_all_attempts(db):
    from app.models import UserActionLog
    from app.services import notification_delivery as delivery

    db.add_all(UserActionLog(username="legacy", action="tg_notify_ok", details="high_cpu:0") for _ in range(105))
    db.add(delivery.entry("high_ram", "tg_test_error", code=403))
    db.commit()
    first = delivery.page(db, channel="telegram", limit=100)
    assert first["more"] and first["counts"]["accepted"] == 105 and first["counts"]["test"] == 1
    second = delivery.page(db, channel="telegram", limit=100, before_id=first["items"][-1]["id"])
    assert len(second["items"]) == 6 and not second["more"]
    assert len({row["id"] for row in first["items"] + second["items"]}) == 106
    assert delivery.page(db, result="error")["items"] == [first["items"][0]]
    assert not any(row["retry"] for row in first["items"])


def test_delivery_retry_claim_private_and_bound_to_recipient(db, monkeypatch):
    from fastapi import HTTPException

    from app.models import UserActionLog, WebhookDelivery
    from app.services import notification_delivery as delivery, telegram

    admin = _user(1, "operator", telegram_id="90765431")
    db.add_all([admin, _user(2, "other", telegram_id="90765432"),
                AppSetting(key="telegram_bot_token", value="secret-token"),
                AppSetting(key="telegram_notify_enabled", value="true")])
    db.commit()
    monkeypatch.setattr(admin_notify, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))
    callbacks = {}

    def enqueue(_token, chat, _text, **kwargs):
        callbacks[chat] = kwargs["on_result"]

    monkeypatch.setattr(admin_notify, "send_tg_message", enqueue)
    admin_notify.admin_notify_service.send(db, "high_cpu", details="private-detail")
    callbacks["90765432"](False, None, None)
    callbacks["90765431"](False, 403, None)
    page = delivery.page(db)
    failed, unknown, panel = page["items"]
    assert (failed["state"], unknown["state"], panel["channel"]) == ("error", "unknown", "panel")
    assert failed["user_id"] == 1 and unknown["user_id"] == 2 and not unknown["retry"]
    assert failed["group"] == unknown["group"] == panel["group"]
    storage = str(page) + str(db.query(UserActionLog.details).all()) + db.query(WebhookDelivery.payload_json).scalar()
    assert all(value not in storage for value in ("private-detail", "90765431", "90765432", "secret-token"))

    def retry():
        return delivery.retry(db, failed["id"], failed["retry"], actor=admin)

    send = MagicMock()
    monkeypatch.setattr(telegram, "send_tg_message_result", send)
    for key, value in (("role", UserRole.user), ("is_active", False), ("telegram_id", "1234"),
                       ("tg_notify_events", '{"high_cpu":false}')):
        old = getattr(admin, key)
        setattr(admin, key, value)
        db.commit()
        with pytest.raises(HTTPException) as denied:
            retry()
        assert denied.value.status_code == 409
        setattr(admin, key, old)
        db.commit()
    recipients = AppSetting(key="telegram_notify_recipient_user_ids", value="[2]")
    db.add(recipients)
    db.commit()
    with pytest.raises(HTTPException):
        retry()
    recipients.value = "[1]"
    db.commit()
    from app.services import notification_policy as policy

    policy.change(db, policy.Change(revision=0, policy=policy.Policy(enabled=True, limit=1)))
    assert policy.admit(db, "high_ram", None, None, own=True)
    with pytest.raises(HTTPException):
        retry()
    policy.change(db, policy.Change(revision=1, policy=policy.Policy(enabled=False)))
    send.assert_not_called()

    during_send = []

    def lose_response(token, chat, text, *, single_attempt):
        during_send.append(single_attempt)
        during_send.append(db.in_transaction())
        with pytest.raises(HTTPException):
            retry()
        during_send.append("duplicate denied")
        raise TimeoutError("private-detail")

    send.side_effect = lose_response
    assert retry()["state"] == "unknown"
    assert during_send == [True, False, "duplicate denied"]
    with pytest.raises(HTTPException):
        retry()
    send.assert_called_once()
    assert send.call_args.args[1] == "90765431"
    attempts = delivery.page(db, channel="telegram")["items"]
    assert attempts[0]["parent"] == failed["id"]
    assert not any(row["retry"] for row in attempts)


def test_telegram_rate_limit_uses_only_deferred_path_and_stops_after_acceptance(db, monkeypatch):
    from datetime import datetime

    from app.models import WebhookDelivery
    from app.services import notification_delivery as delivery, telegram

    recipient = _user(1, "operator")
    db.add_all([recipient, AppSetting(key="telegram_bot_token", value="token"),
                AppSetting(key="telegram_notify_enabled", value="true")])
    db.commit()
    monkeypatch.setattr(event_webhooks, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr(admin_notify, "get_feature_service", lambda: SimpleNamespace(is_enabled=lambda _: True))
    send = MagicMock(side_effect=[(False, 429), (True, None)])
    monkeypatch.setattr(telegram, "send_tg_message_result", send)
    delivery.record(db.get_bind(), recipient.username, "high_cpu", False, 429, user_id=recipient.id,
                    payload=dict(text="private", chat=recipient.telegram_id, target=None,
                                 created=recipient.created_at.isoformat()))
    for _ in range(2):
        assert not delivery.page(db)["items"][0]["retry"]
        db.query(WebhookDelivery).update({"next_retry_at": datetime.utcnow()})
        db.commit()
        assert event_webhooks.event_webhook_service.process_pending_deliveries() == 1
    assert send.call_count == 2 and not db.query(WebhookDelivery).count()
    items = delivery.page(db)["items"]
    assert [row["state"] for row in items] == ["accepted", "error", "error"]
    assert items[0]["parent"] == items[1]["id"] and items[1]["parent"] == items[2]["id"]
