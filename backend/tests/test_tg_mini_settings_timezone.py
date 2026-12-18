"""GET /tg-mini/settings отдаёт часовой пояс панели пользователя (для «даты до» в Mini App)."""

from types import SimpleNamespace

import pytest

from app.models import User, UserRole
from app.routers.tg_mini import settings as tg_settings


@pytest.fixture(autouse=True)
def _stub_host(monkeypatch):
    from app.routers import tg_mini as root

    monkeypatch.setattr(tg_settings, "get_active_adapter", lambda db: SimpleNamespace(get_server_ip=lambda: "1.2.3.4"))
    monkeypatch.setattr(tg_settings, "resolve_effective_visible_vpn_profiles", lambda db, user: ["openvpn"])
    monkeypatch.setattr(root, "_get_bot_token", lambda db: "")


def _user(**kwargs) -> User:
    return User(username="ivan", password_hash="x", role=UserRole.user, is_active=True, **kwargs)


@pytest.mark.parametrize(
    ("user_kwargs", "expected_timezone"),
    [
        ({"timezone": "Asia/Tokyo"}, "Asia/Tokyo"),
        ({"timezone": "", "last_client_timezone": "Europe/Berlin"}, "Europe/Berlin"),
        ({"timezone": ""}, None),
        ({"timezone": "Not/AZone"}, None),
    ],
)
def test_settings_returns_expected_timezone(user_kwargs, expected_timezone):
    result = tg_settings.mini_settings(db=None, current_user=_user(**user_kwargs))
    assert result["timezone"] == expected_timezone
