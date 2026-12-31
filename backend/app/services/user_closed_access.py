"""Closed-access view for the user portal and the Mini App (Stage 3, Task 11).

Spec 7.4: while access is closed the person sees the reason on top, configs
stay listed and downloads stay available.

States (in priority order):
- ``suspended``     — admin suspend (``user_suspended``)
- ``traffic_limit`` — per-user traffic limit exhausted (``user_traffic_limit``)
- ``expired``      — ``access_until`` is in the past
- ``expiring``     — ``access_until`` within the next 7 days (amber, not closed yet)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.models import User
from app.services.shared_helpers import as_utc as _as_utc

# Окно предупреждения об истечении (amber-баннер «Доступ до DD.MM»).
EXPIRING_WINDOW_DAYS = 7
# Месяц в grace-периоде считается как 30 дней (тот же ориентир, что в user_grace).
MONTH_DAYS = 30


def _now() -> datetime:
    return datetime.now(timezone.utc)


def closed_access_view(user: User, now: datetime | None = None) -> dict | None:
    """Состояние закрытого доступа пользователя или ``None`` (доступ открыт).

    Возвращает ``{"state", "reason", "access_until"}``:
    - ``state`` — suspended | traffic_limit | expired | expiring
    - ``reason`` — причина приостановки (только если админ разрешил её показывать)
    - ``access_until`` — ISO-дата срока доступа (для expired/expiring)
    """
    current = _as_utc(now) or _now()
    if user.suspended_at is not None:
        return {
            "state": "suspended",
            "reason": user.suspend_reason if user.suspend_reason_visible else None,
            "access_until": None,
        }
    if user.traffic_limit_blocked:
        return {"state": "traffic_limit", "reason": None, "access_until": None}
    until = _as_utc(user.access_until)
    if until is not None and until <= current:
        return {"state": "expired", "reason": None, "access_until": until.isoformat()}
    if until is not None and until <= current + timedelta(days=EXPIRING_WINDOW_DAYS):
        return {"state": "expiring", "reason": None, "access_until": until.isoformat()}
    return None


def access_label(user: User, now: datetime | None = None) -> str:
    """Короткое состояние доступа для бота: «до 01.02.2026», «истёк 01.02.2026», «приостановлен»…"""
    state = (closed_access_view(user, now) or {}).get("state")
    if state == "suspended":
        return "приостановлен"
    if state == "traffic_limit":
        return "лимит трафика исчерпан"
    if user.access_until is None:
        return "бессрочно"
    return f"{'истёк' if state == 'expired' else 'до'} {user.access_until:%d.%m.%Y}"


def grace_hold_view(
    user: User, grace_months: int, now: datetime | None = None
) -> dict | None:
    """Удержание по истечении срока: ``{"elapsed_months", "limit_months"}`` или ``None``.

    Показывается в шапке карточки абонента: «Истёк: удержание N из M мес.».
    """
    if grace_months <= 0:
        return None
    current = _as_utc(now) or _now()
    until = _as_utc(user.access_until)
    if until is None or until > current:
        return None
    elapsed_days = (current - until).days
    elapsed_months = elapsed_days // MONTH_DAYS
    if elapsed_months <= 0:
        return None
    return {"elapsed_months": int(elapsed_months), "limit_months": int(grace_months)}


def _admin_contact_url(db: Session) -> str | None:
    """Ссылка на бота для «Написать администратору» (если бот настроен)."""
    from app.services.app_setting_store import _get_setting

    username = (_get_setting(db, "telegram_bot_username", "") or "").strip().lstrip("@")
    if not username:
        return None
    return f"https://t.me/{username}"


def _messaging_enabled() -> bool:
    """Модуль «Сообщения абонентов» включён? Иначе кнопки чата в Mini App не показываем."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("user_messaging")


def closed_access_payload(db: Session, user: User, now: datetime | None = None) -> dict | None:
    """Закрытый доступ + доступные действия (для портала и Mini App)."""
    view = closed_access_view(user, now)
    if view is None:
        return None
    # Without a linked Telegram the bot offers only a request for a new account.
    linked = bool((user.telegram_id or "").strip())
    view["requests_enabled"] = linked
    view["contact_url"] = _admin_contact_url(db) if linked else None
    view["messaging_enabled"] = _messaging_enabled()
    return view


def subscriber_actions(db: Session, user: User) -> dict | None:
    """Only the currently linked subscriber may see a request, never receipt IDs."""
    from app.models import UserAccessRequest, UserRole
    from app.services.feature_guards import get_feature_service
    from app.services.user_access_requests import REQUEST_TYPE_ADD_CONFIG, REQUEST_TYPE_EXTEND, guest_request_status

    if user.role != UserRole.user or not user.telegram_id or not user.is_active or user.provision_state == "pending_deletion":
        return None

    def latest(kind: str) -> dict | None:
        request = (
            db.query(UserAccessRequest)
            .filter_by(user_id=user.id, telegram_id=user.telegram_id, request_type=kind)
            .order_by(UserAccessRequest.id.desc())
            .first()
        )
        if not request:
            return None
        state = guest_request_status(request)
        return {
            "id": request.id,
            "state": state,
            "reason": request.reject_reason if state == "rejected" else None,
            "receipt_received": bool(request.receipt_file_id),
        }

    renew = latest(REQUEST_TYPE_EXTEND)
    device = latest(REQUEST_TYPE_ADD_CONFIG)
    bot = _admin_contact_url(db) if user.suspended_at is None else None
    received = renew and renew["state"] == "pending" and renew["receipt_received"]
    return {
        "renew": renew,
        "device": device,
        "can_redeem": user.suspended_at is None and get_feature_service().is_enabled("unlock_codes"),
        "pay_url": f"{bot}?start=pay" if bot and not received else None,
        "device_url": f"{bot}?start=add_device" if bot and (not device or device["state"] != "pending") else None,
    }
