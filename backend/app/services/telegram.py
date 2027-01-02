import atexit
import logging
import os
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from app.services import telegram_api, telegram_transport

logger = logging.getLogger(__name__)

OUTBOUND_WORKER_NAME = "telegram-outbound"
_OUTBOUND_WORKERS = 2
_OUTBOUND_CONCURRENCY = 4
_OUTBOUND_QUEUE_MAX = 500
_BATCH_SETTLE_SECONDS = 0.05
_BATCH_MAX = 20
_RELAY_SAMPLE_TTL_SECONDS = 1.0
_BACKOFF_MIN_FAILURES = 3
_BACKOFF_MAX_SECONDS = 30.0
_MAX_DELIVERY_ATTEMPTS = 4
_RETRY_NETWORK_BASE_SECONDS = 0.5
_RETRY_MAX_SECONDS = 30.0
_TELEGRAM_MESSAGE_MAX = 4096
_SHUTDOWN_DRAIN_SECONDS = 5.0

_outbound_queue: queue.Queue = queue.Queue(maxsize=_OUTBOUND_QUEUE_MAX)
_workers_lock = threading.Lock()
_workers_started = False
_relay_sample_lock = threading.Lock()
_relay_sample: tuple[float, list[int]] | None = None
_failures_lock = threading.Lock()
_failed_batches = 0
_toggle_error_lock = threading.Lock()
_toggle_error_logged = False
_stats_lock = threading.Lock()
_overflow_drops = 0
_send_meta = threading.local()
_sleep = time.sleep
_send_pool = ThreadPoolExecutor(max_workers=_OUTBOUND_CONCURRENCY, thread_name_prefix="telegram-sender")


@dataclass(frozen=True)
class _DeliveryOutcome:
    ok: bool
    error_code: int | None = None
    retry_after: float | None = None
    retriable: bool = False
    message_id: int | None = None


def _reset_send_meta() -> None:
    _send_meta.retry_after = None
    _send_meta.message_id = None


def _take_send_meta() -> tuple[float | None, int | None]:
    retry_after = getattr(_send_meta, "retry_after", None)
    message_id = getattr(_send_meta, "message_id", None)
    _reset_send_meta()
    return retry_after, message_id


def _truncate_html_message(text: str, limit: int = _TELEGRAM_MESSAGE_MAX) -> str:
    """Keep Telegram sendMessage under the 4096-char limit without breaking HTML tags."""
    if len(text) <= limit:
        return text
    reserved = 32
    truncated = text[: max(0, limit - reserved)]
    amp = truncated.rfind("&")
    if amp != -1 and ";" not in truncated[amp:]:
        truncated = truncated[:amp]
    last_lt = truncated.rfind("<")
    last_gt = truncated.rfind(">")
    if last_lt > last_gt:
        truncated = truncated[:last_lt]
    stack: list[str] = []
    for match in re.finditer(r"<(/?)([a-zA-Z0-9]+)[^>]*>", truncated):
        tag = match.group(2)
        if match.group(1):
            if tag in stack:
                while stack and stack[-1] != tag:
                    stack.pop()
                if stack:
                    stack.pop()
        else:
            stack.append(tag)
    suffix = "…" + "".join(f"</{tag}>" for tag in reversed(stack))
    return truncated + suffix


def _extract_retry_after(body: dict[str, Any]) -> float | None:
    params = body.get("parameters")
    raw = params.get("retry_after") if isinstance(params, dict) else None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _is_retriable_message_code(code: int | None) -> bool:
    return code is None or code == 429 or 500 <= int(code) < 600


def _outbound_enabled() -> bool:
    global _toggle_error_logged
    try:
        from app.services.feature_guards import get_feature_service

        return get_feature_service().is_enabled("telegram")
    except Exception:  # noqa: BLE001 - чтение тоггла не должно ронять уведомления: считаем Telegram выключенным
        with _toggle_error_lock:
            log_it = not _toggle_error_logged
            _toggle_error_logged = True
        if log_it:
            logger.warning("Telegram feature toggle read failed, outbound disabled", exc_info=True)
        return False


def _send_message_outcome(
    bot_token: str,
    chat_id: str,
    text: str,
    *,
    node_ids: list[int] | None = None,
    single_attempt: bool = False,
) -> _DeliveryOutcome:
    safe_text = _truncate_html_message(text)
    try:
        body = telegram_transport.bot_api_post_sync(
            bot_token,
            "sendMessage",
            json={
                "chat_id": chat_id,
                "text": safe_text,
                "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True},
            },
            timeout=10,
            node_ids=node_ids,
            single_attempt=single_attempt,
        )
    except Exception as exc:  # noqa: BLE001 - сбой доставки уведомления не должен ломать вызывающего
        logger.warning("TG notify failed: %s", type(exc).__name__)
        return _DeliveryOutcome(False, None, None, retriable=True)
    if not body.get("ok"):
        logger.warning("Telegram declined notification")
        try:
            code = int(body.get("error_code") or 0)
        except (TypeError, ValueError):
            code = 0
        error_code = code or None
        return _DeliveryOutcome(
            False,
            error_code,
            _extract_retry_after(body),
            retriable=_is_retriable_message_code(error_code),
        )
    result = body.get("result")
    raw_message_id = result.get("message_id") if isinstance(result, dict) else None
    message_id = int(raw_message_id) if isinstance(raw_message_id, int) else None
    return _DeliveryOutcome(True, None, None, False, message_id)


def _send_message_sync(
    bot_token: str,
    chat_id: str,
    text: str,
    *,
    node_ids: list[int] | None = None,
) -> tuple[bool, int | None]:
    """Отправить сообщение: (доставлено, код ошибки Telegram)."""
    _reset_send_meta()
    outcome = _send_message_outcome(bot_token, chat_id, text, node_ids=node_ids)
    _send_meta.retry_after = outcome.retry_after
    _send_meta.message_id = outcome.message_id
    return outcome.ok, outcome.error_code


def _send_document_sync(
    bot_token: str,
    chat_id: str,
    file_path: str,
    caption: str = "",
    *,
    filename: str | None = None,
    content_type: str = "application/gzip",
    timeout_seconds: int = 120,
    node_ids: list[int] | None = None,
) -> tuple[bool, str | None]:
    upload_timeout = max(15, int(timeout_seconds or 120))
    try:
        data = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption
            data["parse_mode"] = "HTML"
        upload_name = (filename or "").strip() or (file_path or "").strip().split("/")[-1] or "backup.tar.gz"
        mime = (content_type or "application/octet-stream").strip()
        with open(file_path, "rb") as fh:
            payload = telegram_transport.bot_api_post_sync(
                bot_token,
                "sendDocument",
                data=data,
                files={"document": (upload_name, fh, mime)},
                timeout=httpx.Timeout(float(upload_timeout), connect=5.0),
                node_ids=node_ids,
            )
        if not payload.get("ok"):
            detail = str(payload.get("description") or "sendDocument failed")
            return False, telegram_api.format_telegram_connect_error(
                detail,
                operation="отправить документ",
            )
        return True, None
    except Exception as exc:  # noqa: BLE001 - ошибка доставки файла возвращается вызывающему строкой
        logger.warning(
            "TG document send failed chat_id=%s file=%s: %s",
            chat_id,
            file_path,
            telegram_api.redact_bot_token(str(exc)),
        )
        return False, telegram_api.format_telegram_connect_error(
            telegram_api.redact_bot_token(str(exc)),
            operation="отправить документ",
        )


def _send_photo_sync(
    bot_token: str,
    chat_id: str,
    file_path: str,
    caption: str = "",
    *,
    filename: str | None = None,
    timeout_seconds: int = 120,
    node_ids: list[int] | None = None,
) -> bool:
    upload_timeout = max(15, int(timeout_seconds or 120))
    try:
        data = {"chat_id": str(chat_id)}
        if caption:
            data["caption"] = caption
            data["parse_mode"] = "HTML"
        upload_name = (filename or "").strip() or (file_path or "").strip().split("/")[-1] or "report.png"
        with open(file_path, "rb") as fh:
            payload = telegram_transport.bot_api_post_sync(
                bot_token,
                "sendPhoto",
                data=data,
                files={"photo": (upload_name, fh, "image/png")},
                timeout=httpx.Timeout(float(upload_timeout), connect=5.0),
                node_ids=node_ids,
            )
        if not payload.get("ok"):
            logger.warning(
                "TG photo send failed chat_id=%s file=%s: %s",
                chat_id,
                file_path,
                payload.get("description") or "sendPhoto failed",
            )
            return False
        return True
    except Exception as exc:  # noqa: BLE001 - ошибка доставки фото возвращается вызывающему как False
        logger.warning(
            "TG photo send failed chat_id=%s file=%s: %s",
            chat_id,
            file_path,
            telegram_api.redact_bot_token(str(exc)),
        )
        return False


def _sample_relay_node_ids() -> list[int]:
    """Настройка relay читается один раз на батч; быстрый кэш разделяют оба воркера."""
    global _relay_sample
    with _relay_sample_lock:
        cached = _relay_sample
        if cached is not None and time.monotonic() - cached[0] < _RELAY_SAMPLE_TTL_SECONDS:
            return cached[1]
        node_ids = telegram_transport.relay_node_ids()
        _relay_sample = (time.monotonic(), node_ids)
        return node_ids


def reset_relay_sample_cache_for_tests() -> None:
    global _relay_sample
    with _relay_sample_lock:
        _relay_sample = None


def _deliver(job: tuple, node_ids: list[int] | None) -> _DeliveryOutcome:
    kind = job[0]
    if kind == "message_once":
        return _send_message_outcome(*job[1:4], node_ids=node_ids, single_attempt=True)
    if kind in ("message", "message_cb"):
        _, bot_token, chat_id, text = job[:4]
        _reset_send_meta()
        ok, code = _send_message_sync(bot_token, chat_id, text, node_ids=node_ids)
        retry_after, message_id = _take_send_meta()
        return _DeliveryOutcome(
            ok,
            code,
            retry_after,
            retriable=(not ok and _is_retriable_message_code(code)),
            message_id=message_id,
        )
    if kind == "document":
        (
            _,
            bot_token,
            chat_id,
            file_path,
            caption,
            filename,
            content_type,
            timeout_seconds,
            delete_after,
        ) = job
        try:
            ok = _send_document_sync(
                bot_token,
                chat_id,
                file_path,
                caption,
                filename=filename,
                content_type=content_type,
                timeout_seconds=timeout_seconds,
                node_ids=node_ids,
            )[0]
            return _DeliveryOutcome(ok)
        finally:
            if delete_after:
                try:
                    os.unlink(file_path)
                except OSError:
                    pass
    _, bot_token, chat_id, file_path, caption, filename, timeout_seconds = job
    ok = _send_photo_sync(
        bot_token,
        chat_id,
        file_path,
        caption,
        filename=filename,
        timeout_seconds=timeout_seconds,
        node_ids=node_ids,
    )
    return _DeliveryOutcome(ok)


def _deliver_with_retries(job: tuple, node_ids: list[int] | None) -> bool:
    attempt = 0
    outcome = _DeliveryOutcome(False)
    while attempt < _MAX_DELIVERY_ATTEMPTS:
        attempt += 1
        try:
            outcome = _deliver(job, node_ids)
        except Exception:  # noqa: BLE001 - один сбойный job не должен убивать воркер
            logger.warning("Telegram outbound job failed: %s", job[0], exc_info=True)
            outcome = _DeliveryOutcome(False, None, None, retriable=True)
        if job[0] == "message_once" or outcome.ok or not outcome.retriable or attempt >= _MAX_DELIVERY_ATTEMPTS:
            break
        delay = (
            outcome.retry_after
            if outcome.retry_after is not None
            else _RETRY_NETWORK_BASE_SECONDS * (2 ** (attempt - 1))
        )
        delay = max(0.0, min(float(delay), _RETRY_MAX_SECONDS))
        logger.warning(
            "Telegram outbound retry job=%s attempt=%s/%s delay=%.2fs code=%s",
            job[0],
            attempt,
            _MAX_DELIVERY_ATTEMPTS,
            delay,
            outcome.error_code,
        )
        if delay:
            _sleep(delay)
    if job[0] in ("message_cb", "message_once") and callable(job[4]):
        try:
            job[4](outcome.ok, outcome.error_code, outcome.message_id)
        except Exception:  # noqa: BLE001 - callback failure must not kill the worker
            logger.warning("Telegram outbound callback failed", exc_info=True)
    return outcome.ok


def _ensure_workers() -> None:
    global _workers_started
    if _workers_started:
        return
    with _workers_lock:
        if _workers_started:
            return
        for index in range(_OUTBOUND_WORKERS):
            threading.Thread(
                target=_worker_loop,
                name=f"{OUTBOUND_WORKER_NAME}-{index}",
                daemon=True,
            ).start()
        _workers_started = True


def _enqueue(job: tuple) -> bool:
    global _overflow_drops
    _ensure_workers()
    try:
        _outbound_queue.put_nowait(job)
        return True
    except queue.Full:
        # Очередь ограничена: лучше потерять уведомление с записью в лог, чем копить память.
        with _stats_lock:
            _overflow_drops += 1
            drops = _overflow_drops
        logger.warning(
            "Telegram outbound queue is full (max=%s, drops=%s), dropping %s",
            _OUTBOUND_QUEUE_MAX,
            drops,
            job[0],
        )
        return False


def _backoff_seconds() -> float:
    with _failures_lock:
        failed = _failed_batches
    if failed < _BACKOFF_MIN_FAILURES:
        return 0.0
    return float(min(2 ** (failed - _BACKOFF_MIN_FAILURES), _BACKOFF_MAX_SECONDS))


def _worker_loop() -> None:
    global _failed_batches
    while True:
        pause = _backoff_seconds()
        if pause:
            _sleep(pause)
        jobs = _outbound_queue
        batch = [jobs.get()]
        deadline = time.monotonic() + _BATCH_SETTLE_SECONDS
        while len(batch) < _BATCH_MAX:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(jobs.get(timeout=remaining))
            except queue.Empty:
                break
        try:
            node_ids = _sample_relay_node_ids()
        except Exception:  # noqa: BLE001 - настройка недоступна: отправим напрямую, без батчевого снимка
            logger.warning("Telegram relay settings read failed, sending per request", exc_info=True)
            node_ids = None
        futures = [_send_pool.submit(_deliver_with_retries, job, node_ids) for job in batch]
        batch_ok = False
        for job, future in zip(batch, futures):
            try:
                ok = future.result()
            except Exception:  # noqa: BLE001 - один сбойный job не должен убивать воркер
                logger.warning("Telegram outbound job failed: %s", job[0], exc_info=True)
                ok = False
            batch_ok = batch_ok or ok
            jobs.task_done()
        with _failures_lock:
            _failed_batches = 0 if batch_ok else _failed_batches + 1


def outbound_queue_stats() -> dict[str, int]:
    with _stats_lock:
        drops = _overflow_drops
    return {
        "queued": _outbound_queue.qsize(),
        "max": _OUTBOUND_QUEUE_MAX,
        "overflow_drops": drops,
    }


def flush_outbound_queue(timeout: float = _SHUTDOWN_DRAIN_SECONDS) -> bool:
    """Wait for queued outbound jobs to finish (best effort, bounded)."""
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if _outbound_queue.unfinished_tasks == 0:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))


def _drain_on_exit() -> None:
    if not _workers_started:
        return
    if not flush_outbound_queue(_SHUTDOWN_DRAIN_SECONDS):
        logger.warning(
            "Telegram outbound queue not drained on shutdown: %s pending",
            _outbound_queue.qsize(),
        )


atexit.register(_drain_on_exit)


def send_tg_message_result(
    bot_token: str, chat_id: str, text: str, *, single_attempt: bool = False
) -> tuple[bool, int | None]:
    """Отправить сообщение и вернуть результат доставки.

    403 от Telegram — пользователь заблокировал бота: сообщение не доставлено
    и повторять его не нужно.
    """
    if not _outbound_enabled():
        return False, None
    if single_attempt:
        result = _send_message_outcome(bot_token, chat_id, text, single_attempt=True)
        return result.ok, result.error_code
    return _send_message_sync(bot_token, chat_id, text)


def send_tg_message(
    bot_token: str,
    chat_id: str,
    text: str,
    *,
    run_async: bool = True,
    on_result: Callable[[bool, int | None, int | None], None] | None = None,
    single_attempt: bool = False,
) -> bool | None:
    """Фоновая (run_async=True) отправка ставится в очередь и возвращает None.

    Результата доставки у фонового варианта нет по определению: «отправлено»
    можно утверждать только при run_async=False. ``on_result`` вызывается один раз
    после финальной попытки (в воркере очереди) с (ok, error_code, message_id).
    """
    if not _outbound_enabled():
        return False
    if run_async:
        if on_result is not None:
            job: tuple = ("message_once" if single_attempt else "message_cb", bot_token, chat_id, text, on_result)
        else:
            job = ("message", bot_token, chat_id, text)
        return None if _enqueue(job) else False
    _reset_send_meta()
    ok, code = _send_message_sync(bot_token, chat_id, text)
    _, message_id = _take_send_meta()
    if on_result is not None:
        try:
            on_result(ok, code, message_id)
        except Exception:  # noqa: BLE001 - callback failure must not change delivery result
            logger.warning("Telegram send callback failed", exc_info=True)
    return ok


def send_tg_document_result(
    bot_token: str,
    chat_id: str,
    file_path: str,
    caption: str = "",
    *,
    filename: str | None = None,
    content_type: str = "application/gzip",
    run_async: bool = True,
    timeout_seconds: int = 120,
    delete_after_send: bool = False,
) -> tuple[bool, str | None]:
    """Отправить документ: (доставлено, текст ошибки).

    При run_async=True задача ставится в очередь, результат неизвестен — вернётся
    (False, None); вызывающий не должен сообщать о доставке. delete_after_send=True
    передаёт временный файл воркеру: он удалит его после попытки отправки.
    """
    if not _outbound_enabled():
        return False, None
    if run_async:
        queued = _enqueue(
            (
                "document",
                bot_token,
                chat_id,
                file_path,
                caption,
                filename,
                content_type,
                timeout_seconds,
                delete_after_send,
            )
        )
        return queued, None
    return _send_document_sync(
        bot_token,
        chat_id,
        file_path,
        caption,
        filename=filename,
        content_type=content_type,
        timeout_seconds=timeout_seconds,
    )


def send_tg_document(
    bot_token: str,
    chat_id: str,
    file_path: str,
    caption: str = "",
    *,
    filename: str | None = None,
    content_type: str = "application/gzip",
    run_async: bool = False,
    timeout_seconds: int = 120,
    delete_after_send: bool = False,
) -> bool | None:
    if not _outbound_enabled():
        return False
    if run_async:
        queued = _enqueue(
            (
                "document",
                bot_token,
                chat_id,
                file_path,
                caption,
                filename,
                content_type,
                timeout_seconds,
                delete_after_send,
            )
        )
        return None if queued else False
    ok, _ = _send_document_sync(
        bot_token,
        chat_id,
        file_path,
        caption,
        filename=filename,
        content_type=content_type,
        timeout_seconds=timeout_seconds,
    )
    return ok


def send_tg_photo(
    bot_token: str,
    chat_id: str,
    file_path: str,
    caption: str = "",
    *,
    filename: str | None = None,
    run_async: bool = False,
    timeout_seconds: int = 120,
) -> bool | None:
    if not _outbound_enabled():
        return False
    if run_async:
        return None if _enqueue(("photo", bot_token, chat_id, file_path, caption, filename, timeout_seconds)) else False
    return _send_photo_sync(
        bot_token,
        chat_id,
        file_path,
        caption,
        filename=filename,
        timeout_seconds=timeout_seconds,
    )
