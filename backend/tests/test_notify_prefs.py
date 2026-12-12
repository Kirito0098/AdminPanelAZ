"""Битый тип users.tg_notify_events не роняет настройки уведомлений (core-02-F10).

Валидный JSON, но не объект (например, `["login_success"]` после ручной правки
БД или старого формата) раньше возвращался из get_tg_notify_events как список,
и `has_tg_notify_event` падал с TypeError на `stored[event_type]` — 500 в
`/api/settings/telegram`, `/api/tg-mini/settings` и при рассылке админам.
"""

from __future__ import annotations

from app.models import DEFAULT_TG_NOTIFY_EVENTS, TG_NOTIFY_EVENT_INHERITS, User


def _user(raw: str | None) -> User:
    return User(username="u", password_hash="x", tg_notify_events=raw)


def test_json_array_reads_as_defaults():
    user = _user('["login_success"]')

    assert user.get_tg_notify_events() == {}
    assert user.merged_tg_notify_events() == dict(DEFAULT_TG_NOTIFY_EVENTS)
    assert isinstance(user.has_tg_notify_event("login_success"), bool)


def test_json_other_types_read_as_defaults():
    for raw in ('"on"', "42", "null", "true"):
        user = _user(raw)
        assert user.get_tg_notify_events() == {}
        assert user.merged_tg_notify_events() == dict(DEFAULT_TG_NOTIFY_EVENTS)


def test_broken_json_still_reads_as_defaults():
    user = _user("{not json")

    assert user.get_tg_notify_events() == {}
    assert user.merged_tg_notify_events() == dict(DEFAULT_TG_NOTIFY_EVENTS)


def test_object_overrides_and_inherits_are_unchanged():
    child, parent = next(iter(TG_NOTIFY_EVENT_INHERITS.items()))
    user = _user('{"' + parent + '": false}')

    assert user.has_tg_notify_event(parent) is False
    assert user.has_tg_notify_event(child) is False
    assert user.merged_tg_notify_events()[parent] is False
    assert user.merged_tg_notify_events()[child] is False


def test_empty_object_reads_as_defaults():
    user = _user("{}")

    assert user.merged_tg_notify_events() == dict(DEFAULT_TG_NOTIFY_EVENTS)
