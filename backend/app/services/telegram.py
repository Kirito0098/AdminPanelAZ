import logging
import os
import queue
import threading
import time

import httpx

from app.services import telegram_api, telegram_transport

logger = logging.getLogger(__name__)

OUTBOUND_WORKER_NAME = "telegram-outbound"
_OUTBOUND_WORKERS = 2
_OUTBOUND_QUEUE_MAX = 500
_BATCH_SETTLE_SECONDS = 0.05
_BATCH_MAX = 100
_RELAY_SAMPLE_TTL_SECONDS = 1.0
_BACKOFF_MIN_FAILURES = 3
_BACKOFF_MAX_SECONDS = 30.0

_outbound_queue: queue.Queue = queue.Queue(maxsize=_OUTBOUND_QUEUE_MAX)
_workers_lock = threading.Lock()
_workers_started = False
_relay_sample_lock = threading.Lock()
_relay_sample: tuple[float, list[int]] | None = None
_failures_lock = threading.Lock()
_failed_batches = 0
_toggle_error_lock = threading.Lock()
_toggle_error_logged = False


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


def _send_message_sync(
    bot_token: str,
    chat_id: str,
    text: str,
    *,
    node_ids: list[int] | None = None,
) -> tuple[bool, int | None]:
    """Отправить сообщение: (доставлено, код ошибки Telegram)."""
    try:
        body = telegram_transport.bot_api_post_sync(
            bot_token,
            "sendMessage",
            json={
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True},
            },
            timeout=10,
            node_ids=node_ids,
        )
    except Exception as exc:  # noqa: BLE001 - сбой доставки уведомления не должен ломать вызывающего
        from app.services.telegram_api import redact_bot_token

        logger.warning("TG notify failed chat_id=%s: %s", chat_id, redact_bot_token(str(exc)))
        return False, None
    if not body.get("ok"):
        logger.warning("TG notify failed chat_id=%s: %s", chat_id, body.get("description"))
        try:
            code = int(body.get("error_code") or 0)
        except (TypeError, ValueError):
            code = 0
        return False, code or None
    return True, None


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


def _deliver(job: tuple, node_ids: list[int] | None) -> bool:
    kind = job[0]
    if kind == "message":
        _, bot_token, chat_id, text = job
        return _send_message_sync(bot_token, chat_id, text, node_ids=node_ids)[0]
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
            return _send_document_sync(
                bot_token,
                chat_id,
                file_path,
                caption,
                filename=filename,
                content_type=content_type,
                timeout_seconds=timeout_seconds,
                node_ids=node_ids,
            )[0]
        finally:
            if delete_after:
                try:
                    os.unlink(file_path)
                except OSError:
                    pass
    _, bot_token, chat_id, file_path, caption, filename, timeout_seconds = job
    return _send_photo_sync(
        bot_token,
        chat_id,
        file_path,
        caption,
        filename=filename,
        timeout_seconds=timeout_seconds,
        node_ids=node_ids,
    )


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
    _ensure_workers()
    try:
        _outbound_queue.put_nowait(job)
        return True
    except queue.Full:
        # Очередь ограничена: лучше потерять уведомление с записью в лог, чем копить память.
        logger.warning("Telegram outbound queue is full, dropping %s", job[0])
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
            time.sleep(pause)
        batch = [_outbound_queue.get()]
        deadline = time.monotonic() + _BATCH_SETTLE_SECONDS
        while len(batch) < _BATCH_MAX:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                batch.append(_outbound_queue.get(timeout=remaining))
            except queue.Empty:
                break
        try:
            node_ids = _sample_relay_node_ids()
        except Exception:  # noqa: BLE001 - настройка недоступна: отправим напрямую, без батчевого снимка
            logger.warning("Telegram relay settings read failed, sending per request", exc_info=True)
            node_ids = None
        batch_ok = False
        for job in batch:
            try:
                ok = _deliver(job, node_ids)
            except Exception:  # noqa: BLE001 - один сбойный job не должен убивать воркер
                logger.warning("Telegram outbound job failed: %s", job[0], exc_info=True)
                ok = False
            batch_ok = batch_ok or ok
            _outbound_queue.task_done()
        with _failures_lock:
            _failed_batches = 0 if batch_ok else _failed_batches + 1


def send_tg_message_result(bot_token: str, chat_id: str, text: str) -> tuple[bool, int | None]:
    """Отправить сообщение и вернуть результат доставки.

    403 от Telegram — пользователь заблокировал бота: сообщение не доставлено
    и повторять его не нужно.
    """
    if not _outbound_enabled():
        return False, None
    return _send_message_sync(bot_token, chat_id, text)


def send_tg_message(bot_token: str, chat_id: str, text: str, *, run_async: bool = True) -> bool | None:
    """Фоновая (run_async=True) отправка ставится в очередь и возвращает None.

    Результата доставки у фонового варианта нет по определению: «отправлено»
    можно утверждать только при run_async=False.
    """
    if not _outbound_enabled():
        return False
    if run_async:
        return None if _enqueue(("message", bot_token, chat_id, text)) else False
    ok, _ = _send_message_sync(bot_token, chat_id, text)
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
