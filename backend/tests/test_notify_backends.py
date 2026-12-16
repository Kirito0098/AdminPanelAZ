from __future__ import annotations

import pytest

from app.services import notify_backends


def test_register_backend_and_dispatch_passes_arguments():
    seen = []

    def handler(**kwargs):
        seen.append(kwargs)

    name = "test-backend-dispatch"
    notify_backends.register_notify_backend(name, handler)
    notify_backends.dispatch_admin_notify(
        None,
        event_type="login_success",
        text="hello",
        recipients=[],
        bot_token="token",
    )

    assert seen and seen[-1]["event_type"] == "login_success"
    assert seen[-1]["text"] == "hello"


def test_duplicate_backend_name_is_rejected():
    name = "test-backend-duplicate"
    notify_backends.register_notify_backend(name, lambda **_kwargs: None)

    with pytest.raises(ValueError):
        notify_backends.register_notify_backend(name, lambda **_kwargs: None)


def test_failing_backend_does_not_break_dispatch():
    def broken(**_kwargs):
        raise RuntimeError("boom")

    notify_backends.register_notify_backend("test-backend-broken", broken)
    notify_backends.dispatch_admin_notify(
        None,
        event_type="login_success",
        text="hello",
        recipients=[],
        bot_token="token",
    )
