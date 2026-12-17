"""Explicit actor context for admin operations shared by HTTP routers and Telegram bot.

Admin handlers must not synthesize a Starlette ``Request`` to reach HTTP endpoints:
the audit log then records ``127.0.0.1``, notifications use a bogus timezone and the
service layer depends on the HTTP boundary. Services accept this context instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from starlette.requests import Request

from app.config import get_settings
from app.services.action_log import log_action
from app.services.admin_notify import admin_notify_service
from app.services.notify_time import effective_user_timezone, get_client_timezone_from_request


@dataclass(frozen=True)
class AdminActor:
    user_id: int | None
    username: str | None
    source: str
    remote_addr: str | None = None
    client_timezone: str | None = None


def actor_from_request(admin: Any, request: Request | None) -> AdminActor:
    """Web/API actor: real client IP and browser timezone from the request headers."""
    remote_addr: str | None = None
    client_timezone: str | None = None
    if request is not None:
        from app.services.ip_restriction import ip_restriction_service

        try:
            remote_addr = ip_restriction_service.get_client_ip(request)
        except Exception:  # noqa: BLE001 - missing client info must not break an admin action
            remote_addr = None
        client_timezone = get_client_timezone_from_request(request)
    return AdminActor(
        user_id=getattr(admin, "id", None),
        username=getattr(admin, "username", None),
        source="web",
        remote_addr=remote_addr,
        client_timezone=client_timezone,
    )


def actor_from_telegram_bot(user: Any, telegram_user_id: str) -> AdminActor:
    """Bot actor: audit source identifies the Telegram account, timezone comes from the profile."""
    return AdminActor(
        user_id=getattr(user, "id", None),
        username=getattr(user, "username", None),
        source="telegram_bot",
        remote_addr=f"telegram:{telegram_user_id}",
        client_timezone=effective_user_timezone(user),
    )


def audit_admin_action(
    db: Any,
    actor: AdminActor,
    action: str,
    details: str | None = None,
    *,
    check_enabled: bool = False,
) -> None:
    if check_enabled and not get_settings().audit_log_enabled:
        return
    if actor.source == "telegram_bot" and details and not details.startswith("source="):
        details = f"source=telegram_bot; {details}"
    log_action(
        db,
        action=action,
        user_id=actor.user_id,
        username=actor.username,
        details=details,
        remote_addr=actor.remote_addr,
    )


def notify_admin_settings_change(
    db: Any,
    actor: AdminActor,
    settings_key: str,
    **kwargs: Any,
) -> None:
    kwargs.setdefault("actor_username", actor.username or "")
    if actor.client_timezone is not None:
        kwargs.setdefault("client_timezone", actor.client_timezone)
    admin_notify_service.send_settings_change(db, settings_key=settings_key, **kwargs)
