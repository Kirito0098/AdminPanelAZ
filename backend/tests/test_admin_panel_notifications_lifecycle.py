from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, apply_sqlite_connection_pragmas
from app.models import (
    BELL_NOTIFY_CATEGORIES,
    AdminPanelNotification,
    AdminPanelNotificationState,
    User,
    UserRole,
)
from app.services import admin_panel_notifications as apn


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, autoflush=False)()
    session.expire_on_commit = False
    yield session
    session.close()
    engine.dispose()


def _file_sessions(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'adminpanel.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        apply_sqlite_connection_pragmas(dbapi_connection.cursor())

    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, autoflush=False)


def _admin(session, username="admin"):
    user = User(username=username, password_hash="x", role=UserRole.admin, is_active=True)
    session.add(user)
    session.flush()
    return user


def _add_notification(session, level="info"):
    row = AdminPanelNotification(
        category="security", level=level, event_type="login_success", title="Событие"
    )
    session.add(row)
    session.flush()
    return row


def test_writer_does_not_commit_caller_pending_rows(tmp_path):
    engine, make = _file_sessions(tmp_path)
    caller = make()
    try:
        user = _admin(caller)
        caller.flush()
        assert user.id is not None

        row = apn.write_admin_panel_notification(
            caller, event_type="login_success", title="Вход"
        )

        assert row is not None
        observer = make()
        try:
            assert observer.query(User).count() == 0
            assert observer.query(AdminPanelNotification).count() == 0
        finally:
            observer.close()
        caller.commit()
        observer = make()
        try:
            assert observer.query(User).count() == 1
            assert observer.query(AdminPanelNotification).count() == 1
        finally:
            observer.close()
    finally:
        caller.close()
        engine.dispose()


def test_writer_failure_keeps_caller_pending_row(tmp_path):
    engine, make = _file_sessions(tmp_path)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TRIGGER fail_notification BEFORE INSERT ON admin_panel_notifications "
                "BEGIN SELECT RAISE(ABORT, 'boom'); END"
            )
        )
    caller = make()
    try:
        _admin(caller)
        caller.flush()

        row = apn.write_admin_panel_notification(
            caller, event_type="login_success", title="Вход"
        )

        assert row is None
        caller.commit()
        observer = make()
        try:
            assert observer.query(User).count() == 1
            assert observer.query(AdminPanelNotification).count() == 0
        finally:
            observer.close()
    finally:
        caller.close()
        engine.dispose()


def test_writer_commits_own_row_when_caller_is_clean(tmp_path):
    engine, make = _file_sessions(tmp_path)
    caller = make()
    try:
        caller.query(User).all()
        row = apn.write_admin_panel_notification(
            caller, event_type="login_success", title="Вход"
        )
        assert row is not None
        observer = make()
        try:
            assert observer.query(AdminPanelNotification).count() == 1
        finally:
            observer.close()
    finally:
        caller.close()
        engine.dispose()


def test_writer_honours_stricter_level_and_sets_writer_updated_at(db):
    admin = _admin(db)
    db.commit()

    row = apn.write_admin_panel_notification(
        db,
        event_type="node_offline",
        title="Узел недоступен",
        read_for_username=admin.username,
    )

    assert row is not None
    assert row.level == "warning"
    state = db.query(AdminPanelNotificationState).one()
    assert state.user_id == admin.id
    assert state.updated_at is not None


def test_mark_notifications_read_clamps_to_maximum_id(db):
    admin = _admin(db)
    for _ in range(3):
        _add_notification(db)
    db.commit()

    apn.mark_notifications_read(db, admin, 10**9)

    db.refresh(admin)
    assert admin.last_read_notification_id == 3


def test_autoincrement_keeps_new_notification_unread_after_full_purge(db):
    admin = _admin(db)
    first = _add_notification(db)
    first_id = first.id
    db.commit()
    apn.mark_notifications_read(db, admin, first_id)
    db.query(AdminPanelNotification).delete()
    db.commit()

    second = apn.write_admin_panel_notification(
        db, event_type="login_failed", title="Неудачный вход"
    )

    assert second is not None
    assert second.id > first_id
    items, unread, counts = apn.list_notifications_for_admin(db, admin)
    assert unread == 1
    assert counts["unread"] == 1
    assert [item["id"] for item in items] == [second.id]
    assert items[0]["state"]["read"] is False


def test_set_notification_state_merges_fields_on_existing_row(db):
    admin = _admin(db)
    row = _add_notification(db)
    db.commit()

    apn.set_notification_state(db, admin, row.id, read=True)
    apn.set_notification_state(db, admin, row.id, hidden=True)

    states = db.query(AdminPanelNotificationState).all()
    assert len(states) == 1
    assert states[0].read_at is not None
    assert states[0].hidden_at is not None

    apn.set_notification_state(db, admin, row.id, read=False)
    db.refresh(states[0])
    assert states[0].read_at is None
    assert states[0].hidden_at is not None


def test_concurrent_state_updates_share_one_row(tmp_path):
    engine, make = _file_sessions(tmp_path)
    setup = make()
    admin = _admin(setup)
    admin_id = admin.id
    rows = []
    for _ in range(5):
        row = _add_notification(setup)
        rows.append(row.id)
    setup.commit()
    setup.close()

    errors: list[BaseException] = []

    def worker(notification_id: int, field: str, barrier: threading.Barrier) -> None:
        session = make()
        try:
            admin_row = session.get(User, admin_id)
            barrier.wait()
            if field == "read":
                apn.set_notification_state(session, admin_row, notification_id, read=True)
            else:
                apn.set_notification_state(session, admin_row, notification_id, hidden=True)
        except BaseException as exc:  # noqa: BLE001 - collected for the assertion below
            errors.append(exc)
        finally:
            session.close()

    for notification_id in rows:
        barrier = threading.Barrier(2)
        threads = [
            threading.Thread(target=worker, args=(notification_id, "read", barrier)),
            threading.Thread(target=worker, args=(notification_id, "hidden", barrier)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    verify = make()
    try:
        states = verify.query(AdminPanelNotificationState).all()
        assert errors == []
        assert len(states) == len(rows)
        assert all(state.read_at is not None for state in states)
        assert all(state.hidden_at is not None for state in states)
    finally:
        verify.close()
        engine.dispose()


def test_snapshot_changes_on_state_watermark_and_preferences(db):
    admin = _admin(db)
    row = _add_notification(db)
    db.commit()
    before = apn.notifications_stream_snapshot(db, admin.id)

    apn.set_notification_state(db, admin, row.id, read=True)
    after_state = apn.notifications_stream_snapshot(db, admin.id)
    assert after_state != before

    apn.mark_notifications_read(db, admin, row.id)
    after_watermark = apn.notifications_stream_snapshot(db, admin.id)
    assert after_watermark != after_state

    admin.bell_notify_categories = json.dumps({"security": False})
    db.add(admin)
    db.commit()
    after_prefs = apn.notifications_stream_snapshot(db, admin.id)
    assert after_prefs != after_watermark


def test_snapshot_changes_when_snooze_expires(db):
    admin = _admin(db)
    row = _add_notification(db)
    db.commit()
    apn.set_notification_state(
        db, admin, row.id, snoozed_until=datetime.utcnow() + timedelta(hours=1)
    )
    future = apn.notifications_stream_snapshot(db, admin.id)

    db.execute(
        text(
            "UPDATE admin_panel_notification_states SET snoozed_until = :past "
            "WHERE user_id = :user_id"
        ),
        {"past": datetime.utcnow() - timedelta(hours=1), "user_id": admin.id},
    )
    db.commit()
    expired = apn.notifications_stream_snapshot(db, admin.id)

    assert future != expired


def test_humanize_bell_message_strips_telegram_html():
    assert apn.humanize_bell_message("Осталось <b>5</b> дн.") == "Осталось 5 дн."
    assert apn.humanize_bell_message("До: <code>2026-07-12</code>") == "До: 2026-07-12"
    assert apn.humanize_bell_message(json.dumps({"error": "Статус <i>ok</i>"})) == "Ошибка: Статус ok"


def test_parse_bell_details_splits_lines_and_strips_tags():
    details = apn.parse_bell_details(
        "Кто: owner\nОсталось <b>5</b> дн. · Объект: <code>cfg-1</code>"
    )

    assert details == [
        {"label": "Кто", "value": "owner"},
        {"label": "Объект", "value": "cfg-1"},
    ]


ALL_EVENT_TYPES = (
    "login_success",
    "login_failed",
    "tg_unlinked",
    "tg_login_unlinked",
    "tg_mini_login_unlinked",
    "node_offline",
    "node_online",
    "node_sync_drift",
    "cidr_deploy_failed",
    "cidr_ingest_partial",
    "cidr_rollback_failed",
    "high_cpu",
    "high_ram",
    "traffic_limit",
    "traffic_limit_block",
    "traffic_limit_unblock",
    "settings_change",
    "config_access_grants_reverted",
    "alert_rule",
    "openvpn_buffer_guard",
    "openvpn_buffer_guard_triggered",
    "noc_report",
    "panel_update_available",
    "portal_ambiguous_client_names",
    "config_create",
    "config_recreate",
    "config_delete",
    "user_create",
    "user_delete",
    "client_ban",
    "bulk_user_nodes",
    "user_message",
    "user_grace_cleanup",
    "user_provision_applied",
    "user_cert_expiry_reminder",
    "user_access_expiry_reminder",
    "user_traffic_limit_reminder",
    "user_temp_block_reminder",
    "access_request_new_user",
    "access_request_add_config",
    "access_request_extend_access",
    "access_request_cap",
    "access_request_delivery_failed",
    "unlock_redeem",
)


@pytest.mark.parametrize("event_type", ALL_EVENT_TYPES)
def test_every_event_type_has_russian_title_and_valid_category(event_type):
    assert event_type in apn.BELL_TITLES
    assert event_type in apn.EVENT_CATEGORY
    title = apn.bell_title(event_type)
    assert title == apn.BELL_TITLES[event_type]
    assert any("\u0400" <= char <= "\u04ff" for char in title)
    assert apn.category_for_event(event_type) == apn.EVENT_CATEGORY[event_type]
    assert apn.category_for_event(event_type) in BELL_NOTIFY_CATEGORIES


@pytest.mark.parametrize(
    ("event_type", "category"),
    [
        ("traffic_limit_block", "services"),
        ("traffic_limit_unblock", "services"),
        ("bulk_user_nodes", "tasks"),
        ("config_recreate", "tasks"),
        ("user_message", "requests"),
        ("user_access_expiry_reminder", "services"),
        ("portal_ambiguous_client_names", "security"),
    ],
)
def test_event_categories_match_bell_tabs(event_type, category):
    assert apn.category_for_event(event_type) == category


def test_fixed_bell_titles_do_not_claim_wrong_action():
    assert "непривязанным" in apn.bell_title("tg_login_unlinked")
    assert "непривязанным" in apn.bell_title("tg_mini_login_unlinked")
    assert "разблокировка" in apn.bell_title("client_ban")


@pytest.mark.parametrize(
    ("event_type", "expected"),
    [
        ("node_offline", "warning"),
        ("high_cpu", "warning"),
        ("high_ram", "warning"),
        ("node_sync_drift", "warning"),
        ("alert_rule", "warning"),
        ("openvpn_buffer_guard", "warning"),
        ("cidr_ingest_partial", "warning"),
        ("login_failed", "error"),
        ("cidr_deploy_failed", "error"),
    ],
)
def test_writer_normalizes_operational_levels(db, event_type, expected):
    row = apn.write_admin_panel_notification(db, event_type=event_type, title="Событие")

    assert row is not None
    assert row.level == expected


def test_settings_change_bell_title_uses_settings_key(db):
    row = apn.write_admin_panel_notification(
        db,
        event_type="settings_change",
        title="Изменены настройки",
        message="Кто: admin · Объект: settings_telegram_auth_update",
    )

    assert row is not None
    assert row.title == "Настройки: Авторизация Telegram"
