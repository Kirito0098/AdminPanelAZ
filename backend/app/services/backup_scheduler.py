"""Scheduled auto-backup and runtime backup cleanup workers."""

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path

from app.database import SessionLocal
from app.models import Node
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.admin_notify import admin_notify_service
from app.services.backup_manager import BackupManager
from app.services.backup_nodes import backup_source_node, describe_node, nodes_left_out
from app.services.backup_server_files import default_server_file_paths
from app.services.backup_telegram_privacy import TelegramBackupRefused, telegram_backup_payload
from app.services.cidr.pipeline.file_pipeline import _prune_runtime_backups
from app.services.feature_guards import get_feature_service
from app.services.feature_toggles import FeatureToggleService
from app.services.node_manager import get_adapter_for_node
from app.services.telegram import send_tg_document
from app.services.telegram_recipients import get_setting_chat_ids
from app.services.background_gate import run_long_background_step

logger = logging.getLogger(__name__)


def _is_backups_enabled() -> bool:
    """Runtime gate — FEATURE_BACKUPS_ENABLED / backups can flip without restart."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("backups")


_LAST_ERROR_KEY = "backup_auto_last_error"


def _record_auto_backup_failure(db, exc: Exception) -> None:
    """Keep the schedule due (retry next tick) and tell the admin once per failure streak."""
    logger.warning("Auto-backup failed: %s", exc, exc_info=True)
    _record_auto_backup_error(db, f"{type(exc).__name__}: {exc}")


def _record_auto_backup_error(db, error: str, *, settings_key: str = "settings_backup_auto_failed") -> None:
    error = error[:300]
    first_failure = not _get_setting(db, _LAST_ERROR_KEY, "")
    _set_setting(db, _LAST_ERROR_KEY, error)
    db.commit()
    if not first_failure:
        return
    try:
        admin_notify_service.send_settings_change(
            db,
            actor_username="system",
            settings_key=settings_key,
            details=error,
        )
    except Exception as notify_exc:
        logger.warning("Auto-backup failure notify failed: %s", notify_exc)


def _send_archive_to_telegram(
    db,
    token: str,
    chat_ids: list[str],
    archive_path: Path,
    *,
    display_name: str,
    caption: str,
) -> str | None:
    """Send the archive to every allowed chat; return a Russian error text when it did not arrive."""
    try:
        with telegram_backup_payload(db, chat_ids, archive_path, original_filename=display_name) as (
            recipients,
            send_path,
            send_name,
        ):
            failed = [
                chat_id
                for chat_id in recipients
                if not send_tg_document(
                    token, chat_id, str(send_path), caption=caption, run_async=False, filename=send_name
                )
            ]
    except TelegramBackupRefused as exc:
        logger.warning("Auto-backup not sent to Telegram: %s", exc)
        return str(exc)
    if failed:
        logger.warning("Auto-backup Telegram send failed: chat_ids=%s file=%s", failed, display_name)
        return f"Бэкап {display_name} не отправлен в Telegram: чатов с ошибкой отправки — {len(failed)}"
    return None


def _should_run(last_run_key: str, interval_days: int, db) -> bool:
    last_raw = _get_setting(db, last_run_key, "")
    if not last_raw:
        return True
    try:
        last = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
    except ValueError:
        return True
    elapsed = (datetime.now(timezone.utc) - last).total_seconds()
    return elapsed >= interval_days * 86400


def layer_failure(layer: str, exc: Exception) -> str:
    return f"{layer}: {getattr(exc, 'detail', None) or exc or type(exc).__name__}"


def _has_nodes(db) -> bool:
    return db.query(Node.id).first() is not None


def backup_node_line(db, node: Node | None) -> str:
    """Caption line: whose lists are inside and which nodes are not covered."""
    if node is None:
        return ""
    left_out = nodes_left_out(db, node)
    return f"\nУзел: {node.name}" + (f". Не вошли: {', '.join(left_out)}" if left_out else "")


def collect_backup_config_contents(
    db, node: Node | None, failures: list[str] | None = None
) -> dict[str, str] | None:
    if node is None:
        if failures is not None and _has_nodes(db):
            failures.append("списки AntiZapret: активный узел не выбран")
        return None
    try:
        adapter = get_adapter_for_node(node)
        return {
            fname: adapter.read_config_file(fname)
            for fname in BackupManager.CONFIG_FILES
        }
    except Exception as exc:
        logger.warning("Could not read AntiZapret lists for auto-backup: %s", exc)
        if failures is not None and _has_nodes(db):
            failures.append(layer_failure("списки AntiZapret", exc))
        return None


def collect_awg2_backup_archive(db, node: Node | None, failures: list[str] | None = None) -> bytes | None:
    """Export the AZ-AWG2 overlay; an export error is appended to ``failures`` so the caller can report it."""
    if not get_feature_service().is_enabled("awg2"):
        return None
    if node is None:
        if failures is not None and _has_nodes(db):
            failures.append("AWG 2.0: активный узел не выбран")
        return None
    try:
        adapter = get_adapter_for_node(node)
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - closing read transaction before the node call is best-effort
            db.rollback()
        health = adapter.get_awg2_health()
        if not isinstance(health, dict) or not health.get("installed"):
            return None
        return adapter.export_awg2_backup()
    except Exception as exc:
        logger.warning("Could not export AZ-AWG2 overlay for backup: %s", exc)
        if failures is not None:
            failures.append(layer_failure("AWG 2.0", exc))
        return None


def _run_auto_backup_once(
    *,
    app_root: Path,
    backup_root: Path,
    db_path: Path,
    env_path: Path,
    cidr_db_path: Path | None,
) -> None:
    if not _is_backups_enabled():
        logger.debug("backup_scheduler skipped — backups disabled")
        return
    db = SessionLocal()
    try:
        if _get_setting(db, "backup_auto_enabled", "false") != "true":
            return
        days = int(_get_setting(db, "backup_auto_days", "7") or "7")
        if not _should_run("backup_auto_last_run", days, db):
            return
        manager = BackupManager(
            app_root=app_root,
            backup_root=backup_root,
            db_path=db_path,
            env_path=env_path,
            cidr_db_path=cidr_db_path,
            **default_server_file_paths(),
        )
        retention = int(_get_setting(db, "backup_retention", "5") or "5")
        layer_failures: list[str] = []
        node = backup_source_node(db)
        config_contents = collect_backup_config_contents(db, node, layer_failures)
        awg2_archive = None
        if _get_setting(db, "backup_awg2_enabled", "true") == "true":
            awg2_archive = collect_awg2_backup_archive(db, node, layer_failures)
        try:
            result = manager.create_backup(
                include_configs=bool(config_contents),
                config_contents=config_contents,
                retention=retention,
                awg2_archive=awg2_archive,
                node=describe_node(node) if node is not None else None,
            )
        except Exception as exc:
            _record_auto_backup_failure(db, exc)
            return
        now_str = datetime.now(timezone.utc).isoformat()
        _set_setting(db, "backup_auto_last_run", now_str)
        _set_setting(db, _LAST_ERROR_KEY, "")
        # Архив уже создан: сбой отправки или уведомления не должен запускать бэкап заново через час.
        db.commit()
        telegram_errors: list[str] = []
        node_line = backup_node_line(db, node)
        if _get_setting(db, "backup_telegram_enabled", "false") == "true":
            from app.services.feature_guards import get_feature_service

            if get_feature_service().is_enabled("telegram"):
                token = _get_setting(db, "telegram_bot_token")
                chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
                if token and chat_ids:
                    error = _send_archive_to_telegram(
                        db,
                        token,
                        chat_ids,
                        manager.get_backup_path(result["file_name"]),
                        display_name=result["file_name"],
                        caption=f"Авто-бэкап: {result['file_name']}{node_line}",
                    )
                    if error:
                        telegram_errors.append(error)
                else:
                    telegram_errors.append("Бэкап не отправлен в Telegram: не заданы токен бота или получатели")
        if node is not None and _get_setting(db, "backup_az_enabled", "true") == "true":
            try:
                adapter = get_adapter_for_node(node)
                az_result = adapter.create_antizapret_backup()
                if _get_setting(db, "backup_telegram_enabled", "false") == "true":
                    from app.services.feature_guards import get_feature_service

                    if get_feature_service().is_enabled("telegram"):
                        token = _get_setting(db, "telegram_bot_token")
                        chat_ids = get_setting_chat_ids(
                            lambda key, default="": _get_setting(db, key, default)
                        )
                        if token and chat_ids and az_result.get("archive_path"):
                            archive_name = az_result.get("archive_name") or Path(az_result["archive_path"]).name
                            with adapter.antizapret_backup_file(az_result) as local_archive:
                                error = _send_archive_to_telegram(
                                    db,
                                    token,
                                    chat_ids,
                                    Path(local_archive),
                                    display_name=archive_name,
                                    caption=f"Авто-бэкап AntiZapret: {archive_name}{node_line}",
                                )
                            if error:
                                telegram_errors.append(error)
            except Exception as exc:
                logger.warning("Auto AntiZapret backup (client.sh 8) failed: %s", exc)
                if _has_nodes(db):
                    layer_failures.append(layer_failure("бэкап AntiZapret", exc))
        if layer_failures:
            _record_auto_backup_error(
                db,
                "; ".join(layer_failures + telegram_errors),
                settings_key="settings_backup_incomplete",
            )
        elif telegram_errors:
            _record_auto_backup_error(db, "; ".join(telegram_errors), settings_key="settings_backup_telegram_failed")
        db.commit()
        logger.info("Auto-backup created: %s", result["file_name"])
    finally:
        db.close()


async def run_backup_scheduler_loop(
    app_root: Path,
    backup_root: Path,
    db_path: Path,
    env_path: Path,
    cidr_db_path: Path | None = None,
):
    """Background loop: check every hour if auto-backup should run."""
    while True:
        try:
            await asyncio.sleep(3600)
            # Archiving the panel DB and uploading to Telegram take seconds to minutes.
            await run_long_background_step(
                _run_auto_backup_once,
                app_root=app_root,
                backup_root=backup_root,
                db_path=db_path,
                env_path=env_path,
                cidr_db_path=cidr_db_path,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Auto-backup scheduler error: %s", exc)


async def run_runtime_backup_cleanup_loop(env_path: Path):
    """Background loop: prune stale CIDR runtime backup directories hourly."""
    toggles = FeatureToggleService(env_path)
    while True:
        try:
            await asyncio.sleep(3600)
            if not toggles.is_enabled("runtime_backup_cleanup"):
                continue
            removed = await run_long_background_step(_prune_runtime_backups)
            if removed:
                logger.info("Runtime backup cleanup removed %d director(ies)", len(removed))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Runtime backup cleanup error: %s", exc)
