from __future__ import annotations

import logging
import time
from collections import defaultdict
from html import escape

from fastapi import HTTPException, status

from app.models import Node, User, VpnConfig, VpnType
from app.services.long_task_executor import run_long_task
from app.services.node_adapter import node_quick_read
from app.services.node_manager import get_adapter_for_node
from app.services.profile_download_name import enrich_profile_files
from app.services.telegram_api import send_message
from app.services.telegram_bot_handlers.base import is_admin
from app.services.telegram_bot_handlers.ui import nav_footer_keyboard, send_or_edit
from app.services.telegram_bot_data import (
    config_node_label,
    find_configs_by_name,
    list_user_configs,
    viewer_configs_query,
    node_labels,
)
from app.services.telegram_bot_handlers.base import BotContext, inline_button, inline_keyboard, unlinked_message
from app.services.telegram_config_send import send_config_for_user
from app.services.profile_files import profile_files_batch_key
from app.services.telegram_profile_ui import (
    GROUP_META,
    PROTOCOL_BUTTON_TAG,
    ProfileFileGroup,
    build_profile_file_groups,
    classify_config_profile_groups,
    file_button_label,
    find_group,
    file_preview_line,
    format_config_protocol_badge_for_filter,
)
from app.services import telegram_bot_i18n as i18n
from app.services.vpn_install_instructions import InstallPlatform
from app.services.vpn_profile_visibility import (
    EMPTY_CATALOG_MESSAGE,
    EMPTY_CATALOG_MESSAGE_USER,
    filter_profile_files,
    resolve_effective_visible_vpn_profiles,
)

logger = logging.getLogger(__name__)
_PAGE_SIZE = 12
_COLUMNS = 2
_NAME_MAX_LEN = 20
# Листание страниц и фильтры не должны каждый раз опрашивать все узлы: список файлов
# узла живёт полминуты. Ошибки не запоминаются.
_FILES_CACHE_TTL_SECONDS = 30.0
_files_cache: dict[tuple[int, str], tuple[float, list[dict[str, str]]]] = {}
_VALID_FILTERS = frozenset({"all", "ovpn", "wg_awg", "awg2"})
# Старые callback-данные: wg и awg схлопываются в общий WG/AWG 1.5.
_LEGACY_FILTERS = {"wg": "wg_awg", "awg": "wg_awg"}
_FILTER_LABELS = {
    "all": i18n.CONFIGS_FILTER_ALL,
    "ovpn": i18n.CONFIGS_FILTER_OVPN,
    "wg_awg": i18n.CONFIGS_FILTER_WG_AWG,
    "awg2": i18n.CONFIGS_FILTER_AWG2,
}


def _coerce_filter_key(value: str | None) -> str:
    key = (value or "all").strip().lower()
    key = _LEGACY_FILTERS.get(key, key)
    return key if key in _VALID_FILTERS else "all"


def parse_configs_callback(data: str) -> tuple[int, str, int]:
    parts = data.split(":")
    page = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    filter_key = _coerce_filter_key(parts[2] if len(parts) > 2 else None)
    node_id = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    return page, filter_key, node_id


def parse_config_callback(data: str) -> tuple[int, str]:
    parts = data.split(":")
    config_id = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    filter_key = _coerce_filter_key(parts[2] if len(parts) > 2 else None)
    return config_id, filter_key


def _normalize_filter_key(filter_key: str | None) -> str:
    return _coerce_filter_key(filter_key)


def _cfg_callback(config_id: int, filter_key: str = "all") -> str:
    filter_key = _normalize_filter_key(filter_key)
    if filter_key == "all":
        return f"cfg:{config_id}"
    return f"cfg:{config_id}:{filter_key}"


def _configs_list_callback(page: int, filter_key: str, node_id: int = 0) -> str:
    return f"configs:{page}:{_normalize_filter_key(filter_key)}:{max(0, node_id)}"


def _node_adapter(db, node_id: int):
    """Адаптер узла конфига; ``None``, если узел удалён или недоступен."""
    node = db.get(Node, node_id)
    if node is None:
        return None
    try:
        return get_adapter_for_node(node)
    except Exception:  # noqa: BLE001 — узел без ключа/прокси не должен ронять список
        logger.debug("bot configs: node adapter unavailable node=%s", node_id, exc_info=True)
        return None


def _node_label(db, config: VpnConfig) -> str:
    return config_node_label(db, config)


class _ConfigNodeError(Exception):
    pass


def _node_unavailable_text(ctx: BotContext) -> str:
    return i18n.CONFIG_NODE_UNAVAILABLE if is_admin(ctx.user) else i18n.CONFIG_NODE_UNAVAILABLE_USER


def _cached_files(node_id: int, clients: list[tuple[str, VpnType]]) -> dict[str, list[dict[str, str]]] | None:
    """Свежие файлы всех клиентов узла; ``None``, если хотя бы одного нет в кэше."""
    now = time.monotonic()
    found: dict[str, list[dict[str, str]]] = {}
    for client_name, vpn_type in clients:
        key = profile_files_batch_key(client_name, vpn_type)
        entry = _files_cache.get((node_id, key))
        if entry is None or entry[0] <= now:
            return None
        found[key] = entry[1]
    return found


def _remember_files(node_id: int, files_by_key: dict[str, list[dict[str, str]]]) -> None:
    now = time.monotonic()
    for key in [key for key, entry in list(_files_cache.items()) if entry[0] <= now]:
        _files_cache.pop(key, None)
    for key, files in files_by_key.items():
        _files_cache[(node_id, key)] = (now + _FILES_CACHE_TTL_SECONDS, files)


@node_quick_read()
def _load_config_protocol_map(ctx: BotContext, configs: list[VpnConfig]) -> dict[int, frozenset[str]]:
    """Группы файлов по id конфига. Конфигов с недоступных узлов в ответе нет."""
    if not configs:
        return {}

    policy = resolve_effective_visible_vpn_profiles(ctx.db, ctx.user)
    by_node: dict[int, list[tuple[int, str, VpnType]]] = defaultdict(list)
    for config in configs:
        by_node[config.node_id].append((config.id, config.client_name, config.vpn_type))
    cached = {
        node_id: _cached_files(node_id, [(name, vpn_type) for _id, name, vpn_type in node_configs])
        for node_id, node_configs in by_node.items()
    }
    adapters = {
        node_id: _node_adapter(ctx.db, node_id) for node_id in by_node if cached[node_id] is None
    }
    # Конвенция проекта: ни одного запроса к узлу при открытой read-транзакции SQLite.
    ctx.db.commit()

    protocol_map: dict[int, frozenset[str]] = {}
    for node_id, node_configs in by_node.items():
        known = cached[node_id]
        if known is not None:
            for config_id, client_name, vpn_type in node_configs:
                files = known[profile_files_batch_key(client_name, vpn_type)]
                protocol_map[config_id] = classify_config_profile_groups(
                    filter_profile_files(files, policy), vpn_type
                )
            continue
        adapter = adapters[node_id]
        if adapter is None:
            continue
        clients = [(name, vpn_type) for _config_id, name, vpn_type in node_configs]
        batch_available = True
        try:
            files_by_key: dict[str, list[dict[str, str]]] = adapter.get_profile_files_batch(clients)
        except HTTPException as exc:
            # 404 — на узле старый агент без /profiles/files/batch: фолбэк по каждому конфигу
            # остаётся. Любая другая ошибка (таймаут, связь, auth) — узел недоступен.
            batch_available = exc.status_code == status.HTTP_404_NOT_FOUND
            logger.debug(
                "bot configs: profile files batch failed node=%s status=%s",
                node_id,
                exc.status_code,
                exc_info=True,
            )
            files_by_key = {}
        except Exception:  # noqa: BLE001 — недоступный узел не должен ронять список конфигов
            logger.debug("bot configs: profile files batch failed node=%s", node_id, exc_info=True)
            batch_available = False
            files_by_key = {}

        if not batch_available:
            # Узел недоступен: не повторяем сетевой таймаут на каждом конфиге.
            continue
        fetched: dict[str, list[dict[str, str]]] = {}
        for config_id, client_name, vpn_type in node_configs:
            key = profile_files_batch_key(client_name, vpn_type)
            files = files_by_key.get(key)
            if files is None:
                try:
                    files = adapter.get_profile_files(client_name, vpn_type)
                except Exception:  # noqa: BLE001 — один конфиг без файлов не валит список
                    logger.debug(
                        "bot configs: profile files failed node=%s client=%s",
                        node_id,
                        client_name,
                        exc_info=True,
                    )
                    protocol_map[config_id] = frozenset()
                    continue
            fetched[key] = files or []
            filtered = filter_profile_files(files or [], policy)
            protocol_map[config_id] = classify_config_profile_groups(filtered, vpn_type)
        _remember_files(node_id, fetched)
    return protocol_map


def _short_name(name: str, *, max_len: int = _NAME_MAX_LEN) -> str:
    if len(name) <= max_len:
        return name
    return name[: max_len - 1] + "…"


def _config_button_label(
    config: VpnConfig,
    groups: frozenset[str],
    *,
    filter_key: str = "all",
) -> str:
    emoji, tag = format_config_protocol_badge_for_filter(groups, _normalize_filter_key(filter_key))
    return f"{emoji}{tag} {_short_name(config.client_name)}"


def _count_by_protocol(
    configs: list[VpnConfig], protocol_map: dict[int, frozenset[str]]
) -> dict[str, int]:
    counts = {"ovpn": 0, "wg_awg": 0, "awg2": 0}
    for config in configs:
        groups = protocol_map.get(config.id, frozenset())
        key = next((item for item in ("ovpn", "wg_awg", "awg2") if item in groups), None)
        if key is not None:
            counts[key] += 1
    return counts


def _configs_with_files(
    configs: list[VpnConfig],
    protocol_map: dict[int, frozenset[str]],
) -> list[VpnConfig]:
    return [config for config in configs if protocol_map.get(config.id, frozenset())]


def _filter_configs(
    configs: list[VpnConfig],
    filter_key: str,
    protocol_map: dict[int, frozenset[str]],
) -> list[VpnConfig]:
    if filter_key == "all":
        return configs
    return [config for config in configs if filter_key in protocol_map.get(config.id, frozenset())]


def _chunk_buttons(buttons: list[dict], columns: int = _COLUMNS) -> list[list[dict]]:
    rows: list[list[dict]] = []
    for index in range(0, len(buttons), columns):
        rows.append(buttons[index : index + columns])
    return rows


def _build_filter_rows(counts: dict[str, int], current: str, *, node_id: int = 0) -> list[list[dict]]:
    active_types = [key for key in ("ovpn", "wg_awg", "awg2") if counts.get(key, 0) > 0]
    if len(active_types) < 2:
        return []

    buttons: list[dict] = []
    if current == "all":
        buttons.append(
            inline_button("✓ 📁 Все", callback_data=_configs_list_callback(0, "all", node_id))
        )
    else:
        buttons.append(inline_button("📁 Все", callback_data=_configs_list_callback(0, "all", node_id)))

    for key in active_types:
        emoji, _title = GROUP_META[key]
        tag = PROTOCOL_BUTTON_TAG.get(key, key.upper())
        count = counts[key]
        label = f"✓ {emoji}{tag} {count}" if current == key else f"{emoji}{tag} {count}"
        buttons.append(inline_button(label, callback_data=_configs_list_callback(0, key, node_id)))
    return _chunk_buttons(buttons, columns=3)


def _build_node_rows(
    configs: list[VpnConfig],
    labels: dict[int, str],
    *,
    readable_node_ids: set[int] | None = None,
    current_node_id: int = 0,
    filter_key: str = "all",
) -> list[list[dict]]:
    """Переключатель узлов: показываем, только если конфиги есть на нескольких.

    Узлы, у которых в базе конфиги есть, а файлов профилей нет (не пересозданы,
    узел без связи), помечаются ⚠️ — иначе они молча исчезали из списка.
    """
    node_ids = sorted({config.node_id for config in configs}, key=lambda value: labels.get(value, ""))
    if len(node_ids) < 2:
        return []

    counts: dict[int, int] = defaultdict(int)
    for config in configs:
        counts[config.node_id] += 1
    readable = readable_node_ids if readable_node_ids is not None else set(node_ids)

    buttons: list[dict] = [
        inline_button(
            "✓ 🌍 Все узлы" if current_node_id == 0 else "🌍 Все узлы",
            callback_data=_configs_list_callback(0, filter_key, 0),
        )
    ]
    for node_id in node_ids:
        title = _short_name(labels.get(node_id, str(node_id)), max_len=14)
        mark = "" if node_id in readable else "⚠️ "
        label = f"{mark}{title} ({counts[node_id]})"
        if current_node_id == node_id:
            label = f"✓ {label}"
        buttons.append(inline_button(label, callback_data=_configs_list_callback(0, filter_key, node_id)))
    return _chunk_buttons(buttons, columns=2)


def _configs_preview(
    chunk: list[VpnConfig],
    start_index: int,
    protocol_map: dict[int, frozenset[str]],
    *,
    filter_key: str = "all",
    labels: dict[int, str] | None = None,
) -> str:
    labels = labels or {}
    lines = []
    for offset, config in enumerate(chunk):
        groups = protocol_map.get(config.id, frozenset())
        emoji, tag = format_config_protocol_badge_for_filter(groups, filter_key)
        node_suffix = f" · {escape(labels[config.node_id])}" if len(labels) > 1 else ""
        lines.append(
            f"{start_index + offset + 1}. {emoji}{tag} <code>{escape(config.client_name)}</code>{node_suffix}"
        )
    return "\n".join(lines)


def _configs_keyboard(
    configs: list[VpnConfig],
    *,
    page: int,
    filter_key: str,
    protocol_map: dict[int, frozenset[str]],
    node_labels: dict[int, str] | None = None,
    node_id: int = 0,
    all_configs: list[VpnConfig] | None = None,
) -> dict:
    filter_key = _normalize_filter_key(filter_key)
    labels = node_labels or {}
    scoped = [config for config in configs if node_id in (0, config.node_id)]
    filtered = _filter_configs(scoped, filter_key, protocol_map)
    counts = _count_by_protocol(scoped, protocol_map)
    total_pages = max(1, (len(filtered) + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * _PAGE_SIZE
    chunk = filtered[start : start + _PAGE_SIZE]

    rows: list[list[dict]] = []
    rows.extend(
        _build_node_rows(
            all_configs if all_configs is not None else configs,
            labels,
            readable_node_ids={config.node_id for config in configs},
            current_node_id=node_id,
            filter_key=filter_key,
        )
    )
    rows.extend(_build_filter_rows(counts, filter_key, node_id=node_id))

    config_buttons = [
        inline_button(
            _config_button_label(
                config,
                protocol_map.get(config.id, frozenset()),
                filter_key=filter_key,
            ),
            callback_data=_cfg_callback(config.id, filter_key),
        )
        for config in chunk
    ]
    rows.extend(_chunk_buttons(config_buttons))

    if total_pages > 1:
        nav: list[dict] = []
        if page > 0:
            nav.append(inline_button("◀️", callback_data=_configs_list_callback(page - 1, filter_key, node_id)))
        nav.append(
            inline_button(f"· {page + 1}/{total_pages} ·", callback_data=_configs_list_callback(page, filter_key, node_id))
        )
        if start + _PAGE_SIZE < len(filtered):
            nav.append(inline_button("▶️", callback_data=_configs_list_callback(page + 1, filter_key, node_id)))
        rows.append(nav)

    return nav_footer_keyboard(refresh=_configs_list_callback(page, filter_key, node_id), extra_rows=rows)


def _back_to_configs_row(filter_key: str = "all") -> list:
    return [inline_button(i18n.BTN_ALL_CONFIGS, callback_data=_configs_list_callback(0, filter_key))]


def _narrow_profile_groups(groups: list[ProfileFileGroup], filter_key: str) -> list[ProfileFileGroup]:
    filter_key = _normalize_filter_key(filter_key)
    if filter_key in ("ovpn", "wg_awg", "awg2"):
        matched = [group for group in groups if group.key == filter_key]
        if matched:
            return matched
    return groups


def _config_root_keyboard(
    config_id: int,
    groups: list[ProfileFileGroup],
    *,
    filter_key: str = "all",
) -> dict:
    rows: list[list] = []
    for group in groups:
        count = len(group.files)
        label = f"{group.emoji} {group.title} ({count})"
        rows.append([inline_button(label, callback_data=f"cfgg:{config_id}:{group.key}:{_normalize_filter_key(filter_key)}")])
    rows.append(_back_to_configs_row(filter_key))
    rows.append([inline_button(i18n.BTN_MENU_HOME, callback_data="nav:home")])
    return inline_keyboard(rows)


def _config_group_keyboard(
    config_id: int,
    group: ProfileFileGroup,
    *,
    filter_key: str = "all",
    show_protocols: bool = True,
) -> dict:
    rows: list[list] = [
        [inline_button(file_button_label(entry.file, index=offset), callback_data=f"cfgf:{config_id}:{entry.index}:{_normalize_filter_key(filter_key)}")]
        for offset, entry in enumerate(group.files, start=1)
    ]
    back_row: list[dict] = []
    if show_protocols:
        back_row.append(inline_button(i18n.BTN_CONFIG_BACK, callback_data=_cfg_callback(config_id, filter_key)))
    back_row.append(inline_button(i18n.BTN_ALL_CONFIGS, callback_data=_configs_list_callback(0, filter_key)))
    rows.append(back_row)
    rows.append([inline_button(i18n.BTN_MENU_HOME, callback_data="nav:home")])
    return inline_keyboard(rows)


def _after_send_keyboard(config_id: int, *, filter_key: str = "all") -> dict:
    rows = [
        [inline_button(i18n.BTN_CONFIG_PICK_ANOTHER, callback_data=_cfg_callback(config_id, filter_key))],
        _back_to_configs_row(filter_key),
        [inline_button(i18n.BTN_MENU_HOME, callback_data="nav:home")],
    ]
    return inline_keyboard(rows)


async def _get_accessible_config(ctx: BotContext, config_id: int) -> VpnConfig | None:
    from app.services.config_access import can_view_config

    config = viewer_configs_query(ctx.db, ctx.user).filter(VpnConfig.id == config_id).first()
    if not config:
        return None
    if not can_view_config(ctx.user, config, ctx.db):
        return None
    return config


@node_quick_read()
def _fetch_profile_files(ctx: BotContext, config: VpnConfig) -> list[dict]:
    adapter = _node_adapter(ctx.db, config.node_id)
    if adapter is None:
        raise _ConfigNodeError
    client_name = config.client_name
    vpn_type = config.vpn_type
    ctx.db.commit()  # не держим read-транзакцию через HTTP к узлу
    try:
        return adapter.get_profile_files(client_name, vpn_type)
    except Exception as exc:  # noqa: BLE001 — недоступный узел превращается в понятный ответ
        logger.warning(
            "telegram configs: node profile files failed node=%s config=%s",
            config.node_id,
            config.id,
            exc_info=True,
        )
        raise _ConfigNodeError from exc


def _load_profile_groups(ctx: BotContext, config: VpnConfig) -> list[ProfileFileGroup]:
    """Файлы конфига по протоколам; ``_ConfigNodeError``, если узел не ответил."""
    raw_files = _fetch_profile_files(ctx, config)
    policy = resolve_effective_visible_vpn_profiles(ctx.db, ctx.user)
    raw_files = filter_profile_files(raw_files, policy)
    return build_profile_file_groups(config.client_name, raw_files)


async def _show_config_group_picker(
    ctx: BotContext,
    config: VpnConfig,
    group: ProfileFileGroup,
    *,
    filter_key: str = "all",
    message_id: int | None = None,
    show_protocols: bool = True,
) -> None:
    if len(group.files) == 1:
        await handle_config_file_send(
            ctx,
            config.id,
            group.files[0].index,
            filter_key=filter_key,
            message_id=message_id,
        )
        return

    preview = "\n".join(file_preview_line(offset, entry.file) for offset, entry in enumerate(group.files, start=1))
    text = i18n.CONFIG_PICK_FILE.format(
        name=escape(config.client_name),
        protocol=f"{group.emoji} <b>{group.title}</b>",
        preview=preview,
        node=escape(_node_label(ctx.db, config)),
    )
    await send_or_edit(
        ctx,
        text,
        markup=_config_group_keyboard(config.id, group, filter_key=filter_key, show_protocols=show_protocols),
        message_id=message_id,
    )


async def _show_config_picker(
    ctx: BotContext,
    config: VpnConfig,
    *,
    filter_key: str = "all",
    message_id: int | None = None,
) -> None:
    filter_key = _normalize_filter_key(filter_key)
    try:
        groups = _load_profile_groups(ctx, config)
    except _ConfigNodeError:
        await send_message(ctx.bot_token, ctx.chat_id, _node_unavailable_text(ctx))
        return
    if not groups:
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            EMPTY_CATALOG_MESSAGE if is_admin(ctx.user) else EMPTY_CATALOG_MESSAGE_USER,
        )
        return

    active_groups = _narrow_profile_groups(groups, filter_key)

    if len(active_groups) == 1:
        await _show_config_group_picker(
            ctx,
            config,
            active_groups[0],
            filter_key=filter_key,
            message_id=message_id,
            show_protocols=len(groups) > 1,
        )
        return

    text = i18n.CONFIG_PICK_PROTOCOL.format(
        name=escape(config.client_name),
        vpn_type=i18n.vpn_type_label(config.vpn_type.value),
        node=escape(_node_label(ctx.db, config)),
    )
    await send_or_edit(
        ctx,
        text,
        markup=_config_root_keyboard(config.id, active_groups, filter_key=filter_key),
        message_id=message_id,
    )


async def handle_configs(
    ctx: BotContext,
    *,
    page: int = 0,
    filter_key: str = "all",
    node_id: int = 0,
    message_id: int | None = None,
) -> None:
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return

    configs = list_user_configs(ctx.db, ctx.user)
    if not configs:
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            i18n.CONFIGS_NONE if is_admin(ctx.user) else i18n.CONFIGS_NONE_USER,
            reply_markup=nav_footer_keyboard(refresh=_configs_list_callback(0, filter_key, node_id)),
        )
        return

    protocol_map = _load_config_protocol_map(ctx, configs)
    configs_with_files = _configs_with_files(configs, protocol_map)
    labels = node_labels(ctx.db, {config.node_id for config in configs})
    if node_id and node_id not in labels:
        node_id = 0
    unavailable = {config.node_id for config in configs if config.id not in protocol_map}
    if node_id in unavailable or (not configs_with_files and unavailable):
        await send_message(ctx.bot_token, ctx.chat_id, _node_unavailable_text(ctx))
        return
    if node_id and not any(config.node_id == node_id for config in configs_with_files):
        if is_admin(ctx.user):
            text = i18n.CONFIGS_NODE_NO_FILES.format(
                node=escape(labels.get(node_id, str(node_id)))
            )
        else:
            text = i18n.CONFIGS_NODE_NO_FILES_USER
        await send_message(ctx.bot_token, ctx.chat_id, text)
        return
    if not configs_with_files:
        await send_message(
            ctx.bot_token,
            ctx.chat_id,
            EMPTY_CATALOG_MESSAGE if is_admin(ctx.user) else EMPTY_CATALOG_MESSAGE_USER,
        )
        return

    filter_key = _normalize_filter_key(filter_key)
    scoped = [config for config in configs_with_files if node_id in (0, config.node_id)]
    filtered = _filter_configs(scoped, filter_key, protocol_map)

    total_pages = max(1, (len(filtered) + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * _PAGE_SIZE
    chunk = filtered[start : start + _PAGE_SIZE]

    counts = _count_by_protocol(scoped, protocol_map)
    active_types = sum(1 for key in ("ovpn", "wg_awg", "awg2") if counts.get(key, 0) > 0)
    hint = ""
    if counts.get("wg_awg", 0) > 0 and counts.get("awg2", 0) > 0:
        hint = i18n.CONFIGS_FILTER_HINT_WG_AWG
    elif active_types > 1 and filter_key == "all" and len(configs_with_files) > _PAGE_SIZE:
        hint = i18n.CONFIGS_FILTER_HINT

    preview = (
        _configs_preview(chunk, start, protocol_map, filter_key=filter_key, labels=labels)
        if chunk
        else i18n.CONFIGS_FILTER_EMPTY
    )
    text = i18n.CONFIGS_LIST.format(
        filter_label=_FILTER_LABELS.get(filter_key, i18n.CONFIGS_FILTER_ALL),
        page=page + 1,
        total_pages=total_pages,
        count=len(filtered),
        hint=hint,
        preview=preview,
    )
    if unavailable and not node_id:
        names = sorted(labels.get(item, str(item)) for item in unavailable)
        text += i18n.CONFIGS_NODES_SKIPPED.format(nodes=escape(", ".join(names)))
    markup = _configs_keyboard(
        configs_with_files,
        page=page,
        filter_key=filter_key,
        protocol_map=protocol_map,
        node_labels=labels,
        node_id=node_id,
        all_configs=configs,
    )
    await send_or_edit(ctx, text, markup=markup, message_id=message_id)


async def handle_config(ctx: BotContext, name: str) -> None:
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return

    matches = find_configs_by_name(ctx.db, ctx.user, name)
    if not matches:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CONFIG_NOT_FOUND.format(name=escape(name)))
        return
    if len(matches) == 1:
        await _show_config_picker(ctx, matches[0])
        return

    labels = node_labels(ctx.db, {config.node_id for config in matches})
    rows = [
        [
            inline_button(
                f"🌍 {escape(labels.get(config.node_id, str(config.node_id)))} · {config.vpn_type.value}",
                callback_data=_cfg_callback(config.id),
            )
        ]
        for config in matches
    ]
    rows.append([inline_button(i18n.BTN_MENU_HOME, callback_data="nav:home")])
    await send_or_edit(
        ctx,
        i18n.CONFIG_CHOOSE_NODE.format(name=escape(name)),
        markup=inline_keyboard(rows),
        message_id=None,
    )


async def handle_config_callback(
    ctx: BotContext,
    config_id: int,
    *,
    filter_key: str = "all",
    message_id: int | None = None,
) -> None:
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return

    config = await _get_accessible_config(ctx, config_id)
    if not config:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CONFIG_NOT_FOUND_ID)
        return

    await _show_config_picker(ctx, config, filter_key=filter_key, message_id=message_id)


async def handle_config_group_callback(
    ctx: BotContext,
    config_id: int,
    group_key: str,
    *,
    filter_key: str = "all",
    message_id: int | None = None,
) -> None:
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return

    config = await _get_accessible_config(ctx, config_id)
    if not config:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CONFIG_NOT_FOUND_ID)
        return

    try:
        raw_files = _fetch_profile_files(ctx, config)
    except _ConfigNodeError:
        await send_message(ctx.bot_token, ctx.chat_id, _node_unavailable_text(ctx))
        return
    policy = resolve_effective_visible_vpn_profiles(ctx.db, ctx.user)
    raw_files = filter_profile_files(raw_files, policy)
    groups = build_profile_file_groups(config.client_name, raw_files)
    group = find_group(groups, group_key)
    if group is None:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CONFIG_GROUP_NOT_FOUND)
        return

    await _show_config_group_picker(
        ctx,
        config,
        group,
        filter_key=filter_key,
        message_id=message_id,
        show_protocols=len(groups) > 1,
    )


async def handle_config_file_send(
    ctx: BotContext,
    config_id: int,
    file_index: int,
    *,
    filter_key: str = "all",
    install_platform: InstallPlatform | None = None,
    message_id: int | None = None,
) -> None:
    if ctx.user is None:
        await send_message(ctx.bot_token, ctx.chat_id, unlinked_message())
        return

    config = await _get_accessible_config(ctx, config_id)
    if not config:
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CONFIG_NOT_FOUND_ID)
        return

    try:
        raw_files = _fetch_profile_files(ctx, config)
    except _ConfigNodeError:
        await send_message(ctx.bot_token, ctx.chat_id, _node_unavailable_text(ctx))
        return
    client_name = config.client_name
    policy = resolve_effective_visible_vpn_profiles(ctx.db, ctx.user)
    raw_files = filter_profile_files(raw_files, policy)
    enriched = enrich_profile_files(client_name, raw_files)
    if file_index < 0 or file_index >= len(enriched):
        await send_message(ctx.bot_token, ctx.chat_id, i18n.CONFIG_FILE_NOT_FOUND)
        return

    selected = enriched[file_index]
    path = selected.get("path")
    engine = ctx.db.get_bind()
    config_id = config.id
    user_id = ctx.user.id
    bot_token = ctx.bot_token
    chat_id = ctx.chat_id
    ctx.db.commit()

    def _send_in_worker() -> tuple[int, str | None]:
        from sqlalchemy.orm import sessionmaker

        with sessionmaker(bind=engine, autoflush=False)() as worker_db:
            worker_config = worker_db.get(VpnConfig, config_id)
            worker_user = worker_db.get(User, user_id)
            if worker_config is None or worker_user is None:
                return 0, i18n.CONFIG_NOT_FOUND_ID
            return send_config_for_user(
                worker_db,
                worker_config,
                worker_user,
                bot_token=bot_token,
                path=path,
                chat_id_override=chat_id,
                run_async=False,
                files=enriched,
                install_platform=install_platform,
            )

    try:
        sent, error = await run_long_task(_send_in_worker)
    except Exception:  # noqa: BLE001 — сбой узла/отправки не должен оставлять бота без ответа
        logger.warning("telegram configs: send failed config=%s", config_id, exc_info=True)
        sent, error = 0, _node_unavailable_text(ctx)
    if error:
        if sent == 0:
            await send_message(
                ctx.bot_token,
                ctx.chat_id,
                i18n.CONFIG_SEND_FAILED.format(detail=escape(error or i18n.CONFIG_SEND_UNKNOWN)),
            )
        else:
            # Частичная доставка: сервис уже вернул честный отчёт с именами файлов.
            await send_message(ctx.bot_token, ctx.chat_id, escape(error))
        return

    await send_or_edit(
        ctx,
        i18n.CONFIG_SEND_OK_ONE.format(name=escape(config.client_name)),
        markup=_after_send_keyboard(config_id, filter_key=filter_key),
        message_id=message_id,
    )
