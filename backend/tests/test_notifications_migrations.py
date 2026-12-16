from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.database import Base
from app.models import User, UserRole
from app.services.admin_panel_notifications import list_notifications_for_admin

_LEGACY_NOTIFICATIONS_DDL = (
    "CREATE TABLE admin_panel_notifications ("
    "id INTEGER NOT NULL PRIMARY KEY, "
    "category VARCHAR(16) NOT NULL, "
    "level VARCHAR(16) NOT NULL DEFAULT 'info', "
    "event_type VARCHAR(64) NOT NULL, "
    "title VARCHAR(200) NOT NULL, "
    "message TEXT NOT NULL DEFAULT '', "
    "action_payload TEXT, "
    "created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)"
)

_LEGACY_STATES_DDL = (
    "CREATE TABLE admin_panel_notification_states ("
    "id INTEGER NOT NULL PRIMARY KEY, "
    "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
    "notification_id INTEGER NOT NULL REFERENCES admin_panel_notifications(id) ON DELETE CASCADE, "
    "read_at DATETIME, hidden_at DATETIME, snoozed_until DATETIME, "
    "CONSTRAINT uq_apns_user_notification UNIQUE (user_id, notification_id))"
)


@pytest.fixture()
def file_engine(tmp_path: Path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'adminpanel.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_connection, _record):
        database.apply_sqlite_connection_pragmas(dbapi_connection.cursor())

    Base.metadata.create_all(engine)
    monkeypatch.setattr(database, "engine", engine)
    yield engine
    engine.dispose()


def _install_legacy_tables(engine):
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE admin_panel_notification_states"))
        conn.execute(text("DROP TABLE admin_panel_notifications"))
        conn.execute(text(_LEGACY_NOTIFICATIONS_DDL))
        conn.execute(text(_LEGACY_STATES_DDL))
        conn.execute(
            text(
                "CREATE INDEX ix_admin_panel_notifications_category "
                "ON admin_panel_notifications (category)"
            )
        )
        conn.execute(
            text(
                "CREATE INDEX ix_apns_user_hidden "
                "ON admin_panel_notification_states (user_id, hidden_at)"
            )
        )


def test_migration_rebuilds_autoincrement_and_preserves_states(file_engine):
    _install_legacy_tables(file_engine)
    session = sessionmaker(bind=file_engine)()
    user = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(user)
    session.commit()
    user_id = user.id
    session.close()
    now = datetime.utcnow()
    with file_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET last_read_notification_id = 99 WHERE id = :id"),
            {"id": user_id},
        )
        for row_id in (1, 2, 3):
            conn.execute(
                text(
                    "INSERT INTO admin_panel_notifications "
                    "(id, category, level, event_type, title, created_at) "
                    "VALUES (:id, 'security', 'info', 'login_success', 'Вход', :created_at)"
                ),
                {"id": row_id, "created_at": now},
            )
        conn.execute(
            text(
                "INSERT INTO admin_panel_notification_states "
                "(id, user_id, notification_id, read_at, hidden_at, snoozed_until) "
                "VALUES (1, :user_id, 2, :read_at, :hidden_at, :snoozed_until)"
            ),
            {
                "user_id": user_id,
                "read_at": now,
                "hidden_at": now,
                "snoozed_until": now + timedelta(hours=1),
            },
        )
        conn.execute(text("CREATE TABLE admin_panel_notifications_new (id INTEGER PRIMARY KEY)"))

    database._migrate_admin_panel_notification_state_updated_at()
    database._migrate_admin_panel_notification_state_updated_at()
    database._migrate_admin_panel_notifications_autoincrement()
    database._migrate_admin_panel_notifications_autoincrement()

    with file_engine.connect() as conn:
        ddl = conn.execute(
            text(
                "SELECT sql FROM sqlite_master WHERE type='table' "
                "AND name='admin_panel_notifications'"
            )
        ).scalar()
        assert "AUTOINCREMENT" in (ddl or "").upper()
        assert "admin_panel_notifications_new" not in set(
            inspect(file_engine).get_table_names()
        )
        assert conn.execute(
            text("SELECT id FROM admin_panel_notifications ORDER BY id")
        ).scalars().all() == [1, 2, 3]
        state = conn.execute(
            text(
                "SELECT user_id, notification_id, read_at, hidden_at, snoozed_until, updated_at "
                "FROM admin_panel_notification_states"
            )
        ).one()
        assert state[0] == user_id
        assert state[1] == 2
        assert state[2] is not None and state[3] is not None and state[4] is not None
        assert state[5] is None
        assert conn.execute(
            text("SELECT last_read_notification_id FROM users WHERE id = :id"),
            {"id": user_id},
        ).scalar() == 3
        indexes = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='admin_panel_notifications'"
                )
            ).all()
        }
        assert {
            "ix_admin_panel_notifications_category",
            "ix_admin_panel_notifications_category_id",
        } <= indexes
        assert "updated_at" in {
            col["name"] for col in inspect(file_engine).get_columns(
                "admin_panel_notification_states"
            )
        }

    with file_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO admin_panel_notifications "
                "(category, level, event_type, title) "
                "VALUES ('security', 'info', 'login_success', 'Новое')"
            )
        )
        new_id = conn.execute(
            text("SELECT MAX(id) FROM admin_panel_notifications")
        ).scalar()
        assert new_id == 4
        conn.execute(text("DELETE FROM admin_panel_notifications"))
        conn.execute(
            text(
                "INSERT INTO admin_panel_notifications "
                "(category, level, event_type, title) "
                "VALUES ('security', 'info', 'login_success', 'После пуржа')"
            )
        )
        after_purge_id = conn.execute(
            text("SELECT MAX(id) FROM admin_panel_notifications")
        ).scalar()
        assert after_purge_id == 5


def test_migration_resets_stale_watermarks_when_table_is_empty(file_engine):
    _install_legacy_tables(file_engine)
    session = sessionmaker(bind=file_engine)()
    user = User(username="admin", password_hash="x", role=UserRole.admin, is_active=True)
    session.add(user)
    session.commit()
    user_id = user.id
    session.close()
    with file_engine.begin() as conn:
        conn.execute(
            text("UPDATE users SET last_read_notification_id = 50 WHERE id = :id"),
            {"id": user_id},
        )
        conn.execute(
            text(
                "INSERT INTO admin_panel_notifications "
                "(id, category, level, event_type, title) "
                "VALUES (1, 'security', 'info', 'login_success', 'Старое')"
            )
        )
        conn.execute(text("DELETE FROM admin_panel_notifications"))

    database._migrate_admin_panel_notification_state_updated_at()
    database._migrate_admin_panel_notifications_autoincrement()

    with file_engine.begin() as conn:
        assert conn.execute(
            text("SELECT last_read_notification_id FROM users WHERE id = :id"),
            {"id": user_id},
        ).scalar() == 0
        conn.execute(
            text(
                "INSERT INTO admin_panel_notifications "
                "(category, level, event_type, title) "
                "VALUES ('security', 'info', 'login_success', 'Новое')"
            )
        )
    session = sessionmaker(bind=file_engine)()
    try:
        admin = session.get(User, user_id)
        items, unread, counts = list_notifications_for_admin(session, admin)
        assert unread == 1
        assert counts["unread"] == 1
        assert len(items) == 1
    finally:
        session.close()


def test_fresh_schema_uses_autoincrement_for_notifications(file_engine):
    with file_engine.connect() as conn:
        ddl = conn.execute(
            text(
                "SELECT sql FROM sqlite_master WHERE type='table' "
                "AND name='admin_panel_notifications'"
            )
        ).scalar()
    assert "AUTOINCREMENT" in (ddl or "").upper()


def test_migration_aligns_legacy_event_titles_and_categories(file_engine):
    with file_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO admin_panel_notifications "
                "(id, category, level, event_type, title, message, created_at) VALUES "
                "(1, 'tasks', 'info', 'traffic_limit_block', 'Traffic limit block', '', CURRENT_TIMESTAMP), "
                "(2, 'tasks', 'info', 'user_message', 'bob: новое сообщение', '', CURRENT_TIMESTAMP), "
                "(3, 'tasks', 'warning', 'portal_ambiguous_client_names', "
                "'Одноимённые клиенты', '', CURRENT_TIMESTAMP)"
            )
        )

    database._migrate_admin_panel_notification_event_mappings()
    database._migrate_admin_panel_notification_event_mappings()

    with file_engine.connect() as conn:
        rows = {
            row[0]: (row[1], row[2])
            for row in conn.execute(
                text("SELECT event_type, title, category FROM admin_panel_notifications")
            ).all()
        }
    assert rows["traffic_limit_block"] == ("Лимит трафика: блокировка", "services")
    assert rows["user_message"] == ("bob: новое сообщение", "requests")
    assert rows["portal_ambiguous_client_names"] == (
        "Одноимённые клиенты у разных владельцев",
        "security",
    )
