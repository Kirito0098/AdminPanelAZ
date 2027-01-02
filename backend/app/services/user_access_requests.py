"""Access requests: submit + anti-abuse (D8), approve/reject race, approval→delivery (D12).

Подача заявок, защита от злоупотреблений, rozw争议 حل через условие
pending→approved и единая доставка «Доступ одобрен» в личный чат requester'а.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from html import escape
from time import monotonic
from typing import Any

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from fastapi import HTTPException

from app.services.plural import plural_ru
from app.models import (
    ProvisioningPreset,
    TelegramRequestBan,
    TelegramUserArchive,
    User,
    UserAccessRequest,
    UserNodeAssignment,
    UserRole,
    VpnConfig,
    VpnType,
)
from app.services.admin_panel_notifications import write_admin_panel_notification
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.telegram_recipients import filter_notify_recipients
from app.auth import get_password_hash
from app.database import SessionLocal
from app.services.feature_guards import get_feature_service
from app.services.client_names import assert_client_base_name_valid
from app.services.client_portal import (
    get_or_create_user_portal_token,
    resolve_portal_base_url,
    user_link_response,
)
from app.services.password_policy import validate_password
from app.services.self_service import password_change_required_on_admin_set
from app.services.rate_limit.backends import MemoryRateLimitBackend
from app.services.rate_limit.sliding_window import SlidingWindowLimiter
from app.services.protocols import protocol_badge
from app.services import telegram_api
from app.services.telegram_api import send_message
from app.services.user_provisioning import (
    _protocol_feature_enabled,
    enqueue_user_provision,
    plan_add_index,
    plan_name_count,
    validate_plan_nodes,
)

logger = logging.getLogger(__name__)

REQUEST_TYPE_NEW_USER = "new_user"
REQUEST_TYPE_ADD_CONFIG = "add_config"
REQUEST_TYPE_EXTEND = "extend_access"

REQUEST_TYPES = (REQUEST_TYPE_NEW_USER, REQUEST_TYPE_ADD_CONFIG, REQUEST_TYPE_EXTEND)

# Верхняя граница ``config_quota`` в схемах панели (``Field(le=1000)``).
_CONFIG_QUOTA_MAX = 1000

REQUEST_TYPE_LABELS: dict[str, str] = {
    REQUEST_TYPE_NEW_USER: "новый пользователь",
    REQUEST_TYPE_ADD_CONFIG: "дополнительный конфиг",
    REQUEST_TYPE_EXTEND: "продление доступа",
}

SETTING_ACCEPT_REQUESTS = "telegram_accept_access_requests"
SETTING_PENDING_CAP = "telegram_new_user_request_pending_cap"
SETTING_BOT_TOKEN = "telegram_bot_token"

# Pending-заявка живёт не дольше: старше — ``expired`` (данные остаются в истории),
# иначе очередь висит вечно и глобальный cap закрывает приём навсегда.
PENDING_REQUEST_TTL_DAYS = 7
# Отметка последнего уведомления «очередь заполнена»: не чаще раза в час.
CAP_NOTIFIED_AT_SETTING = "telegram_access_request_cap_notified_at"
_CAP_NOTIFY_INTERVAL = timedelta(hours=1)

COOLDOWN_HOURS = 24
# Настройка панели: сколько часов держать кулдаун после отказа (0 — выключен).
COOLDOWN_SETTING = "access_request_cooldown_hours"
TELEGRAM_USERNAME_RE = re.compile(r"^[a-zA-Z0-9_]{5,32}$")

# Приём чеков (Task 11): фото только, лимит 5 шт на 600 с.
_RECEIPT_LIMIT = 5
_RECEIPT_WINDOW_SECONDS = 600
_receipt_rate_limit = SlidingWindowLimiter(MemoryRateLimitBackend())


class RequestError(Exception):
    """Базовая доменная ошибка заявки."""


class RequestsClosed(RequestError):
    """Приём заявок закрыт (настройкой, лимитом или блокировкой)."""


class AlreadyPending(RequestError):
    """У requester'а уже есть pending-заявка этого типа."""


class AlreadyHasAccess(RequestError):
    """Telegram уже привязан к аккаунту: заявка new_user не нужна (устаревшая кнопка)."""


class CooldownActive(RequestError):
    """После отказа можно подать заново не ранее чем через 24 ч."""


class Banned(RequestError):
    """telegram_id заблокирован админом."""


class NotBound(RequestError):
    """Telegram не привязан к пользователю (требуется для add_config / extend_access)."""


class AlreadyDecided(RequestError):
    """Заявка уже одобрена или отклонена (проигравшая сторона гонки)."""


class PresetRequired(RequestError):
    """Для new_user не задан шаблон по умолчанию — решение задаётся в панели."""


class TelegramAlreadyBound(RequestError):
    """telegram_id уже привязан к другому пользователю (admin-only текст)."""

    def __init__(self, admin_detail: str, user_id: int, username: str):
        super().__init__(admin_detail)
        self.admin_detail = admin_detail
        self.user_id = user_id
        self.username = username


class ReceiptMustBePhoto(RequestError):
    """Пользователь прислал не фото (документ/файл) вместо чека."""


def cooldown_hours(db: Session) -> int:
    """Часы кулдауна после отказа; 0 — выключен."""
    raw = _get_setting(db, COOLDOWN_SETTING, str(COOLDOWN_HOURS)).strip()
    try:
        hours = int(raw)
    except ValueError:
        return COOLDOWN_HOURS
    return max(0, min(720, hours))


def set_cooldown_hours(db: Session, hours: int) -> int:
    value = max(0, min(720, int(hours)))
    _set_setting(db, COOLDOWN_SETTING, str(value))
    return value


def list_cooldown_blocked(
    db: Session, *, limit: int = 50, offset: int = 0, q: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """Кто сейчас в кулдауне: страница списка и общее число людей.

    Группировка в SQL по telegram_id (последний отказ), поэтому тысячи отказов
    не тянутся в Python целиком.
    """
    hours = cooldown_hours(db)
    if hours <= 0:
        return [], 0
    since = datetime.utcnow() - timedelta(hours=hours)
    filters = [
        UserAccessRequest.status == "rejected",
        UserAccessRequest.reviewed_at.isnot(None),
        UserAccessRequest.reviewed_at >= since,
        UserAccessRequest.cooldown_waived.is_(False),
    ]
    needle = (q or "").strip().lower()
    if needle:
        pattern = f"%{needle}%"
        filters.append(
            or_(
                func.lower(UserAccessRequest.telegram_id).like(pattern),
                func.lower(func.coalesce(UserAccessRequest.telegram_username, "")).like(pattern),
                func.ulower(func.coalesce(UserAccessRequest.telegram_name, "")).like(pattern),
            )
        )
    grouped = (
        db.query(
            UserAccessRequest.telegram_id.label("telegram_id"),
            func.max(UserAccessRequest.reviewed_at).label("rejected_at"),
        )
        .filter(*filters)
        .group_by(UserAccessRequest.telegram_id)
        .order_by(func.max(UserAccessRequest.reviewed_at).desc())
    )
    total = grouped.count()
    page = grouped.offset(max(0, offset)).limit(max(1, min(200, limit))).all()
    if not page:
        return [], int(total or 0)

    page_ids = [row.telegram_id for row in page]
    details = (
        db.query(UserAccessRequest)
        .filter(
            UserAccessRequest.telegram_id.in_(page_ids),
            UserAccessRequest.status == "rejected",
            UserAccessRequest.cooldown_waived.is_(False),
        )
        .order_by(UserAccessRequest.reviewed_at.desc())
        .all()
    )
    latest: dict[str, UserAccessRequest] = {}
    for row in details:
        latest.setdefault(row.telegram_id, row)

    blocked: list[dict[str, Any]] = []
    for row in page:
        detail = latest.get(row.telegram_id)
        if detail is None:
            continue
        blocked.append(
            {
                "telegram_id": row.telegram_id,
                "name": detail.telegram_username or detail.telegram_name or row.telegram_id,
                "request_type": detail.request_type,
                "rejected_at": row.rejected_at,
                "until": row.rejected_at + timedelta(hours=hours),
            }
        )
    return blocked, int(total or 0)


def release_cooldown(db: Session, telegram_id: str) -> int:
    """Снять кулдаун для telegram_id: помечаем отказы как прощённые."""
    hours = cooldown_hours(db)
    query = db.query(UserAccessRequest).filter(
        UserAccessRequest.telegram_id == str(telegram_id).strip(),
        UserAccessRequest.status == "rejected",
        UserAccessRequest.cooldown_waived.is_(False),
    )
    if hours > 0:
        query = query.filter(
            UserAccessRequest.reviewed_at.isnot(None),
            UserAccessRequest.reviewed_at >= datetime.utcnow() - timedelta(hours=hours),
        )
    released = query.update(
        {UserAccessRequest.cooldown_waived: True}, synchronize_session=False
    )
    db.commit()
    return int(released or 0)


def pending_requests(db: Session):
    return db.query(UserAccessRequest).filter(
        UserAccessRequest.status == "pending",
        UserAccessRequest.created_at >= datetime.utcnow() - timedelta(days=PENDING_REQUEST_TTL_DAYS),
    )


def guest_request(db: Session, telegram_id: str) -> UserAccessRequest | None:
    return (
        db.query(UserAccessRequest)
        .filter_by(telegram_id=str(telegram_id), request_type=REQUEST_TYPE_NEW_USER)
        .order_by(UserAccessRequest.id.desc())
        .first()
    )


def guest_request_status(request: UserAccessRequest | None) -> str:
    if request is None:
        return "none"
    created = getattr(request, "created_at", None)
    if request.status == "pending" and created and created < datetime.utcnow() - timedelta(days=PENDING_REQUEST_TTL_DAYS):
        return "expired"
    return request.status


def cancel_guest_request(db: Session, telegram_id: str, request_id: int) -> bool:
    """Claim the same pending row as approval does, without imposing a rejection cooldown."""
    changed = (
        pending_requests(db)
        .filter_by(id=request_id, telegram_id=str(telegram_id), request_type=REQUEST_TYPE_NEW_USER)
        .update({UserAccessRequest.status: "cancelled"}, synchronize_session="fetch")
    )
    db.commit()
    return changed == 1


def pending_guest_request(db: Session, telegram_id: str) -> UserAccessRequest | None:
    return (
        pending_requests(db)
        .filter_by(telegram_id=str(telegram_id), request_type=REQUEST_TYPE_NEW_USER)
        .order_by(UserAccessRequest.id.desc())
        .first()
    )


def _accept_requests(db: Session) -> bool:
    return _get_setting(db, SETTING_ACCEPT_REQUESTS, "false").strip().lower() == "true"


def _pending_cap(db: Session) -> int:
    raw = _get_setting(db, SETTING_PENDING_CAP, "50").strip()
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 50


def expire_stale_pending_requests(db: Session) -> list[int]:
    """Пометить pending-заявки старше TTL как ``expired`` и вернуть их id.

    Тот же статус, что ставит retention; здесь — до подсчёта cap и в выборках
    админа, чтобы старые заявки не держали очередь и не выглядели активными.
    Карточки заявителей обновляет вызывающий через ``refresh_expired_request_cards``
    после коммита, вне транзакции.
    """
    cutoff = datetime.utcnow() - timedelta(days=PENDING_REQUEST_TTL_DAYS)
    stale_ids = [
        row[0]
        for row in db.query(UserAccessRequest.id)
        .filter(
            UserAccessRequest.status == "pending",
            UserAccessRequest.created_at < cutoff,
        )
        .all()
    ]
    if not stale_ids:
        return []
    changed = (
        db.query(UserAccessRequest)
        .filter(
            UserAccessRequest.id.in_(stale_ids),
            UserAccessRequest.status == "pending",
        )
        .update({UserAccessRequest.status: "expired"}, synchronize_session=False)
    )
    if not changed:
        return []
    db.commit()
    return stale_ids


def refresh_expired_request_cards(request_ids: list[int]) -> None:
    """Best-effort обновление карточек заявителей после истечения (вне транзакции)."""
    if not request_ids:
        return
    from app.services.telegram_widgets import refresh_access_request_cards_sync

    for request_id in request_ids:
        try:
            refresh_access_request_cards_sync(int(request_id))
        except Exception:  # noqa: BLE001 — карточка заявителя не должна ломать запрос
            logger.warning(
                "expired request card refresh schedule failed for %s",
                request_id,
                exc_info=True,
            )


def _is_bound(db: Session, telegram_id: str) -> User | None:
    return (
        db.query(User)
        .filter(User.telegram_id == telegram_id, User.provision_state != "pending_deletion")
        .first()
    )


def _login_is_free(db: Session, username: str) -> bool:
    """Логин уникален по таблице целиком: ``ix_users_username`` не смотрит на состояние.

    Абонент в ``pending_deletion`` всё ещё занимает свой логин, иначе вставка
    падает на уникальном индексе.
    """
    return _login_holder(db, username) is None


def _login_holder(db: Session, username: str) -> User | None:
    """Абонент, который уже занял этот логин (в любом состоянии)."""
    return db.query(User).filter(User.username == username).first()


def _base_name_is_free(db: Session, base_name: str) -> bool:
    """Имя конфигов свободно без учёта регистра среди всех абонентов.

    ``uq_users_client_base_name_lower`` не различает ``provision_state``, поэтому
    база, занятая абонентом «в удалении», тоже считается занятой.
    """
    return _base_name_holder(db, base_name) is None


def _base_name_holder(db: Session, base_name: str) -> User | None:
    """Абонент, который уже занял это имя конфигов (без учёта регистра)."""
    lowered = (base_name or "").strip().lower()
    if not lowered:
        return None
    return db.query(User).filter(func.lower(User.client_base_name) == lowered).first()


def _name_conflict_error(holder: User, *, label: str, value: str, word: str) -> ValueError:
    """Понятная ошибка о занятом имени: отдельно — когда абонент ещё удаляется."""
    if holder.provision_state == "pending_deletion":
        return ValueError(
            f"{label} «{value}» ещё {word}: абонент {holder.username} удаляется — "
            "подождите немного или укажите другое имя"
        )
    return ValueError(
        f"{label} «{value}» уже {word} абонентом {holder.username} — укажите другое имя"
    )


def _propose_login(db: Session, telegram_username: str | None, telegram_id: str) -> str:
    if telegram_username and TELEGRAM_USERNAME_RE.fullmatch(telegram_username) and _login_is_free(db, telegram_username):
        return telegram_username
    return f"tg{telegram_id}"


def _requester_label(
    telegram_name: str | None,
    telegram_username: str | None,
    telegram_id: str,
) -> str:
    """«Иван · @ivan · ID 123» для ленты уведомлений (без HTML)."""
    parts: list[str] = []
    if telegram_name:
        parts.append(telegram_name.strip())
    if telegram_username:
        parts.append(f"@{telegram_username.strip()}")
    parts.append(f"ID {telegram_id}")
    return " · ".join(parts)


def submit_access_request(
    db: Session,
    *,
    request_type: str,
    telegram_id: str,
    telegram_username: str | None = None,
    telegram_name: str | None = None,
    user_id: int | None = None,
    requested_count: int = 1,
    user_note: str | None = None,
    receipt_file_id: str | None = None,
) -> UserAccessRequest:
    """Создать заявку на доступ с защитой от злоупотреблений (D8).

    Raises: RequestsClosed, AlreadyPending, CooldownActive, Banned, NotBound.
    """
    if request_type not in REQUEST_TYPES:
        raise ValueError(f"Неизвестный тип заявки: {request_type}")
    telegram_id = str(telegram_id).strip()
    # Профиль из Telegram: подрезаем под размеры колонок (64 / 128).
    telegram_username = (telegram_username or "").strip().lstrip("@")[:64] or None
    telegram_name = (telegram_name or "").strip()[:128] or None

    if request_type == REQUEST_TYPE_NEW_USER:
        # Telegram уже привязан к активному абоненту — доступ есть. Так бывает, когда
        # после одобрения в чате осталась старая клавиатура «Запросить доступ»:
        # повторная заявка не создаётся, пользователю возвращается меню абонента.
        bound = _is_bound(db, telegram_id)
        if bound is not None and bound.is_active:
            raise AlreadyHasAccess(
                "У вас уже есть доступ. Нужно ещё устройство — нажмите «Запросить ещё конфиг»."
            )
        # Новые пользователи из Telegram по умолчанию не принимаются.
        if not _accept_requests(db):
            raise RequestsClosed("Приём заявок временно закрыт")
        # Баннные получают тот же нейтральный ответ, что и лимит.
        ban = (
            db.query(TelegramRequestBan)
            .filter(TelegramRequestBan.telegram_id == telegram_id)
            .first()
        )
        if ban is not None:
            raise Banned("Приём заявок временно закрыт")
        # Глобальный лимит pending new_user заявок. Просроченные (старше TTL)
        # сначала переводим в ``expired`` — они не должны держать приём закрытым.
        expired_ids = expire_stale_pending_requests(db)
        refresh_expired_request_cards(expired_ids)
        pending_count = (
            db.query(UserAccessRequest)
            .filter(
                UserAccessRequest.request_type == REQUEST_TYPE_NEW_USER,
                UserAccessRequest.status == "pending",
            )
            .count()
        )
        cap = _pending_cap(db)
        if pending_count >= cap:
            _notify_admins_cap_reached(db, pending_count=pending_count, cap=cap)
            raise RequestsClosed("Приём заявок временно закрыт")

    # Один pending на (telegram_id, request_type) — частичный уникальный индекс.
    existing = (
        db.query(UserAccessRequest)
        .filter(
            UserAccessRequest.telegram_id == telegram_id,
            UserAccessRequest.request_type == request_type,
            UserAccessRequest.status == "pending",
        )
        .first()
    )
    if existing is not None:
        raise AlreadyPending("У вас уже есть заявка в ожидании рассмотрения")

    # Кулдаун 24 ч после отказа того же типа.
    last_rejected = (
        db.query(UserAccessRequest)
        .filter(
            UserAccessRequest.telegram_id == telegram_id,
            UserAccessRequest.request_type == request_type,
            UserAccessRequest.status == "rejected",
            UserAccessRequest.reviewed_at.isnot(None),
            UserAccessRequest.cooldown_waived.is_(False),
        )
        .order_by(UserAccessRequest.reviewed_at.desc())
        .first()
    )
    hours = cooldown_hours(db)
    if hours > 0 and last_rejected is not None and last_rejected.reviewed_at is not None:
        if datetime.utcnow() - last_rejected.reviewed_at < timedelta(hours=hours):
            raise CooldownActive(
                f"Подать заявку повторно можно не ранее чем через {hours} ч после отказа"
            )

    # add_config / extend_access только от привязанного Telegram-аккаунта.
    if request_type in (REQUEST_TYPE_ADD_CONFIG, REQUEST_TYPE_EXTEND):
        user = db.get(User, user_id) if user_id is not None else None
        if user is None or (user.telegram_id or "").strip() != telegram_id:
            raise NotBound("Telegram не привязан к этому пользователю")

    row = UserAccessRequest(
        request_type=request_type,
        telegram_id=telegram_id,
        telegram_username=telegram_username,
        telegram_name=telegram_name,
        user_id=user_id,
        requested_count=requested_count,
        user_note=user_note,
        receipt_file_id=receipt_file_id,
        status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    # Колокол в панели (всегда пишется, даже когда Telegram выключен).
    write_admin_panel_notification(
        db,
        event_type=f"access_request_{request_type}",
        title=f"Новая заявка на доступ: {REQUEST_TYPE_LABELS[request_type]}",
        message=_requester_label(telegram_name, telegram_username, telegram_id),
        action_payload={"request_id": row.id, "request_type": request_type},
    )
    # Админы — только в личные чаты (telegram_id), никогда не в telegram_chat_id (группа).
    _notify_admins_new_request(db, row)
    return row


def _bot_token(db: Session) -> str:
    return _get_setting(db, SETTING_BOT_TOKEN, "").strip()


def _default_preset_id(db: Session) -> int | None:
    preset = (
        db.query(ProvisioningPreset)
        .filter(ProvisioningPreset.is_default.is_(True))
        .first()
    )
    return preset.id if preset is not None else None


def _admin_request_keyboard(db: Session, request: UserAccessRequest) -> dict[str, Any] | None:
    """Клавиатура под карточкой заявки для админа: callback_data id и ссылка на Mini App-очередь."""
    from app.services import telegram_bot_i18n as i18n
    from app.services.telegram_bot_handlers.base import inline_button, inline_keyboard

    rid = request.id
    rows: list[list[dict[str, str]]] = []
    if request.request_type == REQUEST_TYPE_NEW_USER:
        # «Одобрить» одним кликом возможно только с шаблоном по умолчанию.
        # Без шаблона всё равно показываем кнопку («Настроить»), иначе админу
        # остаётся только «Отклонить» и заявку негде принять.
        label = (
            i18n.BTN_REQUEST_APPROVE
            if _default_preset_id(db) is not None
            else i18n.BTN_REQUEST_CONFIGURE
        )
        rows.append([inline_button(label, callback_data=f"ar:a:{rid}")])
        rows.append([inline_button(i18n.BTN_REQUEST_REJECT, callback_data=f"ar:r:{rid}")])
    elif request.request_type == REQUEST_TYPE_ADD_CONFIG:
        rows.append([inline_button(i18n.BTN_REQUEST_APPROVE_MORE, callback_data=f"ar:a:{rid}")])
        rows.append([inline_button(i18n.BTN_REQUEST_REJECT, callback_data=f"ar:r:{rid}")])
    elif request.request_type == REQUEST_TYPE_EXTEND:
        rows.append(
            [
                inline_button(i18n.BTN_REQUEST_EXTEND_30, callback_data=f"ar:e30:{rid}"),
                inline_button(i18n.BTN_REQUEST_EXTEND_60, callback_data=f"ar:e60:{rid}"),
            ]
        )
        rows.append([inline_button(i18n.BTN_REQUEST_EXTEND_CUSTOM, callback_data=f"ar:ec:{rid}")])
        rows.append([inline_button(i18n.BTN_REQUEST_REJECT, callback_data=f"ar:r:{rid}")])
    if not rows:
        return None
    bot_username = _get_setting(db, "telegram_bot_username", "").strip().lstrip("@")
    if bot_username:
        rows.append(
            [
                inline_button(
                    i18n.BTN_OPEN_MINI_APP,
                    url=f"https://t.me/{bot_username}?startapp=requests",
                )
            ]
        )
    return inline_keyboard(rows)


def _run_async(coro) -> Any:
    """Запустить корутину синхронно, не блокируя рабочий цикл бота."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return telegram_api.run_with_local_bot_api_client(coro)
    # В потоке бота цикл уже крутится — выполняем в отдельном потоке со своим
    # временным циклом и отдельным Bot API клиентом.
    box: dict[str, Any] = {}

    def _target() -> None:
        try:
            box["value"] = telegram_api.run_with_local_bot_api_client(coro)
        except BaseException as exc:  # нет права падать при уведомлении
            box["exc"] = exc

    thread = threading.Thread(target=_target, daemon=True)
    thread.start()
    thread.join(timeout=30)
    if "exc" in box:
        raise box["exc"]
    return box.get("value")


def _admin_request_text(db: Session, request: UserAccessRequest) -> str:
    """Текст карточки заявки для админа (HTML). Общий для отправки и обновления."""
    history = format_requester_history(db, request.telegram_id)
    type_label = REQUEST_TYPE_LABELS.get(request.request_type, request.request_type)
    lines = [f"<b>Заявка на доступ</b>: {escape(type_label, quote=False)}"]
    if request.user_id:
        bound = db.get(User, request.user_id)
        if bound is not None:
            lines.append(f"Абонент: <code>{escape(bound.username, quote=False)}</code>")
    if request.telegram_name:
        lines.append(f"Имя: {escape(request.telegram_name, quote=False)}")
    if request.telegram_username:
        lines.append(f"Ник: @{escape(request.telegram_username, quote=False)}")
    lines.append(f"Telegram ID: <code>{escape(request.telegram_id, quote=False)}</code>")
    if request.user_note:
        lines.append(f"Комментарий: {escape(request.user_note, quote=False)}")
    if request.receipt_file_id:
        lines.append("Чек: приложен")
    if history:
        lines.append(f"История: {escape(history, quote=False)}")
    return "\n".join(lines)


def _notify_admins_cap_reached(db: Session, *, pending_count: int, cap: int) -> None:
    """Сообщить админам, что очередь заявок упёрлась в cap — не чаще раза в час.

    Отметку времени ставим до отправки: серия отказов в одну секунду не заспамит
    ни колокольчик, ни Telegram.
    """
    now = datetime.utcnow()
    raw = _get_setting(db, CAP_NOTIFIED_AT_SETTING, "").strip()
    try:
        last = datetime.fromisoformat(raw) if raw else None
    except ValueError:
        last = None
    if last is not None and now - last < _CAP_NOTIFY_INTERVAL:
        return
    _set_setting(db, CAP_NOTIFIED_AT_SETTING, now.isoformat())
    db.commit()

    write_admin_panel_notification(
        db,
        event_type="access_request_cap",
        title="Заявки на доступ: очередь заполнена",
        message=(
            f"Активных заявок {pending_count} из {cap}. Новые заявки не принимаются, "
            f"пока очередь не разберут. Просроченные (старше {PENDING_REQUEST_TTL_DAYS} дн.) "
            "больше не считаются."
        ),
        level="warning",
    )

    bot_token = _bot_token(db)
    if not bot_token or not get_feature_service().is_enabled("telegram"):
        return
    admins = (
        db.query(User)
        .filter(User.role == UserRole.admin, User.is_active.is_(True), User.telegram_id.isnot(None))
        .all()
    )
    admins = [admin for admin in admins if admin.has_tg_notify_event("access_request")]
    admins = filter_notify_recipients(
        admins, lambda key, default="": _get_setting(db, key, default)
    )
    if not admins:
        return
    from app.services.telegram import send_tg_message

    text = (
        "⚠️ <b>Очередь заявок заполнена</b>\n"
        f"Активных заявок: {pending_count} из {cap}. Новые заявки не принимаются, "
        "пока вы не разберёте очередь."
    )
    for admin in admins:
        send_tg_message(bot_token, str(admin.telegram_id), text)


def _notify_admins_new_request(db: Session, request: UserAccessRequest) -> None:
    bot_token = _bot_token(db)
    if not bot_token or not get_feature_service().is_enabled("telegram"):
        return
    admins = (
        db.query(User)
        .filter(User.role == UserRole.admin, User.is_active.is_(True), User.telegram_id.isnot(None))
        .all()
    )
    admins = [admin for admin in admins if admin.has_tg_notify_event("access_request")]
    admins = filter_notify_recipients(
        admins, lambda key, default="": _get_setting(db, key, default)
    )
    if not admins:
        return
    text = _admin_request_text(db, request)
    keyboard = _admin_request_keyboard(db, request)
    refs: list[dict[str, Any]] = []
    for admin in admins:
        chat_id = str(admin.telegram_id)
        try:
            if request.receipt_file_id:
                result = _run_async(
                    telegram_api.send_photo(
                        bot_token,
                        chat_id,
                        request.receipt_file_id,
                        caption=text,
                        reply_markup=keyboard,
                    )
                )
            else:
                payload: dict[str, Any] = {
                    "chat_id": chat_id,
                    "text": text,
                    "parse_mode": "HTML",
                    "link_preview_options": {"is_disabled": True},
                }
                if keyboard is not None:
                    payload["reply_markup"] = keyboard
                result = _run_async(telegram_api.call_bot_api(bot_token, "sendMessage", payload=payload))
        except Exception as exc:  # никогда не блокирует подачу
            logger.warning("new request card to admin %s failed: %s", admin.id, exc)
            continue
        if isinstance(result, dict) and result.get("message_id") is not None:
            refs.append({"chat_id": chat_id, "message_id": int(result["message_id"])})
    if refs:
        request.admin_message_refs = json.dumps(refs, ensure_ascii=False)
        db.add(request)
        db.commit()


async def _edit_request_card(
    token: str, ref: dict[str, Any], text: str, keyboard: dict[str, Any]
) -> None:
    """Отредактировать карточку заявки, не зная её типа: текстовая или с фото-чеком."""
    payload = {"chat_id": str(ref["chat_id"]), "message_id": int(ref["message_id"])}
    result = await telegram_api.call_bot_api_result(
        token,
        "editMessageText",
        payload={
            **payload,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
            "reply_markup": keyboard,
        },
    )
    if result.ok:
        return
    await telegram_api.call_bot_api_result(
        token,
        "editMessageCaption",
        payload={**payload, "caption": text, "parse_mode": "HTML", "reply_markup": keyboard},
    )


async def refresh_admin_request_card(db: Session, request: UserAccessRequest) -> None:
    """Обновить текст уже отправленных админам карточек (сохранив кнопки заявки)."""
    token = _bot_token(db)
    if not token:
        return
    refs = json.loads(request.admin_message_refs or "[]")
    if not refs:
        return
    text = _admin_request_text(db, request)
    keyboard = _admin_request_keyboard(db, request)
    for ref in refs:
        try:
            await _edit_request_card(token, ref, text, keyboard)
        except Exception as exc:
            logger.warning("refresh request card %s failed: %s", ref, exc)


async def send_receipt_card_to_admins(db: Session, request: UserAccessRequest) -> None:
    """Чек пришёл после текстовой карточки: заменяем её фото-карточкой с кнопками решения.

    Старое сообщение удаляем (best-effort), новое сохраняем в `admin_message_refs`, чтобы
    дальнейшие правки и решение по заявке шли уже по фото-карточке.
    """
    token = _bot_token(db)
    if not token or not request.receipt_file_id:
        return
    refs = json.loads(request.admin_message_refs or "[]")
    if not refs:
        return
    text = _admin_request_text(db, request)
    keyboard = _admin_request_keyboard(db, request)
    new_refs: list[dict[str, Any]] = []
    for ref in refs:
        chat_id = str(ref["chat_id"])
        result = await telegram_api.call_bot_api(
            token,
            "sendPhoto",
            payload={
                "chat_id": chat_id,
                "photo": request.receipt_file_id,
                "caption": text,
                "parse_mode": "HTML",
                "reply_markup": keyboard,
            },
        )
        if not (isinstance(result, dict) and result.get("message_id") is not None):
            # Фото не ушло — оставляем старую карточку с кнопками рабочей.
            logger.warning("receipt card send failed for chat %s", chat_id)
            new_refs.append(ref)
            continue
        new_refs.append({"chat_id": chat_id, "message_id": int(result["message_id"])})
        await telegram_api.call_bot_api(
            token,
            "deleteMessage",
            payload={"chat_id": chat_id, "message_id": int(ref["message_id"])},
        )
    request.admin_message_refs = json.dumps(new_refs, ensure_ascii=False)
    db.add(request)
    db.commit()


# Не чаще одного запроса getChat на telegram_id в 10 минут: старые заявки
# дозаполняются в фоне, неудачи не долбят Bot API.
_PROFILE_BACKFILL_TTL_SECONDS = 600
_PROFILE_BACKFILL_ATTEMPT_LIMIT = 512
_profile_backfill_attempted: dict[str, float] = {}


def _profile_from_chat(info: dict[str, Any]) -> tuple[str | None, str | None]:
    username = str(info.get("username") or "").strip().lstrip("@")[:64] or None
    name = " ".join(
        str(part).strip()
        for part in (info.get("first_name"), info.get("last_name"))
        if part
    ).strip()[:128] or None
    return username, name


def _prune_profile_backfill_attempts(now: float) -> None:
    stale = [
        telegram_id
        for telegram_id, attempted_at in _profile_backfill_attempted.items()
        if now - attempted_at >= _PROFILE_BACKFILL_TTL_SECONDS
    ]
    for telegram_id in stale:
        _profile_backfill_attempted.pop(telegram_id, None)
    if len(_profile_backfill_attempted) < _PROFILE_BACKFILL_ATTEMPT_LIMIT:
        return
    # Кэш попыток не должен расти бесконечно на установке с тысячами заявок.
    oldest = sorted(_profile_backfill_attempted.items(), key=lambda item: item[1])
    for telegram_id, _ in oldest[: max(len(oldest) // 2, 1)]:
        _profile_backfill_attempted.pop(telegram_id, None)


def _profile_backfill_attempt_allowed(telegram_id: str) -> bool:
    now = monotonic()
    last_attempt = _profile_backfill_attempted.get(telegram_id)
    if last_attempt is not None and now - last_attempt < _PROFILE_BACKFILL_TTL_SECONDS:
        return False
    _prune_profile_backfill_attempts(now)
    _profile_backfill_attempted[telegram_id] = now
    return True


def _profile_backfill_candidates(request_ids: list[int]) -> list[tuple[int, str]]:
    """id + telegram_id заявок без имени/@ника; БД отпускаем до сетевых вызовов."""
    if not request_ids:
        return []
    db = SessionLocal()
    try:
        rows = (
            db.query(UserAccessRequest.id, UserAccessRequest.telegram_id)
            .filter(
                UserAccessRequest.id.in_(request_ids),
                UserAccessRequest.telegram_id.isnot(None),
                UserAccessRequest.telegram_id != "",
                or_(
                    UserAccessRequest.telegram_name.is_(None),
                    UserAccessRequest.telegram_name == "",
                ),
                or_(
                    UserAccessRequest.telegram_username.is_(None),
                    UserAccessRequest.telegram_username == "",
                ),
            )
            .order_by(UserAccessRequest.id.desc())
            .all()
        )
    finally:
        db.close()
    candidates: list[tuple[int, str]] = []
    for request_id, telegram_id in rows:
        value = str(telegram_id or "").strip()
        if value:
            candidates.append((int(request_id), value))
    return candidates


def _store_request_profile(
    request_id: int,
    telegram_id: str,
    username: str | None,
    name: str | None,
) -> bool:
    db = SessionLocal()
    try:
        request = db.get(UserAccessRequest, request_id)
        if request is None or str(request.telegram_id).strip() != telegram_id:
            return False
        if request.telegram_name or request.telegram_username:
            return False
        if username:
            request.telegram_username = username
        if name:
            request.telegram_name = name
        db.add(request)
        db.commit()
        return True
    finally:
        db.close()


def _refresh_request_card_after_backfill(request_id: int) -> None:
    """Карточки правим в своей сессии: сессия запроса не должна ждать Telegram."""
    db = SessionLocal()
    try:
        request = db.get(UserAccessRequest, request_id)
        if request is None or request.status != "pending" or not request.admin_message_refs:
            return
        _run_async(refresh_admin_request_card(db, request))
    except Exception as exc:  # noqa: BLE001 — дозаполнение профиля не должно ломать список
        logger.info("refresh request card %s after profile backfill failed: %s", request_id, exc)
    finally:
        db.close()


def backfill_missing_request_profiles(request_ids: list[int], *, limit: int = 5) -> int:
    """Дозаполнить имя/@ник старых заявок из Telegram — фоном и вне транзакции.

    ``getChat`` идёт между короткими сессиями: к моменту сетевого вызова ни одна
    транзакция панели не открыта, а запись профиля и правка карточек получают
    собственные сессии.
    """
    if not get_feature_service().is_enabled("telegram"):
        return 0
    token_db = SessionLocal()
    try:
        token = _bot_token(token_db)
    finally:
        token_db.close()
    if not token:
        return 0
    updated = 0
    for request_id, telegram_id in _profile_backfill_candidates(request_ids):
        if updated >= limit:
            break
        if not _profile_backfill_attempt_allowed(telegram_id):
            continue
        try:
            info = _run_async(
                telegram_api.call_bot_api(token, "getChat", payload={"chat_id": telegram_id})
            )
        except Exception as exc:  # noqa: BLE001 — best-effort дозаполнение
            logger.info("telegram getChat for request %s failed: %s", request_id, exc)
            continue
        if not isinstance(info, dict):
            continue
        username, name = _profile_from_chat(info)
        if not username and not name:
            continue
        if not _store_request_profile(request_id, telegram_id, username, name):
            continue
        _profile_backfill_attempted.pop(telegram_id, None)
        updated += 1
        _refresh_request_card_after_backfill(request_id)
    return updated


def schedule_request_profile_backfill(request_ids: list[int]) -> None:
    """Поставить дозаполнение профилей заявок в фон: GET списка не ждёт Telegram."""
    from app.services.background_tasks import _submit_in_current_context

    _submit_in_current_context(backfill_missing_request_profiles, list(request_ids))


def attach_receipt_from_update(
    db: Session,
    *,
    request_id: int,
    message: dict[str, Any],
    telegram_id: str,
) -> UserAccessRequest:
    """Прикрепить чек-фото к pending-заявке requester'а (только фото, largest file_id)."""
    photo = message.get("photo") if isinstance(message, dict) else None
    if not photo:
        raise ReceiptMustBePhoto("Пришлите чек фотографией (не файлом)")
    telegram_id = str(telegram_id).strip()
    _receipt_rate_limit.consume(
        f"tg-receipt:{telegram_id}", _RECEIPT_LIMIT, _RECEIPT_WINDOW_SECONDS,
        detail="Слишком много попыток прислать чек. Повторите позже.",
    )
    req = db.get(UserAccessRequest, int(request_id))
    if req is None:
        raise ValueError("Заявка не найдена")
    if str(req.telegram_id) != telegram_id:
        raise ValueError("Заявка не найдена")
    if req.status != "pending":
        raise ValueError("Заявка уже обработана")
    if req.request_type != REQUEST_TYPE_EXTEND:
        from app.services import telegram_bot_i18n as i18n

        raise ValueError(i18n.RECEIPT_ONLY_FOR_EXTEND)
    req.receipt_file_id = str(photo[-1]["file_id"])
    db.add(req)
    db.commit()
    db.refresh(req)
    return req


def format_requester_history(db: Session, telegram_id: str) -> str:
    """Админ-only сводка о telegram_id: архивные пользователи + история заявок."""
    parts: list[str] = []
    archives = (
        db.query(TelegramUserArchive)
        .filter(TelegramUserArchive.telegram_id == telegram_id)
        .order_by(TelegramUserArchive.deleted_at.desc())
        .all()
    )
    for archive in archives:
        when = ""
        if archive.created_at and archive.deleted_at:
            when = f"{archive.created_at:%d.%m}–{archive.deleted_at:%d.%m}"
        term = f" (последний срок {archive.last_term_days} дн.)" if archive.last_term_days else ""
        parts.append(f"Уже был пользователем {archive.username}{when}{term}")
    requests = (
        db.query(UserAccessRequest)
        .filter(UserAccessRequest.telegram_id == telegram_id)
        .all()
    )
    approved = sum(1 for r in requests if r.status == "approved")
    rejected = sum(1 for r in requests if r.status == "rejected")
    stats: list[str] = []
    if approved:
        stats.append(f"одобрен {plural_ru(approved, ('раз', 'раза', 'раз'))}")
    if rejected:
        stats.append(f"отклонён {plural_ru(rejected, ('раз', 'раза', 'раз'))}")
    if stats:
        parts.append(" · ".join(stats))
    return " · ".join(parts)


def _resolve_plan(
    db: Session,
    request: UserAccessRequest,
    *,
    preset_id: int | None,
    ad_hoc: dict[str, Any] | None,
) -> dict[str, Any]:
    """Разрешить план заявки: из шаблона или ad-hoc параметров."""
    if request.request_type == REQUEST_TYPE_NEW_USER:
        if ad_hoc and ad_hoc.get("config_ids"):
            # Одобрение с привязкой готовых конфигов: план не нужен.
            return {
                "config_ids": [int(cid) for cid in ad_hoc["config_ids"]],
                "username": ad_hoc.get("username"),
                "access_until": ad_hoc.get("access_until"),
                "config_quota": ad_hoc.get("config_quota"),
                "panel_login_enabled": ad_hoc.get("panel_login_enabled"),
                "password": ad_hoc.get("password"),
            }
        if preset_id is not None:
            preset = db.get(ProvisioningPreset, preset_id)
            if preset is None:
                raise ValueError("Шаблон не найден")
            try:
                node_ids = json.loads(preset.node_ids or "[]")
                protocols = json.loads(preset.protocols or "[]")
            except (ValueError, TypeError):
                node_ids, protocols = [], []
            plan = {
                "node_ids": [int(n) for n in node_ids],
                "protocols": [str(p) for p in protocols],
                "config_count": preset.config_count or 1,
                "config_quota": preset.config_quota,
                "access_days": preset.access_days,
                "traffic_limit_bytes": preset.traffic_limit_bytes,
                "username": None,
            }
            # Логин, имена, квота и доступ из формы панели поверх шаблона.
            if ad_hoc:
                if ad_hoc.get("username"):
                    plan["username"] = ad_hoc["username"]
                for key in (
                    "client_base_name",
                    "config_quota",
                    "panel_login_enabled",
                    "password",
                    "traffic_limit_bytes",
                ):
                    if key in ad_hoc and ad_hoc[key] is not None:
                        plan[key] = ad_hoc[key]
                if ad_hoc.get("access_until") is not None:
                    plan["access_until"] = ad_hoc["access_until"]
                    plan["access_days"] = None
            return plan
        if not ad_hoc:
            raise ValueError("Укажите preset_id или параметры плана")
        node_ids = list(ad_hoc.get("node_ids") or [])
        protocols = list(ad_hoc.get("protocols") or [])
        return {
            "node_ids": [int(n) for n in node_ids],
            "protocols": [str(p) for p in protocols],
            "config_count": int(ad_hoc.get("config_count") or 1),
            "access_until": ad_hoc.get("access_until"),
            "traffic_limit_bytes": ad_hoc.get("traffic_limit_bytes"),
            "username": ad_hoc.get("username"),
            "client_base_name": ad_hoc.get("client_base_name"),
            "config_quota": ad_hoc.get("config_quota"),
            "panel_login_enabled": ad_hoc.get("panel_login_enabled"),
            "password": ad_hoc.get("password"),
        }
    if request.request_type == REQUEST_TYPE_ADD_CONFIG:
        count = int((ad_hoc or {}).get("count") or 1)
        return {"count": count}
    if request.request_type == REQUEST_TYPE_EXTEND:
        detail = ad_hoc or {}
        if detail.get("access_until") is not None:
            return {"access_until": detail["access_until"]}
        days = int(detail.get("days") or 30)
        return {"days": days}
    raise ValueError(f"Неизвестный тип заявки: {request.request_type}")


def _create_user_for_request(
    db: Session,
    request: UserAccessRequest,
    plan: dict[str, Any],
) -> User:
    """Создать пользователя по заявке new_user с параметрами из формы одобрения."""
    requested = (plan.get("username") or "").strip()
    if requested:
        # Админ указал логин явно — молча переименовывать нельзя, пусть исправит.
        holder = _login_holder(db, requested)
        if holder is not None:
            raise _name_conflict_error(holder, label="Логин", value=requested, word="занят")
        if not (plan.get("client_base_name") or "").strip():
            holder = _base_name_holder(db, requested)
            if holder is not None:
                raise _name_conflict_error(holder, label="Имя конфигов", value=requested, word="занято")
        username = requested
    else:
        username = _propose_login(db, request.telegram_username, request.telegram_id)
        # Логин и имя конфигов — разные пространства имён: подбираем свободное в обоих.
        if not _login_is_free(db, username) or not _base_name_is_free(db, username):
            username = f"tg{request.telegram_id}"
            if not _login_is_free(db, username) or not _base_name_is_free(db, username):
                username = f"tg{request.telegram_id}_{secrets.token_hex(4)}"
    base_requested = (plan.get("client_base_name") or "").strip()
    if base_requested:
        base = assert_client_base_name_valid(base_requested)
        holder = _base_name_holder(db, base)
        if holder is not None:
            raise _name_conflict_error(holder, label="Имя конфигов", value=base, word="занято")
    else:
        base = username
    config_count = int(plan.get("config_count") or 1)
    protocols = list(plan.get("protocols") or [])
    allowed_protocols = {vt.value for vt in VpnType}
    feature = get_feature_service()
    for proto in protocols:
        if proto not in allowed_protocols:
            raise ValueError(f"Протокол «{proto}» не поддерживается")
        if not _protocol_feature_enabled(feature, proto):
            raise ValueError(f"Протокол «{proto}» отключён администратором")
    config_quota = plan.get("config_quota")
    if config_quota is not None:
        config_quota = int(config_quota)
        if 0 < config_quota < config_count:
            raise ValueError(
                f"Квота конфигов не может быть меньше числа имён в плане ({config_count})"
            )
    access_days = plan.get("access_days")
    access_until = plan.get("access_until")
    if access_until is None and access_days:
        access_until = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=int(access_days))
    traffic_limit = plan.get("traffic_limit_bytes")
    if traffic_limit is not None:
        try:
            traffic_limit = int(traffic_limit)
        except (TypeError, ValueError):
            traffic_limit = None
        if traffic_limit is not None and traffic_limit <= 0:
            traffic_limit = None
    panel_login_enabled = bool(plan.get("panel_login_enabled"))
    requested_password = plan.get("password")
    if not panel_login_enabled:
        password = requested_password or secrets.token_urlsafe(24)
    else:
        if not requested_password:
            raise ValueError("Пароль обязателен, когда вход в панель включён")
        password = requested_password
    # A generated password is strong enough, but it may contain no digits at all.
    if requested_password:
        validate_password(password, username=username)
    user = User(
        username=username,
        password_hash=get_password_hash(password),
        role=UserRole.user,
        panel_login_enabled=panel_login_enabled,
        can_create_configs=False,
        telegram_id=request.telegram_id,
        client_base_name=base,
        plan_config_indexes=json.dumps(list(range(1, config_count + 1)), ensure_ascii=False),
        desired_protocols=json.dumps(protocols, ensure_ascii=False),
        access_until=access_until,
        config_quota=config_quota,
        must_change_password=(
            password_change_required_on_admin_set(db) if panel_login_enabled else False
        ),
        provision_state="unmanaged",
        traffic_limit_bytes=traffic_limit,
        traffic_counter_reset_at=datetime.utcnow() if traffic_limit is not None else None,
    )
    db.add(user)
    db.flush()
    nodes = validate_plan_nodes(db, plan["node_ids"])
    for node in nodes:
        db.add(UserNodeAssignment(user_id=user.id, node_id=node.id))
    db.commit()
    db.refresh(user)
    return user


def _create_user_from_existing_for_request(
    db: Session,
    request: UserAccessRequest,
    plan: dict[str, Any],
    *,
    actor: User,
) -> User:
    """Одобрение заявки new_user с привязкой готовых конфигов (без выпуска новых)."""
    from app.services.config_ownership import create_user_from_existing
    from app.schemas import UserFromExistingCreate

    requested = (plan.get("username") or "").strip().rstrip("_") or ""
    username = requested or _propose_login(db, request.telegram_username, request.telegram_id)
    if not _login_is_free(db, username) or not _base_name_is_free(db, username):
        username = f"tg{request.telegram_id}"
        if not _login_is_free(db, username) or not _base_name_is_free(db, username):
            username = f"tg{request.telegram_id}_{secrets.token_hex(4)}"
    payload = UserFromExistingCreate(
        username=username,
        config_ids=[int(cid) for cid in plan["config_ids"]],
        config_quota=plan.get("config_quota"),
        access_until=plan.get("access_until"),
        panel_login_enabled=bool(plan.get("panel_login_enabled")),
        password=plan.get("password"),
        telegram_id=request.telegram_id,
    )
    return create_user_from_existing(db, payload=payload, actor=actor)


def _bump_config_quota(user: User, *, added: int) -> None:
    """Поднять «лимит имён» вместе с планом при одобрении доп. конфига.

    Для абонента план и квота — одна величина: если расширить только план,
    карточка показывает ``3 / 2``, а самосервис считает лимит достигнутым.
    ``None`` — общий лимит панели, ``0`` — безлимит: их не трогаем.
    """
    quota = user.config_quota
    if quota is None or quota <= 0:
        return
    user.config_quota = min(_CONFIG_QUOTA_MAX, max(quota + added, plan_name_count(user)))


def _reopen_request(db: Session, request_id: int) -> None:
    """Вернуть заявку в pending, если создать абонента по ней не удалось."""
    db.rollback()
    (
        db.query(UserAccessRequest)
        .filter(
            UserAccessRequest.id == request_id,
            UserAccessRequest.status == "approved",
        )
        .update(
            {
                UserAccessRequest.status: "pending",
                UserAccessRequest.reviewed_by_id: None,
                UserAccessRequest.reviewed_at: None,
            },
            synchronize_session=False,
        )
    )
    db.commit()


def approve_request(
    db: Session,
    *,
    request_id: int,
    admin: User,
    preset_id: int | None = None,
    ad_hoc: dict[str, Any] | None = None,
) -> UserAccessRequest | None:
    """Одобрить заявку.

    Сначала условный claim pending→approved (гонка → AlreadyDecided), затем
    побочные эффекты. Для new_user: привязка Telegram → TelegramAlreadyBound;
    после создания пользователя пишется ``request.user_id`` (нужно для
    ``maybe_send_delivery_after_task``).
    """
    request = db.get(UserAccessRequest, request_id)
    if request is None:
        return None
    if request.status != "pending":
        raise AlreadyDecided("Заявка уже обработана")

    plan: dict[str, Any] | None = None
    user: User | None = None

    # Pre-checks without mutating plan/user (so a lost race leaves no orphans).
    if request.request_type == REQUEST_TYPE_NEW_USER:
        bound = _is_bound(db, request.telegram_id)
        if bound is not None:
            raise TelegramAlreadyBound(
                admin_detail=f"Этот Telegram уже привязан к {bound.username}",
                user_id=bound.id,
                username=bound.username,
            )
        plan = _resolve_plan(db, request, preset_id=preset_id, ad_hoc=ad_hoc)
        if plan.get("config_ids"):
            pass  # готовые конфиги: узлы и протоколы не нужны
        elif not plan["node_ids"] or not plan["protocols"]:
            raise ValueError("Укажите узлы и протоколы плана")
        try:
            if not plan.get("config_ids"):
                validate_plan_nodes(db, plan["node_ids"])
        except HTTPException as exc:
            raise ValueError(exc.detail if isinstance(exc.detail, str) else "Неверные узлы плана") from exc
    elif request.request_type == REQUEST_TYPE_ADD_CONFIG:
        plan = _resolve_plan(db, request, preset_id=None, ad_hoc=ad_hoc)
        user = db.get(User, request.user_id) if request.user_id else None
        if user is None:
            raise ValueError("Пользователь заявки не найден")
    elif request.request_type == REQUEST_TYPE_EXTEND:
        plan = _resolve_plan(db, request, preset_id=None, ad_hoc=ad_hoc)
        user = db.get(User, request.user_id) if request.user_id else None
        if user is None:
            raise ValueError("Пользователь заявки не найден")

    updated = (
        db.query(UserAccessRequest)
        .filter(UserAccessRequest.id == request_id, UserAccessRequest.status == "pending")
        .update(
            {
                UserAccessRequest.status: "approved",
                UserAccessRequest.reviewed_by_id: admin.id,
                UserAccessRequest.reviewed_at: datetime.utcnow(),
            },
            synchronize_session=False,
        )
    )
    db.commit()
    if updated == 0:
        raise AlreadyDecided("Заявка уже обработана")
    db.refresh(request)

    if request.request_type == REQUEST_TYPE_NEW_USER:
        assert plan is not None
        try:
            if plan.get("config_ids"):
                user = _create_user_from_existing_for_request(
                    db, request, plan, actor=admin
                )
            else:
                user = _create_user_for_request(db, request, plan)
        except Exception:
            # Заявка уже переведена в approved — без отката она навсегда осталась бы
            # «одобренной» без абонента, а админ видел бы 500 и не смог повторить.
            logger.exception("approve request %s: user creation failed", request_id)
            _reopen_request(db, request_id)
            raise
        request.user_id = user.id
        db.add(request)
        db.commit()
        db.refresh(request)
    elif request.request_type == REQUEST_TYPE_ADD_CONFIG:
        assert user is not None and plan is not None

        added = max(1, int(plan["count"]))
        user_id = user.id
        before = (user.plan_config_indexes, user.provision_state)
        try:
            for _ in range(added):
                plan_add_index(db, user)
            _bump_config_quota(user, added=added)
            db.commit()
        except Exception as exc:
            # plan_add_index коммитит каждое имя: убираем уже добавленные и возвращаем
            # заявку в очередь, иначе она осталась бы «одобренной» без нового конфига.
            _reopen_request(db, request_id)
            db.query(User).filter(User.id == user_id).update(
                {User.plan_config_indexes: before[0], User.provision_state: before[1]},
                synchronize_session=False,
            )
            db.commit()
            if isinstance(exc, HTTPException):
                raise ValueError(
                    exc.detail if isinstance(exc.detail, str) else "Не удалось расширить план"
                ) from exc
            raise
        db.refresh(user)
    elif request.request_type == REQUEST_TYPE_EXTEND:
        assert user is not None and plan is not None
        from app.services.user_subscription import set_user_access_until

        if plan.get("access_until") is not None:
            new_until = plan["access_until"]
            if getattr(new_until, "tzinfo", None) is not None:
                new_until = new_until.astimezone(timezone.utc).replace(tzinfo=None)
        elif user.access_until is None:
            new_until = None  # "+N days" must not turn unlimited access into a limited one
        else:
            now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
            new_until = max(now_naive, user.access_until or now_naive) + timedelta(
                days=int(plan["days"])
            )
        _, cascade = set_user_access_until(db, user, new_until, actor=admin.username, commit=True)
        warning = (cascade or {}).get("warning")
        if warning:
            logger.warning("approve request %s: extend cascade warning: %s", request_id, warning)
            request.access_cascade_warning = warning

    if plan is not None and plan.get("config_ids"):
        # Конфиги уже привязаны: провижининг не нужен, сразу пишем абоненту.
        assert user is not None
        maybe_send_delivery_after_task(user_id=user.id, created_count=len(plan["config_ids"]))
    elif request.request_type in (REQUEST_TYPE_NEW_USER, REQUEST_TYPE_ADD_CONFIG):
        assert user is not None
        deliver_approved_request(db, request=request, user=user, actor=admin)
    return request


def reject_request(
    db: Session,
    *,
    request_id: int,
    admin: User,
    reason: str | None = None,
    ban: bool = False,
) -> UserAccessRequest | None:
    """Отклонить заявку. Опционально забанить telegram_id.

    Условный claim pending→rejected (как у approve) — гонка → AlreadyDecided.
    """
    request = db.get(UserAccessRequest, request_id)
    if request is None:
        return None
    if request.status != "pending":
        raise AlreadyDecided("Заявка уже обработана")

    updated = (
        db.query(UserAccessRequest)
        .filter(UserAccessRequest.id == request_id, UserAccessRequest.status == "pending")
        .update(
            {
                UserAccessRequest.status: "rejected",
                UserAccessRequest.reviewed_by_id: admin.id,
                UserAccessRequest.reviewed_at: datetime.utcnow(),
                UserAccessRequest.reject_reason: reason,
            },
            synchronize_session=False,
        )
    )
    db.commit()
    if updated == 0:
        raise AlreadyDecided("Заявка уже обработана")
    db.refresh(request)

    if ban:
        ban_row = (
            db.query(TelegramRequestBan)
            .filter(TelegramRequestBan.telegram_id == request.telegram_id)
            .first()
        )
        if ban_row is None:
            db.add(TelegramRequestBan(telegram_id=request.telegram_id, banned_by_id=admin.id, note=reason))
            db.commit()

    # Причину отказа, если админ её указал, показываем абоненту; без неё — нейтральный ответ.
    reason_text = (reason or "").strip()
    if reason_text:
        reject_text = f"❌ <b>Ваша заявка отклонена</b>\n\nПричина: {escape(reason_text)}"
    else:
        reject_text = (
            "❌ <b>Ваша заявка отклонена</b>\n\n"
            "Если это ошибка — напишите администратору."
        )
    bot_token = _bot_token(db)
    if bot_token and request.telegram_id:
        try:
            _run_async(
                send_message(bot_token, str(request.telegram_id), reject_text)
            )
        except Exception as exc:  # уведомление не ломает решение
            logger.warning("requester reject notify to %s failed: %s", request.telegram_id, exc)
    return request

# ---------------------------------------------------------------------------
# Единое решение по заявке: approve/reject + аудит + синхронизация карточек
# ---------------------------------------------------------------------------


def _decision_card_text(admin_username: str, *, approved: bool) -> str:
    from app.services import telegram_bot_i18n as i18n

    template = i18n.ADMIN_REQUEST_APPROVED if approved else i18n.ADMIN_REQUEST_REJECTED
    return template.format(admin=escape(admin_username))


def _log_decision_audit(
    db: Session,
    request: UserAccessRequest,
    *,
    admin: User,
    approved: bool,
    ban: bool,
    remote_addr: str | None,
) -> None:
    from app.config import get_settings
    from app.services.action_log import log_action

    if not get_settings().audit_log_enabled:
        return
    if approved:
        log_action(
            db,
            action="access_request_approve",
            user_id=admin.id,
            username=admin.username,
            remote_addr=remote_addr,
            details=f"request_id={request.id}, type={request.request_type}",
            target_user_id=request.user_id,
        )
    else:
        log_action(
            db,
            action="access_request_reject",
            user_id=admin.id,
            username=admin.username,
            remote_addr=remote_addr,
            details=f"request_id={request.id}, ban={ban}",
        )


async def sync_decision_cards(
    db: Session,
    request: UserAccessRequest,
    *,
    admin_username: str,
    approved: bool,
) -> None:
    """Обновить inline-карточки админов и виджет-карточки заявителя после решения."""
    try:
        await sync_admin_request_messages(
            db,
            request,
            text=_decision_card_text(admin_username, approved=approved),
        )
    except Exception:  # noqa: BLE001 — карточки админов не отменяют уже принятое решение
        logger.warning("admin card sync failed for request %s", request.id, exc_info=True)
    try:
        from app.services.telegram_widgets import refresh_access_request_cards

        await refresh_access_request_cards(request.id)
    except Exception:  # noqa: BLE001 — карточки заявителя не отменяют решение
        logger.warning("applicant card refresh failed for request %s", request.id, exc_info=True)


def _run_request_card_sync(request_id: int, text: str) -> dict[str, Any]:
    """Фоновое обновление inline-карточек заявки: своя сессия, свой event loop."""
    db = SessionLocal()
    try:
        request = db.get(UserAccessRequest, request_id)
        if request is None:
            return {"skipped": "request_not_found"}
        telegram_api.run_with_local_bot_api_client(
            sync_admin_request_messages(db, request, text=text)
        )
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001 — сбой Telegram не отменяет решение
        logger.warning("telegram request cards sync failed: %s", exc)
        return {"error": str(exc)}
    finally:
        db.close()


def _schedule_decision_cards_sync(
    request: UserAccessRequest, *, admin_username: str, approved: bool
) -> None:
    """Запланировать синхронизацию карточек из синхронного контекста (web/hub)."""
    text = _decision_card_text(admin_username, approved=approved)
    request_id = request.id
    try:
        from app.services.background_tasks import background_task_service

        background_task_service.enqueue_background_task(
            "access_request_card_sync",
            lambda: _run_request_card_sync(request_id, text),
            queued_message="Обновление карточки заявки…",
        )
    except Exception as exc:  # noqa: BLE001 — карточка не должна ломать решение
        logger.warning("telegram request cards sync enqueue failed: %s", exc)
    try:
        from app.services.telegram_widgets import refresh_access_request_cards_sync

        refresh_access_request_cards_sync(request_id)
    except Exception:  # noqa: BLE001 — фоновая правка карточек не критична
        logger.warning(
            "applicant card refresh schedule failed for request %s", request_id, exc_info=True
        )


def decide_access_request(
    db: Session,
    *,
    request_id: int,
    admin: User,
    approve: bool,
    preset_id: int | None = None,
    ad_hoc: dict[str, Any] | None = None,
    reason: str | None = None,
    ban: bool = False,
    days: int | None = None,
    remote_addr: str | None = None,
    sync_cards: bool = True,
    admin_username: str | None = None,
) -> UserAccessRequest | None:
    """Единое решение по заявке для бота, hub-виджета и веб-роутера.

    Approve без явного плана сам подставляет параметры по типу заявки:
    new_user — шаблон по умолчанию, add_config — requested_count,
    extend_access — 30 дней или `days` (30/60/срок из панели).
    """
    request = db.get(UserAccessRequest, request_id)
    if request is None:
        return None
    if approve:
        if days is not None:
            ad_hoc = {"days": int(days)}
        if request.request_type == REQUEST_TYPE_NEW_USER:
            if ad_hoc is None and preset_id is None:
                preset_id = _default_preset_id(db)
                if preset_id is None:
                    raise PresetRequired("Шаблон по умолчанию не задан")
        elif request.request_type == REQUEST_TYPE_ADD_CONFIG:
            if ad_hoc is None:
                ad_hoc = {"count": max(1, int(request.requested_count or 1))}
        elif request.request_type == REQUEST_TYPE_EXTEND:
            if ad_hoc is None:
                ad_hoc = {"days": 30}
        else:
            raise ValueError(f"Неизвестный тип заявки: {request.request_type}")
        decided = approve_request(
            db, request_id=request_id, admin=admin, preset_id=preset_id, ad_hoc=ad_hoc
        )
    else:
        decided = reject_request(
            db, request_id=request_id, admin=admin, reason=reason, ban=ban
        )
    if decided is None:
        return None
    _log_decision_audit(
        db, decided, admin=admin, approved=approve, ban=ban, remote_addr=remote_addr
    )
    if sync_cards:
        _schedule_decision_cards_sync(
            decided, admin_username=admin_username or admin.username, approved=approve
        )
    return decided


async def decide_access_request_async(
    db: Session,
    *,
    request_id: int,
    admin: User,
    approve: bool,
    preset_id: int | None = None,
    ad_hoc: dict[str, Any] | None = None,
    reason: str | None = None,
    ban: bool = False,
    days: int | None = None,
    remote_addr: str | None = None,
    admin_username: str | None = None,
) -> UserAccessRequest | None:
    """То же решение для async-контекста (бот): карточки обновляются до ответа."""
    decided = decide_access_request(
        db,
        request_id=request_id,
        admin=admin,
        approve=approve,
        preset_id=preset_id,
        ad_hoc=ad_hoc,
        reason=reason,
        ban=ban,
        days=days,
        remote_addr=remote_addr,
        sync_cards=False,
        admin_username=admin_username,
    )
    if decided is None:
        return None
    await sync_decision_cards(
        db, decided, admin_username=admin_username or admin.username, approved=approve
    )
    return decided


# ---------------------------------------------------------------------------
# Task 9: Approval → delivery (D12)
# ---------------------------------------------------------------------------


def send_message_sync_or_async(token: str, chat_id: str, text: str, **kwargs: Any) -> bool:
    """Отправить сообщение в личный чат requester'а (только его telegram_id).

    ``link_preview_options`` отключён внутри ``send_message`` (E2).
    Возвращает ``True`` только при успешной доставке в Telegram API.
    """
    if not token:
        return False
    try:
        return bool(_run_async(send_message(token, chat_id, text, **kwargs)))
    except Exception as exc:  # никогда не ломает доставку
        logger.warning("delivery DM to %s failed: %s", chat_id, exc)
        return False


def _linked_reply_keyboard(db: Session, user: User) -> dict[str, Any] | None:
    """Reply-клавиатура абонента: после одобрения убирает кнопку «Запросить доступ»."""
    try:
        from app.services.telegram_bot_handlers.menu import build_linked_reply_keyboard

        return build_linked_reply_keyboard(
            is_admin=user.role == UserRole.admin,
            in_chat=user.chat_mode_since is not None,
        )
    except Exception as exc:  # клавиатура не должна ломать доставку
        logger.warning("delivery keyboard build failed for user_id=%s: %s", user.id, exc)
        return None


def _delivery_text(
    portal_url: str | None,
    traffic_limit_bytes: int | None,
    *,
    added: bool = False,
    protocols: set[str] | None = None,
) -> str:
    """Текст абоненту после одобрения; подсказка про устройства — для WG/AWG 1.5 и AWG 2.0."""
    if added:
        lines = ["✅ Дополнительный конфиг одобрен", ""]
        if portal_url:
            lines += [f"Ваша ссылка на портал: {portal_url}", ""]
        lines.append(
            "Новый конфиг уже в плане — откройте «Конфиги» в Mini App, чтобы скачать файл."
        )
    else:
        lines = ["✅ <b>Ваша заявка одобрена</b>", ""]
        if portal_url:
            lines += [f"Ваша ссылка на портал: {portal_url}", ""]
        issued = protocols or set()
        device_protocols = issued & {"wireguard", "amneziawg2"}
        if device_protocols:
            names = " / ".join(
                protocol_badge(name)
                for name in ("wireguard", "amneziawg2")
                if name in device_protocols
            )
            lines.append(
                f"Один конфиг {names} = одно устройство онлайн. "
                "Нужно ещё устройство — нажмите «Запросить ещё конфиг»."
            )
        elif "openvpn" in issued:
            where = "в портале или Mini App" if portal_url else "в Mini App"
            lines.append(f"Профиль OpenVPN — раздел «Конфиги» {where}, файл .ovpn.")
        else:
            where = "в портале или Mini App" if portal_url else "в Mini App"
            lines.append(f"Конфиги уже доступны — откройте раздел «Конфиги» {where}.")
    if traffic_limit_bytes:
        gb = traffic_limit_bytes / (1024 * 1024 * 1024)
        lines.append(f"Лимит трафика: {gb:g} ГБ.")
    return "\n".join(lines)


def deliver_approved_request(
    db: Session,
    *,
    request: UserAccessRequest,
    user: User,
    actor: User | None = None,
) -> tuple[User, Any]:
    """Оформление одобренной заявки: портал + задача provision (new_user/add_config).

    Вызывается после смены статуса в approved. Создаёт пользователя (если новый),
    issuing портал-ссылку и ставит задачу user_provision.
    """
    if request.request_type == REQUEST_TYPE_NEW_USER:
        user.can_create_configs = False
        db.add(user)
        db.commit()
        db.refresh(user)

    _ = get_or_create_user_portal_token(
        db, user_id=user.id, creator=actor if actor is not None else None
    )
    task = enqueue_user_provision(
        db,
        user_id=user.id,
        actor_username=(actor.username if actor is not None else "system"),
        confirm_deletions=False,
    )
    db.refresh(user)
    return user, task


def _portal_enabled() -> bool:
    """Портал абонента включается модулем client_portal; иначе про него не пишем."""
    try:
        from app.services.feature_guards import get_feature_service

        return get_feature_service().is_enabled("client_portal")
    except Exception:  # noqa: BLE001 — текст не должен падать из-за тоглов
        return False


def maybe_send_delivery_after_task(*, user_id: int, created_count: int) -> None:
    """После завершения задачи provision: отправить «Доступ одобрен» один раз.

    Сообщение только в личный чат requester'а; портал-ссылка не логируется.
    ``delivered_at`` ставится только после успешной отправки — иначе можно повторить.
    Если конфигов не создано / Telegram не принял — админ получает колокол.

    Сессия БД закрывается **до** отправки: релей или узел могут отвечать минутами,
    а держать соединение пула (и тем более транзакцию записи SQLite) всё это
    время нельзя — это общий ресурс всей панели.
    """
    bot_token = ""
    chat_id = ""
    text = ""
    keyboard: dict[str, Any] | None = None
    username = ""
    req_id = 0

    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        if user is None:
            return
        req = (
            db.query(UserAccessRequest)
            .filter(
                UserAccessRequest.user_id == user_id,
                UserAccessRequest.status == "approved",
                UserAccessRequest.delivered_at.is_(None),
                # Продление ничего не создаёт: без отбора по типу старая заявка на
                # продление «доставлялась» бы при любом следующем изменении плана.
                UserAccessRequest.request_type.in_((REQUEST_TYPE_NEW_USER, REQUEST_TYPE_ADD_CONFIG)),
            )
            .order_by(UserAccessRequest.id.desc())
            .first()
        )
        if req is None:
            return
        username = user.username
        req_id = int(req.id)
        if created_count <= 0:
            write_admin_panel_notification(
                db,
                event_type="access_request_delivery_failed",
                title=f"{user.username}: заявка одобрена, но конфиги не созданы",
                message="Все узлы провалились при создании конфигов",
                action_payload={"request_id": req.id, "user_id": user_id},
                level="warning",
            )
            # Абонент не должен висеть в тишине: заявку одобрили, но конфигов пока нет.
            bot_token = _get_setting(db, SETTING_BOT_TOKEN, "").strip()
            chat_id = str(user.telegram_id or "")
            db.commit()
        else:
            bot_token = _get_setting(db, SETTING_BOT_TOKEN, "").strip()
            if not bot_token or not user.telegram_id:
                write_admin_panel_notification(
                    db,
                    event_type="access_request_delivery_failed",
                    title=f"{user.username}: не удалось написать в Telegram",
                    message="Нет токена бота или у пользователя нет telegram_id",
                    action_payload={"request_id": req.id, "user_id": user_id},
                    level="warning",
                )
                db.commit()
                return
            portal_url = None
            # Модуль может быть включён, а адрес портала ещё не настроен: тогда пишем без ссылки.
            if _portal_enabled() and resolve_portal_base_url(db):
                portal_url = user_link_response(
                    db, get_or_create_user_portal_token(db, user_id=user_id)
                )["url"]
            issued_protocols = {
                str(row[0])
                for row in db.query(VpnConfig.vpn_type).filter(VpnConfig.owner_id == user_id).all()
            }
            text = _delivery_text(
                portal_url,
                user.traffic_limit_bytes,
                added=req.request_type == REQUEST_TYPE_ADD_CONFIG,
                protocols=issued_protocols,
            )
            keyboard = _linked_reply_keyboard(db, user)
            chat_id = str(user.telegram_id)
            db.commit()
    finally:
        db.close()

    if created_count <= 0:
        if bot_token and chat_id:
            send_message_sync_or_async(
                bot_token,
                chat_id,
                "✅ Ваша заявка одобрена, но конфиги пока не готовы. "
                "Администратор уже разбирается — мы напишем, когда всё будет.",
            )
        return

    if not send_message_sync_or_async(bot_token, chat_id, text, reply_markup=keyboard):
        db = SessionLocal()
        try:
            write_admin_panel_notification(
                db,
                event_type="access_request_delivery_failed",
                title=f"{username}: Telegram не принял сообщение",
                message="Проверьте, что пользователь нажал /start у бота и не заблокировал его",
                action_payload={"request_id": req_id, "user_id": user_id},
                level="warning",
            )
        finally:
            db.close()
        return

    db = SessionLocal()
    try:
        updated = (
            db.query(UserAccessRequest)
            .filter(UserAccessRequest.id == req_id, UserAccessRequest.delivered_at.is_(None))
            .update({UserAccessRequest.delivered_at: datetime.utcnow()}, synchronize_session=False)
        )
        db.commit()
        if not updated:
            # Гонка: другой воркер уже пометил — сообщение могло уйти дважды, это редкость.
            logger.info("delivery already marked for request_id=%s user_id=%s", req_id, user_id)
    finally:
        db.close()


async def sync_admin_request_messages(db: Session, req: UserAccessRequest, *, text: str) -> None:
    """Отредактировать все карточки админов (убрать клавиатуру) после решения по заявке.

    Писать в чужие чаты нельзя — только chat_id из admin_message_refs (личные чаты админов).
    """
    token = _bot_token(db)
    if not token:
        return
    refs = json.loads(req.admin_message_refs or "[]")
    for ref in refs:
        try:
            await _edit_request_card(token, ref, text, {"inline_keyboard": []})
        except Exception as exc:
            logger.warning("sync request message %s failed: %s", ref, exc)


def delete_user_write_archive(db: Session, user: User) -> None:
    """Перед удалением пользователя написать строку в telegram_user_archive."""
    if not user.telegram_id:
        return
    existing = (
        db.query(TelegramUserArchive)
        .filter(TelegramUserArchive.telegram_id == user.telegram_id)
        .order_by(TelegramUserArchive.id.desc())
        .first()
    )
    if existing is not None and existing.username == user.username:
        return
    db.add(
        TelegramUserArchive(
            telegram_id=user.telegram_id,
            username=user.username,
            created_at=user.created_at,
            deleted_at=datetime.utcnow(),
            last_access_until=user.access_until,
            last_term_days=None,
        )
    )
    db.flush()
