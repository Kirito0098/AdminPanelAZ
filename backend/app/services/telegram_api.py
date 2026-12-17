"""Async Telegram Bot API client for interactive bot replies."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import re
import threading
import weakref
from collections.abc import AsyncIterator, Coroutine
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx

logger = logging.getLogger(__name__)

_API_BASE = "https://api.telegram.org/bot{token}/{method}"
_TIMEOUT = httpx.Timeout(15.0, connect=5.0)
_TELEGRAM_API_HOST = "api.telegram.org"
_BOT_TOKEN_IN_URL_RE = re.compile(r"/bot[^/\s]+/")


def redact_bot_token(text: str) -> str:
    """Mask bot tokens that appear in Telegram API URLs inside exception text."""
    return _BOT_TOKEN_IN_URL_RE.sub("/bot<redacted>/", text or "")
ALLOWED_UPDATES = [
    "message",
    "edited_message",
    "callback_query",
    "inline_query",
    "chosen_inline_result",
    "my_chat_member",
    "widget_query",
]


def bot_api_url(token: str, method: str) -> str:
    return _API_BASE.format(token=token, method=method)

T = TypeVar("T")

_bot_api_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    weakref.WeakKeyDictionary()
)
_bot_api_clients_lock = threading.Lock()
_bot_api_client: httpx.AsyncClient | None = None
_local_bot_api_client: contextvars.ContextVar[httpx.AsyncClient | None] = contextvars.ContextVar(
    "local_bot_api_client", default=None
)
_bot_api_sync_client: httpx.Client | None = None
_bot_api_sync_client_lock = threading.Lock()


@dataclass(frozen=True)
class BotApiResult:
    ok: bool
    result: Any | None = None
    error: str | None = None


def _build_bot_api_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=_TIMEOUT)


def _close_async_client_best_effort(
    client: httpx.AsyncClient, loop: asyncio.AbstractEventLoop | None = None
) -> None:
    async def _close() -> None:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001 — закрытие тестового клиента не должно ронять вызывающего
            logger.debug("Telegram API client close failed", exc_info=True)

    if loop is not None and loop.is_running():
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.create_task(_close())
        else:
            asyncio.run_coroutine_threadsafe(_close(), loop)
        return
    try:
        asyncio.run(_close())
    except Exception:  # noqa: BLE001 — клиент мог остаться в уже закрытом event loop
        logger.debug("Telegram API client close failed", exc_info=True)


def reset_bot_api_client_for_tests() -> None:
    """Test-only seam: drop loop-bound clients for the current loop or all closed loops."""
    global _bot_api_client
    try:
        loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    with _bot_api_clients_lock:
        if loop is not None:
            client = _bot_api_clients.pop(loop, None)
            if _bot_api_client is client:
                _bot_api_client = None
            pairs = [(client, loop)] if client is not None else []
        else:
            pairs = [(client, client_loop) for client_loop, client in _bot_api_clients.items()]
            _bot_api_clients.clear()
            _bot_api_client = None
    for client, client_loop in pairs:
        _close_async_client_best_effort(client, client_loop)


@contextlib.asynccontextmanager
async def local_bot_api_client() -> AsyncIterator[httpx.AsyncClient]:
    """Short-lived Bot API client for a temporary event loop; closed before the loop ends."""
    client = _build_bot_api_client()
    token = _local_bot_api_client.set(client)
    try:
        yield client
    finally:
        _local_bot_api_client.reset(token)
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001 — ошибка закрытия временного клиента не должна ронять вызывающего
            logger.debug("Local Telegram API client close failed", exc_info=True)


def run_with_local_bot_api_client(coro: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine on a fresh event loop with its own Bot API client."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        coro.close()
        raise RuntimeError("Cannot run a new event loop inside a running event loop")

    async def _run() -> T:
        async with local_bot_api_client():
            return await coro

    return asyncio.run(_run())


def _get_bot_api_client() -> httpx.AsyncClient:
    global _bot_api_client
    local = _local_bot_api_client.get()
    if local is not None:
        return local
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError as exc:
        raise RuntimeError("Telegram Bot API async client requires a running event loop") from exc
    with _bot_api_clients_lock:
        client = _bot_api_clients.get(loop)
        if client is None:
            client = _build_bot_api_client()
            _bot_api_clients[loop] = client
            _bot_api_client = client
        return client


def _build_bot_api_sync_client() -> httpx.Client:
    return httpx.Client(timeout=_TIMEOUT)


def reset_bot_api_sync_client_for_tests() -> None:
    global _bot_api_sync_client
    with _bot_api_sync_client_lock:
        client = _bot_api_sync_client
        _bot_api_sync_client = None
    if client is None:
        return
    client.close()


def _get_bot_api_sync_client() -> httpx.Client:
    global _bot_api_sync_client
    client = _bot_api_sync_client
    if client is not None:
        return client
    with _bot_api_sync_client_lock:
        if _bot_api_sync_client is None:
            _bot_api_sync_client = _build_bot_api_sync_client()
        return _bot_api_sync_client


def format_telegram_connect_error(message: str, *, operation: str) -> str:
    """Turn low-level httpx/socket errors into actionable Russian messages."""
    msg = (message or "").strip()
    lower = msg.lower()

    if "network is unreachable" in lower or "errno 101" in lower or "[errno 101]" in lower:
        return (
            f"Не удалось {operation}: сервер панели не может достучаться до {_TELEGRAM_API_HOST} "
            "(сеть недоступна). Панель отправляет исходящий запрос к Telegram API, чтобы "
            "зарегистрировать webhook — это не связано с HTTPS вашего сайта. "
            "Проверьте интернет на сервере, маршрутизацию, исходящий фаервол и не блокирует ли "
            "хостинг Telegram. На сервере выполните: curl -4 https://api.telegram.org/. "
            f"Технически: {msg}"
        )

    if "connection refused" in lower or "errno 111" in lower or "[errno 111]" in lower:
        return (
            f"Не удалось {operation}: соединение с {_TELEGRAM_API_HOST} отклонено. "
            "Проверьте исходящий доступ сервера к интернету и правила фаервола. "
            f"Технически: {msg}"
        )

    if (
        "timed out" in lower
        or "timeout" in lower
        or "errno 110" in lower
        or "[errno 110]" in lower
    ):
        return (
            f"Не удалось {operation}: истекло время ожидания ответа от {_TELEGRAM_API_HOST}. "
            "Проверьте стабильность интернета на сервере и повторите попытку. "
            f"Технически: {msg}"
        )

    if (
        "name or service not known" in lower
        or "nodename nor servname provided" in lower
        or "getaddrinfo" in lower
        or "errno -2" in lower
        or "errno -3" in lower
    ):
        return (
            f"Не удалось {operation}: сервер не может разрешить DNS-имя {_TELEGRAM_API_HOST}. "
            "Проверьте DNS на сервере (/etc/resolv.conf) и доступность резолвера. "
            f"Технически: {msg}"
        )

    if "certificate verify failed" in lower or ("ssl" in lower and "error" in lower):
        return (
            f"Не удалось {operation}: ошибка TLS при подключении к {_TELEGRAM_API_HOST}. "
            "Проверьте системное время на сервере и корневые сертификаты CA. "
            f"Технически: {msg}"
        )

    if "https url must be provided" in lower:
        return (
            f"Не удалось {operation}: Telegram принимает webhook только по HTTPS. "
            "Укажите в настройках панели публичный адрес с https:// и доступным сертификатом. "
            f"Технически: {msg}"
        )

    if msg:
        return f"Не удалось {operation}: {msg}"

    return f"Не удалось {operation}: неизвестная ошибка соединения с Telegram API."


async def call_bot_api_result(
    bot_token: str,
    method: str,
    *,
    payload: dict[str, Any] | None = None,
    operation: str = "вызвать Telegram API",
) -> BotApiResult:
    from app.services.telegram_transport import bot_api_post

    if not bot_token:
        return BotApiResult(ok=False, error="Токен бота не задан")
    try:
        data = await bot_api_post(bot_token, method, json=payload or {})
        if not data.get("ok"):
            desc = str(data.get("description") or f"{method} failed")
            logger.warning("Telegram API %s failed: %s", method, desc)
            return BotApiResult(
                ok=False,
                error=format_telegram_connect_error(desc, operation=operation),
            )
        return BotApiResult(ok=True, result=data.get("result"))
    except Exception as exc:
        logger.warning("Telegram API %s error: %s", method, redact_bot_token(str(exc)))
        return BotApiResult(
            ok=False,
            error=format_telegram_connect_error(redact_bot_token(str(exc)), operation=operation),
        )


async def call_bot_api(
    bot_token: str,
    method: str,
    *,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    res = await call_bot_api_result(bot_token, method, payload=payload)
    return res.result if res.ok else None


async def get_webhook_info_result(bot_token: str) -> BotApiResult:
    res = await call_bot_api_result(
        bot_token,
        "getWebhookInfo",
        operation="получить статус webhook",
    )
    if not res.ok:
        return res
    info = res.result if isinstance(res.result, dict) else {}
    return BotApiResult(ok=True, result=info)


async def send_message_result(
    bot_token: str,
    chat_id: str | int,
    text: str,
    *,
    parse_mode: str = "HTML",
    reply_markup: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Отправить сообщение и вернуть объект Message из ответа Telegram (``None`` при ошибке)."""
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "link_preview_options": {"is_disabled": True},
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return await call_bot_api(bot_token, "sendMessage", payload=payload)


async def send_message(
    bot_token: str,
    chat_id: str | int,
    text: str,
    *,
    parse_mode: str = "HTML",
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    result = await send_message_result(
        bot_token, chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup
    )
    return result is not None


async def send_widget(
    bot_token: str,
    chat_id: str | int,
    *,
    html: str,
    caption: str,
    chat_data: str | None = None,
    width: int | None = None,
    height: int | None = None,
    allow_queries: bool = True,
    reply_markup: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Bot API 10.4: сообщение с интерактивным HTML-виджетом (только личка в проде)."""
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "html": html,
        "caption": caption,
        "parse_mode": "HTML",
        "allow_queries": allow_queries,
    }
    if chat_data is not None:
        payload["chat_data"] = chat_data
    if width is not None:
        payload["width"] = int(width)
    if height is not None:
        payload["height"] = int(height)
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return await call_bot_api(bot_token, "sendWidget", payload=payload)


_PERMANENT_WIDGET_ERRORS = (
    "message to edit not found",
    "message not found",
    "message_id_invalid",
    "chat not found",
    "bot was blocked by the user",
    "bot was kicked",
    "user is deactivated",
)


@dataclass(frozen=True)
class WidgetEditResult:
    """Итог правки chatData: ложь — ошибка, ``permanent`` — карточка мертва."""

    ok: bool
    permanent: bool = False

    def __bool__(self) -> bool:
        return self.ok


def is_permanent_widget_error(error: str | None) -> bool:
    """Сообщение/чат удалены или бот заблокирован — повторы бессмысленны."""
    text = (error or "").lower()
    return any(marker in text for marker in _PERMANENT_WIDGET_ERRORS)


async def edit_widget_data(
    bot_token: str,
    chat_id: str | int,
    message_id: int,
    *,
    chat_data: str,
) -> WidgetEditResult:
    """Обновить состояние виджета; ``message is not modified`` — не ошибка."""
    res = await call_bot_api_result(
        bot_token,
        "editMessageWidgetData",
        payload={"chat_id": chat_id, "message_id": message_id, "chat_data": chat_data},
        operation="обновить виджет",
    )
    if res.ok:
        return WidgetEditResult(ok=True)
    error = res.error or ""
    if "not modified" in error.lower():
        return WidgetEditResult(ok=True)
    return WidgetEditResult(ok=False, permanent=is_permanent_widget_error(error))


async def edit_message_caption(
    bot_token: str,
    chat_id: str | int,
    message_id: int,
    *,
    caption: str,
    parse_mode: str = "HTML",
) -> bool:
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "message_id": message_id,
        "caption": caption,
        "parse_mode": parse_mode,
    }
    return (await call_bot_api(bot_token, "editMessageCaption", payload=payload)) is not None


async def delete_message(bot_token: str, chat_id: str | int, message_id: int) -> bool:
    payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id}
    return (await call_bot_api(bot_token, "deleteMessage", payload=payload)) is not None


async def send_photo(
    bot_token: str,
    chat_id: str | int,
    photo: str,
    *,
    caption: str | None = None,
    parse_mode: str = "HTML",
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    """Отправить фото по Telegram file_id (байты не скачиваются панелью)."""
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "photo": photo,
        "parse_mode": parse_mode,
        "link_preview_options": {"is_disabled": True},
    }
    if caption:
        payload["caption"] = caption
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return (await call_bot_api(bot_token, "sendPhoto", payload=payload)) is not None


async def get_file(bot_token: str, file_id: str) -> dict[str, Any] | None:
    """Telegram getFile → {file_id, file_unique_id, file_size, file_path} or None."""
    return await call_bot_api(bot_token, "getFile", payload={"file_id": file_id})


MAX_FILE_BYTES = 5 * 1024 * 1024


async def download_file_bytes(bot_token: str, file_path: str) -> bytes:
    """Скачать файл из Telegram по file_path с жёстким лимитом 5 МБ."""
    from app.services.telegram_transport import download_bot_file_via_relay, relay_node_ids

    node_ids = await asyncio.to_thread(relay_node_ids)
    if node_ids:
        return await asyncio.to_thread(
            download_bot_file_via_relay, node_ids, bot_token, file_path
        )
    url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
    client = _get_bot_api_client()
    try:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            total = 0
            chunks: list[bytes] = []
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_FILE_BYTES:
                    raise ValueError("файл превышает лимит 5 МБ")
                chunks.append(chunk)
        return b"".join(chunks)
    except ValueError:
        raise
    except Exception as exc:
        raise RuntimeError(redact_bot_token(str(exc))) from None


async def edit_message_reply_markup(
    bot_token: str,
    chat_id: str | int,
    message_id: int,
    *,
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    payload: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return (await call_bot_api(bot_token, "editMessageReplyMarkup", payload=payload)) is not None


async def edit_message_text(
    bot_token: str,
    chat_id: str | int,
    message_id: int,
    text: str,
    *,
    parse_mode: str = "HTML",
    reply_markup: dict[str, Any] | None = None,
) -> bool:
    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": parse_mode,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    return (await call_bot_api(bot_token, "editMessageText", payload=payload)) is not None


async def answer_inline_query(
    bot_token: str,
    inline_query_id: str,
    results: list[dict[str, Any]],
    *,
    cache_time: int = 0,
    is_personal: bool = True,
    switch_pm_text: str | None = None,
    switch_pm_parameter: str | None = None,
) -> bool:
    payload: dict[str, Any] = {
        "inline_query_id": inline_query_id,
        "results": results,
        "cache_time": max(0, int(cache_time)),
        "is_personal": is_personal,
    }
    if switch_pm_text and switch_pm_parameter:
        payload["switch_pm_text"] = switch_pm_text
        payload["switch_pm_parameter"] = switch_pm_parameter
    return (await call_bot_api(bot_token, "answerInlineQuery", payload=payload)) is not None


async def answer_callback_query(
    bot_token: str,
    callback_query_id: str,
    *,
    text: str | None = None,
    show_alert: bool = False,
) -> bool:
    payload: dict[str, Any] = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text
        payload["show_alert"] = show_alert
    return (await call_bot_api(bot_token, "answerCallbackQuery", payload=payload)) is not None


async def answer_widget_query(
    bot_token: str,
    widget_query_id: str,
    *,
    data: str | None = None,
) -> bool:
    """Ответить на запрос виджета (обязательно в пределах 15 секунд)."""
    payload: dict[str, Any] = {"widget_query_id": widget_query_id}
    if data is not None:
        payload["data"] = data[:1024]
    return (await call_bot_api(bot_token, "answerWidgetQuery", payload=payload)) is not None


def _ok_or_error(data: dict[str, Any], method: str, operation: str) -> tuple[bool, str]:
    if data.get("ok"):
        return True, ""
    return False, format_telegram_connect_error(
        str(data.get("description") or f"{method} failed"), operation=operation
    )


async def _post_checked(bot_token: str, method: str, payload: dict[str, Any], operation: str) -> tuple[bool, str]:
    from app.services.telegram_transport import bot_api_post

    try:
        data = await bot_api_post(bot_token, method, json=payload)
    except Exception as exc:
        return False, format_telegram_connect_error(str(exc), operation=operation)
    return _ok_or_error(data, method, operation)


def _post_checked_sync(bot_token: str, method: str, payload: dict[str, Any], operation: str) -> tuple[bool, str]:
    from app.services.telegram_transport import bot_api_post_sync

    try:
        data = bot_api_post_sync(bot_token, method, json=payload)
    except Exception as exc:
        return False, format_telegram_connect_error(str(exc), operation=operation)
    return _ok_or_error(data, method, operation)


def _webhook_payload(url: str, secret_token: str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"url": url, "allowed_updates": ALLOWED_UPDATES, "drop_pending_updates": True}
    if secret_token:
        payload["secret_token"] = secret_token
    return payload




async def leave_chat(bot_token: str, chat_id: str | int) -> bool:
    return (await call_bot_api(bot_token, "leaveChat", payload={"chat_id": chat_id})) is not None


def get_me_sync(bot_token: str) -> tuple[bool, str]:
    return _post_checked_sync(bot_token, "getMe", {}, "проверить токен бота")


def delete_webhook_sync(bot_token: str) -> tuple[bool, str]:
    return _post_checked_sync(bot_token, "deleteWebhook", {"drop_pending_updates": True}, "отключить бота от панели")


def get_webhook_info_sync(bot_token: str) -> tuple[bool, dict[str, Any] | str]:
    """Return (ok, info_dict) or (False, error_message)."""
    from app.services.telegram_transport import bot_api_post_sync

    try:
        data = bot_api_post_sync(bot_token, "getWebhookInfo", json={})
    except Exception as exc:
        return False, format_telegram_connect_error(str(exc), operation="получить статус webhook")
    ok, err = _ok_or_error(data, "getWebhookInfo", "получить статус webhook")
    if not ok:
        return False, err
    result = data.get("result") if isinstance(data, dict) else None
    return True, result if isinstance(result, dict) else {}


def set_webhook_sync(bot_token: str, url: str, *, secret_token: str | None = None) -> tuple[bool, str]:
    return _post_checked_sync(
        bot_token, "setWebhook", _webhook_payload(url, secret_token), "подключить бота к панели"
    )


async def set_my_commands(
    bot_token: str,
    commands: list[dict[str, str]],
    *,
    scope: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    payload: dict[str, Any] = {"commands": commands}
    if scope is not None:
        payload["scope"] = scope
    return await _post_checked(bot_token, "setMyCommands", payload, "настроить команды бота")


def set_my_commands_sync(
    bot_token: str,
    commands: list[dict[str, str]],
    *,
    scope: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    payload: dict[str, Any] = {"commands": commands}
    if scope is not None:
        payload["scope"] = scope
    return _post_checked_sync(bot_token, "setMyCommands", payload, "настроить команды бота")


def reset_chat_menu_button_sync(bot_token: str) -> tuple[bool, str]:
    """Reset bot chat menu button to Telegram default (removes Web App launcher)."""
    return _post_checked_sync(
        bot_token, "setChatMenuButton", {"menu_button": {"type": "default"}}, "сбросить кнопку меню бота"
    )
