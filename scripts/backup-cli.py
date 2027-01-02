#!/usr/bin/env python3
"""CLI резервного копирования панели через BackupManager."""

from __future__ import annotations

import argparse
import getpass
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from fastapi import HTTPException  # noqa: E402

from app.services.backup_manager import BackupManager  # noqa: E402
from app.services.backup_nodes import parse_node  # noqa: E402
from app.services.backup_overlays import apply_backup_overlays  # noqa: E402
from app.services.backup_telegram_privacy import (  # noqa: E402
    ENCRYPTED_SUFFIX,
    archive_is_encrypted,
    decrypt_backup_bytes,
    decrypted_backup_archive,
)


def _default_install_dir() -> str:
    return os.environ.get("INSTALL_DIR", str(ROOT))


def _env_value(env_path: Path, key: str, default: str) -> str:
    if not env_path.is_file():
        return default
    found: str | None = None
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        if name.strip() != key:
            continue
        found = value.strip().strip('"').strip("'")
    return default if found is None else found


def _sqlite_path_from_env(env_path: Path, key: str, default: Path, backend_root: Path) -> Path:
    raw = _env_value(env_path, key, "")
    if raw.startswith("sqlite:///"):
        file_path = Path(raw.replace("sqlite:///", "", 1))
        if not file_path.is_absolute():
            file_path = backend_root / file_path
        return file_path.resolve()
    return default.resolve()


def _build_manager(install_dir: str) -> BackupManager:
    root = Path(install_dir).resolve()
    backend = root / "backend"
    env_path = backend / ".env"
    backup_root = Path(_env_value(env_path, "BACKUP_ROOT", "/var/backups/adminpanelaz"))
    return BackupManager(
        app_root=root,
        backup_root=backup_root,
        db_path=_sqlite_path_from_env(env_path, "DATABASE_URL", backend / "data" / "adminpanel.db", backend),
        cidr_db_path=_sqlite_path_from_env(
            env_path,
            "CIDR_DATABASE_URL",
            backend / "data" / "cidr" / "cidr.db",
            backend,
        ),
        env_path=env_path,
        mtls_dir=Path(_env_value(env_path, "NODE_AGENT_MTLS_DIR", "/etc/adminpanelaz/mtls")),
        ddns_config=Path(os.environ.get("DDNS_CONFIG", "").strip() or "/etc/adminpanelaz/ddns.env"),
    )


def _service_name() -> str:
    return os.environ.get("SERVICE_NAME", "adminpanelaz")


def _uses_systemd(service_name: str) -> bool:
    unit = Path(f"/etc/systemd/system/{service_name}.service")
    return unit.is_file()


def _service_control(action: str, *, install_dir: str, allow_failure: bool = False) -> None:
    del install_dir  # reserved for callers; control is systemd-only
    service_name = _service_name()
    if not _uses_systemd(service_name):
        if allow_failure:
            return
        raise RuntimeError(f"systemd unit {service_name} не найден")
    if action not in {"stop", "start", "restart"}:
        return

    cmd = ["systemctl", action, service_name]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 and not allow_failure:
        detail = (result.stderr or result.stdout or f"код {result.returncode}").strip()
        raise RuntimeError(f"{' '.join(cmd)}: {detail}")


def _resolve_antizapret_root(install_dir: str | os.PathLike[str] | None = None) -> Path:
    env_value = os.environ.get("ANTIZAPRET_PATH", "").strip()
    if env_value:
        return Path(env_value)
    root = Path(install_dir or _default_install_dir()).resolve()
    env_path = root / "backend" / ".env"
    return Path(_env_value(env_path, "ANTIZAPRET_PATH", "/root/antizapret"))


def _load_config_contents(include: bool, *, install_dir: str | os.PathLike[str] | None = None) -> dict[str, str] | None:
    if not include:
        return None
    az_root = _resolve_antizapret_root(install_dir) / "config"
    contents: dict[str, str] = {}
    for filename in BackupManager.CONFIG_FILES:
        path = az_root / filename
        if path.is_file():
            contents[filename] = path.read_text(encoding="utf-8")
    return contents or None


def _load_awg2_archive(include: bool) -> bytes | None:
    if not include:
        return None
    try:
        from app.services.awg2 import Awg2Service

        return Awg2Service().export_narrow_backup()
    except Exception as exc:
        print(f"WARN: слой AZ-AWG2 пропущен: {exc}", file=sys.stderr)
        return None


def _local_node(manager: BackupManager) -> dict | None:
    """This server's own node: the CLI reads and writes only its files."""
    try:
        conn = sqlite3.connect(f"{manager.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute("SELECT id, name, host, port FROM nodes WHERE is_local = 1 ORDER BY id").fetchone()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return None
    return parse_node({"id": row[0], "name": row[1], "host": row[2], "port": row[3], "is_local": True}) if row else None


def _drop_foreign_node_layers(payload: dict) -> list[str]:
    """Lists and AWG 2.0 of a remote node must not land on this server."""
    node = payload.get("node")
    files = payload.get("_files") or {}
    if not node or node["is_local"] or not (payload.get("configs") or files.get("awg2")):
        return []
    payload["configs"] = {}
    files.pop("awg2", None)
    payload["restored"] = [item for item in payload.get("restored") or [] if item not in ("configs", "awg2")]
    return [
        f"Списки AntiZapret и слой AWG 2.0 сняты с узла «{node['name']}», а не с этого сервера, поэтому не "
        "восстановлены. Верните их в веб-панели: «Настройки» → «Бэкапы» → «Восстановить»"
    ]


def _panel_retention(manager: BackupManager) -> int:
    """How many archives the panel keeps; nothing is pruned when the setting cannot be read."""
    try:
        conn = sqlite3.connect(f"{manager.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            row = conn.execute("SELECT value FROM app_settings WHERE key = 'backup_retention'").fetchone()
        finally:
            conn.close()
        return max(1, int(row[0] or 5)) if row else 5
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"WARN: не удалось прочитать срок хранения, старые архивы не удаляются: {exc}", file=sys.stderr)
        return len(manager.list_backups()) + 1


def cmd_create(args: argparse.Namespace) -> int:
    install_dir = os.path.abspath(args.install_dir)
    manager = _build_manager(install_dir)
    if not args.keep_running:
        _service_control("stop", install_dir=install_dir, allow_failure=True)
    try:
        retention = len(manager.list_backups()) + 1 if args.no_prune else _panel_retention(manager)
        pre_update = os.environ.get("APAZ_PRE_UPDATE_BACKUP") == "1"
        result = manager.create_backup(
            pinned=pre_update,
            comment="Перед обновлением панели" if pre_update else "",
            include_configs=args.include_configs,
            config_contents=_load_config_contents(args.include_configs, install_dir=install_dir),
            awg2_archive=_load_awg2_archive(args.include_awg2),
            retention=retention,
            node=_local_node(manager) if args.include_configs or args.include_awg2 else None,
        )
        print(result.get("file_path", result.get("file_name", "")))
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if not args.keep_running:
            _service_control("start", install_dir=install_dir, allow_failure=True)


def cmd_list(args: argparse.Namespace) -> int:
    try:
        backups = _build_manager(os.path.abspath(args.install_dir)).list_backups()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for item in backups:
        fields = (item["file_name"], item["created_at"], str(item["size_bytes"]), ",".join(item["components"]))
        print("\t".join(fields))
    return 0


def _archive_password(archive: Path) -> str | None:
    """BACKUP_PASSWORD for cron, interactive prompt otherwise — never on the command line."""
    if not archive_is_encrypted(archive):
        return None
    return os.environ.get("BACKUP_PASSWORD", "").strip() or getpass.getpass("Пароль бэкапа: ").strip() or None


def cmd_restore(args: argparse.Namespace) -> int:
    install_dir = os.path.abspath(args.install_dir)
    manager = _build_manager(install_dir)
    config_root = _resolve_antizapret_root(install_dir) / "config"
    _service_control("stop", install_dir=install_dir, allow_failure=True)
    try:
        from app.services.client_portal import sync_portal_domain_after_restore

        archive_path = manager.get_backup_path(args.backup_name, allow_absolute_path=True)
        with decrypted_backup_archive(archive_path, _archive_password(archive_path)) as source:
            payload = (
                manager.load_restore_payload(str(source), allow_absolute_path=True)
                if source != archive_path
                else manager.load_restore_payload(args.backup_name, allow_absolute_path=True)
            )
        warnings = _drop_foreign_node_layers(payload)
        result = manager.apply_restore_payload(payload)
        warnings += result.get("warnings") or []
        warnings += apply_backup_overlays(payload, mode="local", config_root=config_root) or []
        portal = sync_portal_domain_after_restore(
            db_path=manager.db_path,
            env_path=manager.env_path,
        )
        print(result.get("file_name", ""))
        for warning in warnings:
            print(f"WARNING: {warning}", file=sys.stderr)
        if payload.get("configs"):
            print("Для списков AntiZapret выполните Применение, иначе маршрутизация останется устаревшей.")
        if payload.get("configs") or (payload.get("_files") or {}).get("awg2"):
            print("Если узел входит в HA-группу, нажмите «Синхронизировать» на странице «Узлы».")
        if result.get("kept_env_keys"):
            print(f"Настройки этого сервера оставлены прежними: {', '.join(result['kept_env_keys'])}")
        if portal.get("portal_reprovision_needed"):
            print(portal.get("portal_hint") or "")
        return 0
    except HTTPException as exc:
        print(f"ERROR: {exc.detail}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        _service_control("start", install_dir=install_dir, allow_failure=True)


def cmd_decrypt(args: argparse.Namespace) -> int:
    source = Path(args.archive)
    target = source.with_suffix("") if source.suffix == ENCRYPTED_SUFFIX else source.with_name(f"{source.name}.decrypted")
    try:
        if not source.is_file():
            raise ValueError(f"Файл не найден: {source}")
        if target.exists():
            raise ValueError(f"Файл уже существует, перезаписывать не буду: {target}")
        password = _archive_password(source)
        if password is None and archive_is_encrypted(source):
            raise ValueError("Пароль бэкапа не введён")
        plain = decrypt_backup_bytes(source.read_bytes(), password or "")
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(plain)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(target)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Резервное копирование AdminPanelAZ")
    parser.add_argument(
        "--install-dir",
        default=_default_install_dir(),
        help="Корень установки панели",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    create_parser = subparsers.add_parser("create", help="Создать бэкап")
    create_parser.add_argument(
        "--include-configs",
        action="store_true",
        help="Включить списки маршрутизации AntiZapret ($ANTIZAPRET_PATH/config)",
    )
    create_parser.add_argument(
        "--include-awg2",
        action="store_true",
        help="Включить узкий архив слоя AZ-AWG2, если слой установлен",
    )
    create_parser.add_argument(
        "--keep-running",
        action="store_true",
        help="Не останавливать панель перед бэкапом",
    )
    create_parser.add_argument(
        "--no-prune",
        action="store_true",
        help="Не удалять старые архивы (по умолчанию после бэкапа остаются 5 последних)",
    )
    create_parser.set_defaults(func=cmd_create)

    list_parser = subparsers.add_parser("list", help="Список архивов: имя, дата, размер, состав (новые сверху)")
    list_parser.set_defaults(func=cmd_list)

    restore_parser = subparsers.add_parser("restore", help="Восстановить из бэкапа")
    restore_parser.add_argument(
        "backup_name",
        help="Имя файла или абсолютный путь к архиву .tar.gz или .tar.gz.enc",
    )
    restore_parser.set_defaults(func=cmd_restore)

    decrypt_parser = subparsers.add_parser(
        "decrypt", help="Расшифровать архив .enc из Telegram: файл появится рядом, без .enc"
    )
    decrypt_parser.add_argument("archive", help="Путь к зашифрованному архиву")
    decrypt_parser.set_defaults(func=cmd_decrypt)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
