"""Карточка статуса заявки на доступ (виджет Bot API 10.4).

Виджет в проде живёт только в личке с ботом: HTML фиксируется при отправке,
меняется только ``chat_data``, которое пишет бот. Секретов в карточке нет —
только статус заявки и время отправки.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import TelegramWidget, UserAccessRequest
from app.services import telegram_bot_i18n as i18n
from app.services.telegram_bot_i18n_guest import rejection_reason
from app.services.app_setting_store import _get_setting
from app.services.telegram_api import (
    answer_widget_query,
    send_widget,
)
from app.services.telegram_widgets.common import apply_state, push_state, state_text

logger = logging.getLogger(__name__)

KIND_ACCESS_REQUEST = "access_request"

_STATUS_CAPTION = {
    "pending": i18n.WIDGET_ACCESS_PENDING,
    "approved": i18n.WIDGET_ACCESS_APPROVED,
    "rejected": i18n.WIDGET_ACCESS_REJECTED,
    "expired": "⌛ Срок заявки истёк",
    "cancelled": "Заявка отменена",
}

# Версия HTML/JS карточки: v2 знает статус expired. Уже отправленные карточки
# без маркера версии не понимают expired, поэтому для них отдаём rejected.
_CARD_VERSION = 3  # v3 supports cancellation via a separate confirmation in chat.

# HTML неизменен после отправки: тексты статусов статичны, данные — из chatData.
# Подтверждение отмены отправляется в чат, виджет не меняет статус напрямую.
ACCESS_REQUEST_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
body{margin:0;padding:10px 12px;font-size:15px}
p{margin:0}
.h{display:flex;align-items:baseline;gap:8px;margin:2px 0 8px}
.h b{font-size:17px}
.h span{color:var(--tg-theme-hint-color);font-size:12px;margin-left:auto}
.card{background:var(--tg-theme-secondary-bg-color);border-radius:10px;padding:14px;margin-bottom:8px}
.big{display:flex;align-items:center;gap:10px}
.big .ic{font-size:26px;line-height:1}
.big .tx{min-width:0}
.big .st{font-size:16px;font-weight:600;display:block;overflow:hidden;overflow-wrap:anywhere}
.big .mt{font-size:12px;color:var(--tg-theme-hint-color);display:block;margin-top:2px}
.err{color:var(--tg-theme-destructive-text-color);font-size:13px;min-height:16px;margin-top:6px}
#refresh{width:100%;padding:10px;border:0;border-radius:10px;background:var(--tg-theme-button-color);color:var(--tg-theme-button-text-color);font:inherit;font-weight:600}
button{min-height:44px}
button:active{opacity:.7}
#cancel{width:100%;margin-top:6px;border:0;border-radius:10px;font:inherit;color:var(--tg-theme-destructive-text-color);background:var(--tg-theme-secondary-bg-color)}
</style></head><body>
<div class="h"><b>Доступ к панели</b></div>
<div class="card"><div class="big">
  <span class="ic" id="ic"></span>
  <span class="tx"><span class="st" id="st"></span><span class="mt" id="mt"></span></span>
</div></div>
<button id="refresh">Обновить</button>
<button id="cancel" hidden>Отменить заявку</button>
<p class="err" id="er" role="status"></p>
<script>
(function () {
  var W = window.TelegramWidget;
  var M = {
    pending: ["⏳", "Заявка ожидает решения"],
    approved: ["✅", "Доступ выдан"],
    rejected: ["❌", "Заявка отклонена"],
    expired: ["⌛", "Заявка истекла"],
    cancelled: ["↩", "Заявка отменена"],
    unknown: ["❔", "Заявка не найдена"]
  };
  var ic = document.getElementById("ic");
  var st = document.getElementById("st");
  var mt = document.getElementById("mt");
  var er = document.getElementById("er");
  var btn = document.getElementById("refresh");
  var cancel = document.getElementById("cancel");

  function state() {
    try { return JSON.parse((W && W.chatData) || "null") || {}; } catch (e) { return {}; }
  }
  function render(data) {
    var d = data || state();
    var row = M[d.s] || M.unknown;
    ic.textContent = row[0];
    st.textContent = row[1];
    mt.textContent = (d.reason ? d.reason + " " : "") + (d.t ? "Отправлена " + d.t : "");
    cancel.hidden = !d.can_cancel || d.s !== "pending";
    if (cancel.hidden) { er.textContent = ""; }
    btn.style.display = d.s === "pending" ? "" : "none";
  }
  function ask(silent) {
    if (!W) { return; }
    W.request("r").then(function (a) {
      var d = null;
      try { d = JSON.parse(a.result || "null"); } catch (e) {}
      if (d && d.s) { render(d); }
      er.textContent = "";
    }, function (e) {
      if (silent || !e) { return; }
      if (e.code === "BUSY") { return; }
      er.textContent = e.code === "RATE_LIMITED"
        ? "Попробуйте через несколько секунд"
        : "Не удалось обновить";
    });
  }
  function askOnce() {
    try {
      if (localStorage.getItem("bg")) { return; }
      localStorage.setItem("bg", "1");
    } catch (e) {}
    ask(true);
  }

  if (W) { W.onEvent("chatDataChanged", function () { render(); }); }
  render();
  if (W) {
    if (W.ready) { W.ready(); }
    askOnce();
  }
  cancel.addEventListener("click", function () {
    if (!W || cancel.disabled) { return; }
    cancel.disabled = true;
    W.request("cancel").then(function (a) {
      cancel.disabled = false;
      var d = null;
      try { d = JSON.parse(a.result); } catch (e) {}
      er.textContent = d && d.ok ? "Подтвердите отмену в чате" : "Обновите статус заявки";
    }, function () {
      cancel.disabled = false;
      er.textContent = "Повторите попытку позже";
    });
  });
  btn.addEventListener("click", function () { ask(false); });
})();
</script>
</body></html>"""


def widgets_enabled() -> bool:
    """Фича-тоггл: гейтит только новые отправки, диспетчер работает всегда."""
    from app.services.feature_guards import get_feature_service

    try:
        return get_feature_service().is_enabled("telegram_widgets")
    except Exception:  # noqa: BLE001 — тоггл не должен ломать выдачу доступа
        logger.warning("telegram widgets: feature check failed", exc_info=True)
        return False


def _bot_token(db: Session) -> str:
    return (_get_setting(db, "telegram_bot_token") or "").strip()


def _status_of(request: UserAccessRequest | None) -> str:
    from app.services.user_access_requests import guest_request_status

    status = guest_request_status(request)
    return status if status in _STATUS_CAPTION else "unknown"


def _card_version(last_state: str | None) -> int:
    try:
        data = json.loads(last_state or "{}")
    except ValueError:
        return 1
    if isinstance(data, dict) and data.get("ver") in (2, _CARD_VERSION):
        return data["ver"]
    return 1


def _state_text(
    request: UserAccessRequest | None, *, card_version: int = _CARD_VERSION
) -> str:
    status = _status_of(request)
    if card_version < 2 and status == "expired":
        status = "rejected"
    created = getattr(request, "created_at", None) if request is not None else None
    stamp = created.strftime("%d.%m.%Y %H:%M UTC") if isinstance(created, datetime) else ""
    state = {"s": status, "t": stamp, "ver": card_version}
    if card_version >= 3 and status == "pending" and getattr(request, "request_type", None) == "new_user":
        state["can_cancel"] = True
    if card_version >= 3 and (reason := rejection_reason(request)):
        state["reason"] = reason
    return state_text(state)


def _state_text_for_row(
    request: UserAccessRequest | None, last_state: str | None
) -> str:
    return _state_text(request, card_version=_card_version(last_state))


def _caption_for(status: str) -> str:
    return f"{i18n.WIDGET_ACCESS_TITLE} — {_STATUS_CAPTION.get(status, i18n.WIDGET_ACCESS_UNKNOWN)}"


async def send_access_request_card(
    db: Session,
    *,
    bot_token: str,
    chat_id: str | int,
    request: UserAccessRequest,
    reply_markup: dict | None = None,
) -> bool:
    """Отправить карточку заявки; False — вызывающий шлёт обычный текст."""
    if not bot_token or not widgets_enabled():
        return False
    chat_data = _state_text(request)
    message = await send_widget(
        bot_token,
        chat_id,
        html=ACCESS_REQUEST_HTML,
        reply_markup=reply_markup,
        caption=_caption_for(_status_of(request)),
        chat_data=chat_data,
    )
    message_id = message.get("message_id") if isinstance(message, dict) else None
    if not message_id:
        logger.warning("telegram widgets: sendWidget failed, falling back to text")
        return False
    db.add(
        TelegramWidget(
            chat_id=str(chat_id),
            message_id=int(message_id),
            telegram_id=str(request.telegram_id),
            kind=KIND_ACCESS_REQUEST,
            ref_id=request.id,
            last_state=chat_data,
        )
    )
    try:
        db.commit()
    except Exception:  # noqa: BLE001 — карточка уже ушла, без строки просто не обновится
        logger.exception("telegram widgets: card row save failed")
        db.rollback()
    return True


async def _refresh_applicant_hub(telegram_id: str, bot_token: str) -> None:
    """Перерисовать hub-виджет заявителя: после решения меняется его роль/меню (HW-09)."""
    from app.database import SessionLocal
    from app.services.telegram_widgets import hub as hub_module

    if not telegram_id:
        return
    with SessionLocal() as db:
        rows = [
            (row.id, hub_module._current_view(row))
            for row in db.query(TelegramWidget)
            .filter(
                TelegramWidget.kind == hub_module.KIND_HUB,
                TelegramWidget.telegram_id == telegram_id,
            )
            .all()
        ]
    for row_id, view in rows:
        try:
            with SessionLocal() as db:
                row = db.get(TelegramWidget, row_id)
                if row is None:
                    continue
                await hub_module._set_view(db, row, view=view, bot_token=bot_token)
        except Exception:  # noqa: BLE001 — карточка заявителя не должна ломать решение
            logger.warning(
                "telegram widgets: applicant hub refresh failed for %s",
                telegram_id,
                exc_info=True,
            )


async def refresh_access_request_cards(request_id: int) -> None:
    """Обновить карточки конкретной заявки после approve/reject (best-effort)."""
    from app.database import SessionLocal

    with SessionLocal() as db:
        request = db.get(UserAccessRequest, request_id)
        if request is None:
            return
        bot_token = _bot_token(db)
        if not bot_token:
            return
        targets = [
            (row.id, row.chat_id, row.message_id, row.last_state or "")
            for row in db.query(TelegramWidget)
            .filter(
                TelegramWidget.kind == KIND_ACCESS_REQUEST,
                TelegramWidget.ref_id == request_id,
            )
            .all()
        ]
        applicant_telegram_id = str(request.telegram_id or "")
        caption = _caption_for(_status_of(request))
        row_states = [
            (
                row_id,
                chat_id,
                message_id,
                last_state,
                _state_text_for_row(request, last_state),
            )
            for row_id, chat_id, message_id, last_state in targets
        ]

    changed_states: list[tuple[int, str]] = []
    gone_ids: list[int] = []
    for row_id, chat_id, message_id, last_state, new_state in row_states:
        if last_state == new_state:
            continue
        result = await push_state(
            bot_token, chat_id, message_id, new_state=new_state, caption=caption
        )
        if result:
            changed_states.append((row_id, new_state))
        elif result.permanent:
            gone_ids.append(row_id)
    if changed_states or gone_ids:
        with SessionLocal() as db:
            for row_id, new_state in changed_states:
                db.query(TelegramWidget).filter(TelegramWidget.id == row_id).update(
                    {
                        TelegramWidget.last_state: new_state,
                        TelegramWidget.updated_at: datetime.utcnow(),
                    },
                    synchronize_session=False,
                )
            if gone_ids:
                db.query(TelegramWidget).filter(TelegramWidget.id.in_(gone_ids)).delete(
                    synchronize_session=False
                )
            try:
                db.commit()
            except Exception:  # noqa: BLE001 — повторная правка не критична
                logger.exception("telegram widgets: state save failed")
                db.rollback()
    await _refresh_applicant_hub(applicant_telegram_id, bot_token)


def refresh_access_request_cards_sync(request_id: int) -> None:
    """Sync-обёртка для веб-роутов: обновление идёт на bot-loop, ответ API не ждёт."""
    from app.services.telegram_bot_loop import submit_on_bot_loop

    submit_on_bot_loop(
        refresh_access_request_cards(request_id),
        label=f"widget refresh request {request_id}",
    )



async def handle_query(
    db: Session,
    row: TelegramWidget,
    query: dict,
    *,
    bot_token: str,
) -> None:
    """Тап/фон из карточки заявки. Отвечаем всегда — иначе виджет получит TIMEOUT."""
    query_id = str(query.get("id") or "")
    if not query_id:
        return

    data = str(query.get("data") or "").strip()
    request = db.get(UserAccessRequest, row.ref_id) if row.ref_id else None
    status = _status_of(request)
    if data == "cancel" and bot_token:
        from app.services.telegram_bot import _build_context
        from app.services.telegram_bot_handlers.guest import handle_guest_action

        ctx = None
        request_id = row.ref_id
        if (
            request and status == "pending" and request.request_type == "new_user"
            and str(row.chat_id) == str(row.telegram_id) == str(request.telegram_id)
        ):
            ctx = _build_context(db, chat_id=row.chat_id, telegram_user_id=str(row.telegram_id), mini_app_url="")
        ok = ctx is not None and ctx.user is None
        db.commit()
        await answer_widget_query(bot_token, query_id, data='{"ok":1}' if ok else '{"e":"forbidden"}')
        if ok:
            await handle_guest_action(ctx, "cancel_request", argument=request_id)
        return
    new_state = _state_text_for_row(request, row.last_state)
    reply = new_state if data == "r" else json.dumps({"e": "unknown"}, separators=(",", ":"))
    if bot_token:
        db.commit()  # ответ в Telegram не ждёт закрытия SQLite-транзакции
        await answer_widget_query(bot_token, query_id, data=reply)
    if data != "r" or not bot_token:
        return
    await apply_state(
        db, row, bot_token=bot_token, new_state=new_state, caption=_caption_for(status)
    )
