"""Hourly self-service reminder pass touches only configs that can produce a reminder."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import (
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    User,
    UserReminderLog,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.schemas import ReminderSettings
from app.services import user_reminder_service as reminders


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


def _node(db) -> Node:
    node = Node(
        name="node-1",
        host="127.0.0.1",
        port=9100,
        api_key_hash="",
        api_key_encrypted="",
        status=NodeStatus.online,
        is_local=False,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


def _owner(db, username: str = "ivan") -> User:
    user = User(username=username, password_hash="x", role=UserRole.user, is_active=True)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _seed_configs(db, node, owner, count: int) -> list[VpnConfig]:
    configs = [
        VpnConfig(
            node_id=node.id,
            client_name=f"client-{idx:03d}",
            vpn_type=VpnType.openvpn if idx % 2 else VpnType.wireguard,
            owner_id=owner.id,
        )
        for idx in range(count)
    ]
    db.add_all(configs)
    db.commit()
    return configs


@contextlib.contextmanager
def _select_counter(session):
    captured: list[str] = []

    def _capture(_conn, _cursor, statement, _params, _context, _many):
        if statement.lstrip().upper().startswith("SELECT"):
            captured.append(statement)

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", _capture)
    try:
        yield captured
    finally:
        event.remove(engine, "before_cursor_execute", _capture)


def _settings(tmp_path):
    return SimpleNamespace(
        antizapret_path=str(tmp_path),
        self_service_reminder_cert_days_threshold=7,
        self_service_reminder_access_days_threshold=7,
        self_service_traffic_warning_percent=80,
    )


def _run_pass(db, monkeypatch, adapter=None, sent=None, tmp_path=None):
    adapter = adapter or MagicMock()
    adapter.read_config_file.return_value = ""
    adapter.write_config_file.return_value = None
    monkeypatch.setattr(reminders, "self_service_reminder_enabled", lambda: True)
    monkeypatch.setattr(reminders, "get_adapter_for_node", lambda _node: adapter)
    monkeypatch.setattr(reminders, "is_vpn_node", lambda _node: True)
    monkeypatch.setattr(reminders, "get_settings", lambda: _settings(tmp_path))
    monkeypatch.setattr(
        reminders,
        "_send_owner_reminder",
        lambda _db, owner, reminder_type, details, dedup_key, config=None: (
            (sent.append((reminder_type, config.client_name)) if sent is not None else None) or True
        ),
    )
    monkeypatch.setattr(reminders, "node_metadata_dict", lambda _node: {"antizapret_path": str(tmp_path)})
    return adapter


def test_reminder_pass_skips_configs_without_deadlines(db, monkeypatch, tmp_path):
    node = _node(db)
    owner = _owner(db)
    _seed_configs(db, node, owner, 200)
    sent: list[tuple[str, str]] = []
    adapter = _run_pass(db, monkeypatch, sent=sent, tmp_path=tmp_path)

    with _select_counter(db) as selects:
        sent_count = reminders.process_user_reminders(db)

    assert sent_count == 0
    assert sent == []
    assert adapter.read_config_file.call_count == 0
    assert len(selects) <= 10, selects


def test_reminder_pass_uses_batch_policies_for_temp_block(db, monkeypatch, tmp_path):
    node = _node(db)
    owner = _owner(db)
    config = VpnConfig(
        node_id=node.id,
        client_name="Blocked-Client",
        vpn_type=VpnType.openvpn,
        owner_id=owner.id,
    )
    db.add(config)
    db.add(
        OpenVpnAccessPolicy(
            node_id=node.id,
            client_name="Blocked-Client",
            is_temp_blocked=True,
            block_until=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2),
            block_days=3,
            block_reason="manual_temp",
        )
    )
    db.commit()
    sent: list[tuple[str, str]] = []
    adapter = _run_pass(db, monkeypatch, sent=sent, tmp_path=tmp_path)

    sent_count = reminders.process_user_reminders(db)

    assert sent_count == 1
    assert sent == [("temp_block", "Blocked-Client")]
    assert adapter.read_config_file.call_count <= 1


def test_reminder_pass_cert_window_still_reminds(db, monkeypatch, tmp_path):
    node = _node(db)
    owner = _owner(db)
    db.add(
        VpnConfig(
            node_id=node.id,
            client_name="expiring",
            vpn_type=VpnType.openvpn,
            owner_id=owner.id,
            cert_expires_at=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2),
        )
    )
    db.commit()
    sent: list[tuple[str, str]] = []
    _run_pass(db, monkeypatch, sent=sent, tmp_path=tmp_path)

    sent_count = reminders.process_user_reminders(db)

    assert sent_count == 1
    assert sent == [("cert_expiry", "expiring")]


def test_reminder_settings_come_from_env_until_saved(db, monkeypatch, tmp_path):
    monkeypatch.setattr(reminders, "get_settings", lambda: _settings(tmp_path))
    assert reminders.get_reminder_settings(db).model_dump() == {
        "access_days": 7,
        "cert_days": 7,
        "repeat_days": 1,
        "traffic_percent": 80,
    }

    saved = ReminderSettings(access_days=3, cert_days=30, repeat_days=2, traffic_percent=70)
    reminders.set_reminder_settings(db, saved)
    db.commit()
    assert reminders.get_reminder_settings(db) == saved


@pytest.mark.parametrize(("hours_ago", "sent"), [(25, False), (49, True)])
def test_reminder_repeats_after_the_saved_number_of_days(db, monkeypatch, tmp_path, hours_ago, sent):
    monkeypatch.setattr(reminders, "get_settings", lambda: _settings(tmp_path))
    monkeypatch.setattr(reminders.admin_notify_service, "send", lambda *_a, **_k: None)
    reminders.set_reminder_settings(
        db, ReminderSettings(access_days=7, cert_days=7, repeat_days=2, traffic_percent=90)
    )
    owner = _owner(db)
    db.add(
        UserReminderLog(
            user_id=owner.id,
            reminder_type=reminders.REMINDER_ACCESS,
            dedup_key="k",
            sent_at=datetime.utcnow() - timedelta(hours=hours_ago),
        )
    )
    db.commit()

    assert reminders._send_owner_reminder(db, owner, reminders.REMINDER_ACCESS, "d", "k") is sent
