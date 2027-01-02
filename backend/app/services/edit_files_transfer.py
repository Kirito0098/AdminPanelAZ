"""Transfer AntiZapret config files from one node to others."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from app.services.plural import FILES, NODES, ON_NODES, plural_ru
from app.models import Node
from app.services.cidr.apply_pipeline import apply_key_for_adapter, apply_slot
from app.services.cidr.pipeline.orchestrator import resolve_deploy_targets
from app.services.file_editor import EDITABLE_FILES, ConfigFileUnsupportedError, is_kresd_custom_key, normalize_edit_file
from app.services.node_manager import is_vpn_node, get_active_node, get_adapter_for_node

logger = logging.getLogger(__name__)


def _validate_file_keys(file_keys: list[str]) -> list[str]:
    if not file_keys:
        raise ValueError("Укажите хотя бы один файл")
    unique = list(dict.fromkeys(file_keys))
    for key in unique:
        if key not in EDITABLE_FILES:
            raise ValueError(f"Неизвестный файл: {key}")
    return unique


def _resolve_source_node(db: Session, source_node_id: int | None) -> Node:
    if source_node_id is None:
        return get_active_node(db)
    node = db.query(Node).filter(Node.id == source_node_id).first()
    if not node:
        raise ValueError(f"Исходный узел {source_node_id} не найден")
    return node


def _load_file_contents(
    source_adapter,
    file_keys: list[str],
    content_overrides: dict[str, str] | None,
    *,
    skip_unsupported: bool = False,
) -> tuple[dict[str, str], list[str], list[str]]:
    contents: dict[str, str] = {}
    unsupported: list[str] = []
    unsupported_details: list[str] = []
    for key in file_keys:
        if content_overrides and key in content_overrides:
            contents[key] = content_overrides[key]
            continue
        fname = EDITABLE_FILES[key]
        try:
            contents[key] = source_adapter.read_config_file(fname)
        except ConfigFileUnsupportedError as exc:
            if not skip_unsupported:
                raise
            unsupported.append(fname)
            unsupported_details.append(str(exc.detail))
    return contents, unsupported, unsupported_details


def _error_text(exc: Exception) -> str:
    """Agent text without the link-error envelope, so the cause reaches the group status."""
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        message = detail.get("message")
        if message:
            return str(message)
    if detail is not None:
        return str(detail)
    return str(exc)


def run_edit_files_transfer(
    db: Session,
    *,
    file_keys: list[str],
    target_node_ids: list[int] | None = None,
    all_online: bool = False,
    source_node_id: int | None = None,
    run_doall: bool = False,
    content_overrides: dict[str, str] | None = None,
    skip_unsupported: bool = False,
    verify_writes: bool = False,
) -> dict[str, Any]:
    """Copy config file(s) from source node to one or more target nodes.

    ``skip_unsupported`` drops files an outdated node agent cannot read or write instead of
    failing the node (background HA heal must not fail on files the user never touched).
    """
    validated_keys = _validate_file_keys(file_keys)
    run_doall = run_doall and any(not is_kresd_custom_key(key) for key in validated_keys)
    source = _resolve_source_node(db, source_node_id)
    if verify_writes:
        content_overrides = {
            key: normalize_edit_file(key, content_overrides[key])
            for key in validated_keys if content_overrides and key in content_overrides
        }
        # A manual transfer has no pending writes. Detach the snapshot before network I/O.
        db.expunge(source)
        db.rollback()

    try:
        source_adapter = get_adapter_for_node(source)
    except Exception as exc:
        raise ValueError(f"Не удалось подключиться к исходному узлу «{source.name}»: {exc}") from exc

    try:
        contents, source_unsupported, source_unsupported_details = _load_file_contents(
            source_adapter, validated_keys, content_overrides, skip_unsupported=skip_unsupported
        )
    except ConfigFileUnsupportedError as exc:
        raise ValueError(f"Исходный узел «{source.name}»: {exc.detail}") from exc
    if source_unsupported and not contents:
        detail = source_unsupported_details[0] if source_unsupported_details else "файл не поддерживается node agent"
        raise ValueError(f"Исходный узел «{source.name}»: {detail}")
    unsupported_files: list[str] = list(source_unsupported)

    if all_online:
        nodes, skipped = resolve_deploy_targets(db, all_online=True)
    elif target_node_ids:
        nodes, skipped = resolve_deploy_targets(db, target_node_ids=target_node_ids)
    else:
        raise ValueError("Укажите целевые узлы или включите «все online»")

    if verify_writes:
        for node in nodes:
            db.expunge(node)
        db.rollback()

    per_node: list[dict[str, Any]] = list(skipped)
    nodes_success = 0
    nodes_failed = 0
    nodes_skipped = len(skipped)
    total_transferred = 0

    for node in nodes:
        if node.id == source.id:
            per_node.append(
                {
                    "node_id": node.id,
                    "node_name": node.name,
                    "status": "skipped",
                    "transferred_files": [],
                    "failed": [],
                    "error": "Совпадает с исходным узлом",
                }
            )
            nodes_skipped += 1
            continue

        if not is_vpn_node(node):
            per_node.append(
                {
                    "node_id": node.id,
                    "node_name": node.name,
                    "status": "skipped",
                    "transferred_files": [],
                    "failed": [],
                    "error": "Прокси-узел: файлы AntiZapret на него не копируются",
                }
            )
            nodes_skipped += 1
            continue

        try:
            adapter = get_adapter_for_node(node)
        except Exception as exc:
            per_node.append(
                {
                    "node_id": node.id,
                    "node_name": node.name,
                    "status": "failed",
                    "transferred_files": [],
                    "failed": [{"file": "*", "error": _error_text(exc)}],
                    "error": _error_text(exc),
                }
            )
            nodes_failed += 1
            continue

        transferred: list[str] = []
        unsupported: list[str] = []
        failed: list[dict[str, str]] = []
        for key in validated_keys:
            if key not in contents:
                continue
            fname = EDITABLE_FILES[key]
            try:
                adapter.write_config_file(fname, contents[key])
                if verify_writes:
                    try:
                        actual = adapter.read_config_file(fname)
                    except Exception as exc:  # noqa: BLE001 - запись уже состоялась, это не пропуск старым агентом
                        failed.append({"file": fname, "error": f"Не удалось подтвердить запись: {_error_text(exc)}"})
                        continue
                    if actual != contents[key].replace("\r\n", "\n").replace("\r", "\n"):
                        failed.append({"file": fname, "error": "После записи содержимое на узле отличается от исходного"})
                        continue
                transferred.append(fname)
            except ConfigFileUnsupportedError as exc:
                if skip_unsupported:
                    unsupported.append(fname)
                    if fname not in unsupported_files:
                        unsupported_files.append(fname)
                else:
                    failed.append({"file": fname, "error": str(exc.detail)})
            except Exception as exc:
                failed.append({"file": fname, "error": _error_text(exc)})

        if verify_writes and not transferred and not failed:
            per_node.append({
                "node_id": node.id, "node_name": node.name, "status": "skipped",
                "transferred_files": [], "unsupported_files": unsupported, "failed": [],
                "error": "Агент не поддерживает выбранные файлы",
            })
            nodes_skipped += 1
            continue

        if failed:
            per_node.append(
                {
                    "node_id": node.id,
                    "node_name": node.name,
                    "status": "failed",
                    "transferred_files": transferred,
                    "failed": failed,
                    "error": failed[0]["error"],
                }
            )
            nodes_failed += 1
            continue

        doall_output = None
        if run_doall:
            try:
                # Same node slot as the apply tasks: a doall here must not overlap one there.
                with apply_slot(node_key=apply_key_for_adapter(adapter)):
                    doall_output = adapter.apply_config_changes()
                from app.services.openvpn_multihome import maybe_ensure_node_openvpn_multihome

                maybe_ensure_node_openvpn_multihome(adapter, node, restart_if_unchanged=False)
            except Exception as exc:
                per_node.append(
                    {
                        "node_id": node.id,
                        "node_name": node.name,
                        "status": "failed",
                        "transferred_files": transferred,
                        "failed": [{"file": "*", "error": _error_text(exc)}],
                        "error": f"Файлы записаны, но doall.sh ошибка: {_error_text(exc)}",
                    }
                )
                nodes_failed += 1
                continue

        per_node.append(
            {
                "node_id": node.id,
                "node_name": node.name,
                "status": "success",
                "transferred_files": transferred,
                "unsupported_files": unsupported,
                "failed": [],
                "doall_output": doall_output,
            }
        )
        nodes_success += 1
        total_transferred += len(transferred)

    filenames = [EDITABLE_FILES[key] for key in validated_keys if key in contents]
    skipped_note = (
        f"; пропущены неподдерживаемые node agent: {', '.join(unsupported_files)}"
        if unsupported_files
        else ""
    )
    if nodes_success and not nodes_failed:
        message = f"Перенесено: {plural_ru(len(filenames), FILES)} на {plural_ru(nodes_success, NODES)}{skipped_note}"
    elif nodes_success:
        message = f"Частичный успех на {plural_ru(nodes_success, ON_NODES)}, ошибок: {nodes_failed}{skipped_note}"
    elif nodes_skipped and not nodes_failed:
        message = f"Нет подходящих целевых узлов (все пропущены или недоступны){skipped_note}"
    else:
        message = f"Перенос не выполнен{skipped_note}"

    return {
        "success": nodes_success > 0 and nodes_failed == 0,
        "message": message,
        "source_node_id": source.id,
        "source_node_name": source.name,
        "files": filenames,
        "file_keys": validated_keys,
        "unsupported_files": unsupported_files,
        "run_doall": run_doall,
        "nodes_success": nodes_success,
        "nodes_failed": nodes_failed,
        "nodes_skipped": nodes_skipped,
        "total_transferred": total_transferred,
        "verified": verify_writes,
        "per_node": per_node,
    }
