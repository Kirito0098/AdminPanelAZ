"""Send VPN profile files to a Telegram chat (Mini App + interactive bot)."""

from __future__ import annotations

import logging
import os
import tempfile
from typing import Literal

from sqlalchemy.orm import Session

from app.models import Node, User, VpnConfig, VpnType
from app.services import telegram_bot_i18n as i18n
from app.services.feature_guards import get_feature_service, module_disabled_message
from app.services.node_manager import get_adapter_for_node
from app.services.profile_delivery import load_node_remote_hosts, read_profile_files_for_delivery
from app.services.profile_download_name import build_profile_download_filename
from app.services.telegram_profile_ui import file_caption
from app.services.telegram import send_tg_document_result, send_tg_message
from app.services.portal_app_links import resolve_app_url
from app.services.vpn_install_instructions import InstallPlatform, build_install_instruction_message
from app.services.vpn_profile_visibility import filter_profile_files, resolve_effective_visible_vpn_profiles

logger = logging.getLogger(__name__)

EMPTY_PROFILE_FILE_ERROR = (
    "файл профиля на сервере пустой — пересоздайте профили "
    "(Настройки → Обслуживание VPN → Пересоздать профили)"
)


def _download_name(config: VpnConfig, file_item: dict, selected_path: str) -> str:
    return file_item.get("download_filename") or build_profile_download_filename(
        config.client_name,
        protocol=file_item.get("protocol", ""),
        variant=file_item.get("variant", ""),
        path=file_item.get("path", selected_path),
    )


def send_config_files_to_chat(
    db: Session,
    config: VpnConfig,
    *,
    bot_token: str,
    chat_id: str | int,
    visible_policy: dict,
    path: str | None = None,
    send_all: bool = False,
    run_async: bool = False,
    install_platform: InstallPlatform | None = None,
    files: list[dict] | None = None,
) -> tuple[int, str | None]:
    """Send profile file(s) as Telegram documents. Returns (sent_count, error_message)."""
    if not bot_token:
        return 0, "Telegram не настроен"
    if not chat_id:
        return 0, "Chat ID не задан"

    # Файлы ищем на узле самого конфига, а не на активном: у пользователя
    # могут быть конфиги на нескольких серверах одновременно.
    node = db.get(Node, config.node_id)
    if node is None:
        return 0, "Узел конфигурации не найден"
    adapter = get_adapter_for_node(node)
    if files is None:
        files = adapter.get_profile_files(config.client_name, VpnType(config.vpn_type.value))
    files = filter_profile_files(files, visible_policy)
    if not files:
        return 0, "Файлы конфигурации не найдены"

    if path:
        targets = [item for item in files if item.get("path") == path]
        if not targets:
            return 0, "Файл конфигурации не найден"
    elif send_all and len(files) > 1:
        targets = files
    else:
        targets = [files[0]]

    hosts = load_node_remote_hosts(db, config.node_id)
    db.commit()  # сетевые вызовы к узлу и Bot API не идут при открытой транзакции
    deliverable = [item for item in targets if item.get("path")]
    try:
        # Одно чтение на выдачу: содержимое всех файлов берётся одним батчем
        # (WIREGUARD_HOST узел тоже спрашивает один раз на пачку).
        contents = read_profile_files_for_delivery(
            adapter, [str(item["path"]) for item in deliverable], hosts
        )
    except Exception as exc:
        return 0, str(exc)

    sent = 0
    failed_names: list[str] = []
    first_error: str | None = None
    last_file_item: dict | None = None
    total = len(deliverable)
    for file_item, content in zip(deliverable, contents):
        selected_path = file_item["path"]
        download_name = _download_name(config, file_item, selected_path)
        if not (content or "").strip():
            # Telegram отвечает «file must be non-empty» — понятнее сказать причину самим.
            logger.warning("empty profile file node=%s path=%s", config.node_id, selected_path)
            failed_names.append(download_name)
            first_error = first_error or EMPTY_PROFILE_FILE_ERROR
            continue

        caption = file_caption(client_name=config.client_name, file_item=file_item)

        with tempfile.NamedTemporaryFile(mode="w", suffix=".tmp", delete=False) as handle:
            handle.write(content)
            tmp = handle.name
        try:
            ok, send_error = send_tg_document_result(
                bot_token,
                str(chat_id),
                tmp,
                caption=caption,
                filename=download_name,
                run_async=run_async,
                delete_after_send=run_async,
            )
        finally:
            # В фоне файл удалит воркер после попытки отправки (delete_after_send).
            if not run_async:
                os.unlink(tmp)

        if not ok:
            detail = send_error or "Не удалось отправить файл в Telegram"
            logger.warning(
                "profile send failed node=%s path=%s error=%s",
                config.node_id,
                selected_path,
                detail,
            )
            failed_names.append(download_name)
            first_error = first_error or detail
            continue
        sent += 1
        last_file_item = file_item

    if failed_names:
        # Ничего не ушло — говорим конкретную причину первого сбоя; часть ушла —
        # честный отчёт с именами недоставленных файлов.
        if sent == 0:
            return 0, first_error
        return sent, i18n.CONFIG_SEND_PARTIAL.format(
            sent=sent, total=total, files=", ".join(failed_names)
        )

    if install_platform and last_file_item and sent > 0:
        protocol = last_file_item.get("protocol", "")
        instruction = build_install_instruction_message(
            protocol=protocol,
            platform=install_platform,
            client_name=config.client_name,
            filename=last_file_item.get("download_filename") or last_file_item.get("filename"),
            path=last_file_item.get("path"),
            app_url=resolve_app_url(db, protocol, install_platform),
        )
        if instruction:
            if run_async:
                send_tg_message(bot_token, str(chat_id), instruction, run_async=True)
            elif not send_tg_message(bot_token, str(chat_id), instruction, run_async=False):
                return sent, "Конфиг отправлен, но инструкция не доставлена"

    return sent, None


def send_config_for_user(
    db: Session,
    config: VpnConfig,
    user: User,
    *,
    bot_token: str,
    path: str | None = None,
    destination: Literal["self", "owner"] = "self",
    chat_id_override: str | int | None = None,
    send_all: bool = False,
    run_async: bool = False,
    install_platform: InstallPlatform | None = None,
    files: list[dict] | None = None,
) -> tuple[int, str | None]:
    """Resolve destination chat and send config files (personal telegram_id only)."""
    if not get_feature_service().is_enabled("qr_downloads"):
        return 0, module_disabled_message("qr_downloads")
    if chat_id_override is not None:
        chat_id = str(chat_id_override).strip()
    elif destination == "owner":
        if user.role.value != "admin":
            return 0, "Недостаточно прав"
        owner = db.query(User).filter(User.id == config.owner_id).first()
        if not owner:
            return 0, "Владелец конфига не найден"
        chat_id = (owner.telegram_id or "").strip()
        if not chat_id:
            return 0, "У пользователя не привязан Telegram"
    else:
        chat_id = (user.telegram_id or "").strip()
        if not chat_id:
            return 0, "Привяжите Telegram"

    visible_policy = resolve_effective_visible_vpn_profiles(db, user)
    sent, error = send_config_files_to_chat(
        db,
        config,
        bot_token=bot_token,
        chat_id=chat_id,
        path=path,
        send_all=send_all,
        run_async=run_async,
        install_platform=install_platform,
        visible_policy=visible_policy,
        files=files,
    )
    return sent, error
