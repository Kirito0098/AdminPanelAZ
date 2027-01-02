import glob
import io
import itertools
import json
import logging
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import time
from collections.abc import Iterable
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO

from fastapi import HTTPException, status

from app.services.atomic_file import atomic_move_into_place, atomic_write_bytes
from app.services.backup_nodes import parse_node
from app.services.backup_server_files import (
    DDNS_MEMBER,
    collect_server_files,
    is_server_file_member,
    keep_server_env,
    restore_server_files,
    server_env_differences,
)
from app.services.backup_telegram_privacy import (
    ENCRYPTED_SUFFIX,
    archive_is_encrypted,
    decrypted_backup_archive,
)
from app.services.traffic_limit import TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED

logger = logging.getLogger(__name__)

# A traffic limit counts at most the longest allowed window back; one extra day covers the window's partial day.
BACKUP_TRAFFIC_SAMPLE_DAYS = max(TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED) + 1


def remove_sqlite_sidecars(db_path: Path) -> None:
    """Remove SQLite WAL/SHM files so a restored .db is opened cleanly."""
    for suffix in ("-wal", "-shm"):
        try:
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)
        except OSError:
            pass


_SQLITE_HEADER = b"SQLite format 3\x00"
_PRE_RESTORE_STAMP = "%Y%m%d_%H%M%S_%f"
_PRE_RESTORE_ID = re.compile(r"\d{8}_\d{6}_\d{6}")


def validate_sqlite_file(path: Path, label: str) -> None:
    """Reject a restore before any live file is touched if the archived database is damaged.

    ``path`` must be a private copy: a WAL-mode database grows -wal/-shm next to itself even when opened read-only.
    """
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"{label} в архиве повреждена — восстановление отменено, текущие данные не изменены",
    )
    with path.open("rb") as fh:
        if fh.read(len(_SQLITE_HEADER)) != _SQLITE_HEADER:
            raise invalid
    try:
        conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            result = conn.execute("PRAGMA integrity_check(1)").fetchone()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise invalid from exc
    finally:
        remove_sqlite_sidecars(path)
    if not result or result[0] != "ok":
        raise invalid


_DATABASE_LABELS = {"db": "База панели", "cidr_db": "База CIDR"}
_StagedDatabases = dict[str, tuple[tempfile.TemporaryDirectory, Path]]


def _discard_staged(staged: _StagedDatabases) -> None:
    for directory, _path in staged.values():
        directory.cleanup()


def _write_private_bytes(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o600
    info.mtime = int(time.time())
    tar.addfile(info, io.BytesIO(data))


def _server_components(names: Iterable[str]) -> list[str]:
    members = [name for name in names if is_server_file_member(name)]
    components = ["mtls"] if any(name != DDNS_MEMBER for name in members) else []
    return components + (["ddns"] if DDNS_MEMBER in members else [])


def backup_meta_path(archive_path: Path) -> Path:
    """Sidecar JSON next to an archive (not Path.with_suffix, which yields .tar.json)."""
    name = archive_path.name
    for suffix in (".tar.gz.enc", ".tar.gz"):
        if name.endswith(suffix):
            return archive_path.with_name(name[: -len(suffix)] + ".json")
    return archive_path.with_suffix(".json")


class BackupManager:
    CONFIG_FILES = (
        "include-hosts.txt",
        "exclude-hosts.txt",
        "include-ips.txt",
        "exclude-ips.txt",
        "allow-ips.txt",
    )
    AWG2_ARCHIVE_MEMBER = "awg2/az-awg2-backup.tar.gz"
    NODE_MEMBER = "server/node.json"
    PRE_RESTORE_DIR = ".pre-restore"
    PRE_RESTORE_KEEP = 3
    PRE_RESTORE_NAMES = {"db": "adminpanel.db", "cidr_db": "cidr.db", "env": ".env"}
    SQLITE_ROLES = frozenset({"db", "cidr_db"})
    RESTORE_FREE_SPACE_MARGIN = 64 * 1024 * 1024
    PARTIAL_SUFFIX = ".partial"
    STALE_PARTIAL_SECONDS = 24 * 3600
    SNAPSHOT_TMP_PREFIX = ".tmp_dbsnap_"
    # .tmp_* is gitignored: the staged database holds secrets.
    STAGING_PREFIX = ".tmp_restore_"
    ARCHIVE_SUFFIX = ".tar.gz"
    ENCRYPTED_ARCHIVE_SUFFIX = ARCHIVE_SUFFIX + ENCRYPTED_SUFFIX

    def __init__(
        self,
        *,
        app_root: Path,
        backup_root: Path,
        db_path: Path,
        env_path: Path,
        cidr_db_path: Path | None = None,
        mtls_dir: Path | None = None,
        ddns_config: Path | None = None,
    ):
        self.app_root = app_root.resolve()
        self.backup_root = backup_root.resolve()
        self.db_path = db_path.resolve()
        self.env_path = env_path.resolve()
        self.cidr_db_path = cidr_db_path.resolve() if cidr_db_path is not None else None
        self.mtls_dir = mtls_dir
        self.ddns_config = ddns_config

    def _ensure_backup_root(self) -> None:
        # Archives hold the panel DB and .env.
        self.backup_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            if self.backup_root.stat().st_mode & 0o077:
                os.chmod(self.backup_root, 0o700)
        except OSError as exc:
            logger.warning("Could not restrict permissions on %s: %s", self.backup_root, exc)

    def list_backups(self) -> list[dict]:
        self._ensure_backup_root()
        archives = sorted(
            itertools.chain(
                self.backup_root.glob(f"*{self.ARCHIVE_SUFFIX}"),
                self.backup_root.glob(f"*{self.ENCRYPTED_ARCHIVE_SUFFIX}"),
            ),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        result = []
        for path in archives:
            try:
                stat = path.stat()
            except OSError:
                continue
            metadata = self._read_metadata(path)
            result.append({
                "file_name": path.name,
                "comment": str(metadata.get("comment") or "")[:120],
                "pinned": metadata.get("pinned") is True,
                "size_bytes": stat.st_size,
                "created_at": metadata.get("created_at")
                or datetime.fromtimestamp(stat.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "components": metadata.get("components", []),
                "summary": metadata.get("summary", ""),
                "node": parse_node(metadata.get("node")),
            })
        return result

    def create_backup(
        self,
        *,
        include_configs: bool = False,
        config_contents: dict[str, str] | None = None,
        retention: int = 5,
        comment: str = "",
        pinned: bool = False,
        awg2_archive: bytes | None = None,
        node: dict | None = None,
    ) -> dict:
        """``node`` describes where the lists and the AWG 2.0 layer come from."""
        self._ensure_backup_root()
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        archive_name = f"adminpanelaz_{timestamp}.tar.gz"
        archive_path = self.backup_root / archive_name

        components: list[str] = []
        summary_parts: list[str] = []

        partial_path = self.backup_root / f".{archive_name}{self.PARTIAL_SUFFIX}"
        try:
            _write_private_bytes(partial_path, b"")
            self._write_archive(
                partial_path,
                components=components,
                summary_parts=summary_parts,
                include_configs=include_configs,
                config_contents=config_contents,
                awg2_archive=awg2_archive,
                node=node,
            )
            os.replace(partial_path, archive_path)
        except BaseException:
            partial_path.unlink(missing_ok=True)
            raise

        metadata = {
            "comment": comment.strip(),
            "pinned": pinned,
            "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "components": components,
            "summary": ",".join(summary_parts),
            "node": node,
        }
        meta_path = backup_meta_path(archive_path)
        try:
            atomic_write_bytes(meta_path, json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"))
        except BaseException:
            archive_path.unlink(missing_ok=True)
            raise

        self._enforce_retention(max(1, int(retention)))
        return {
            "file_name": archive_name,
            "file_path": str(archive_path),
            "size_bytes": archive_path.stat().st_size,
            **metadata,
        }

    def _write_archive(
        self,
        archive_path: Path,
        *,
        components: list[str],
        summary_parts: list[str],
        include_configs: bool,
        config_contents: dict[str, str] | None,
        awg2_archive: bytes | None,
        node: dict | None,
    ) -> None:
        with tarfile.open(archive_path, "w:gz") as tar:
            if self.db_path.exists():
                self._add_trimmed_db_snapshot(tar, self.db_path, "data/adminpanel.db")
                components.append("db")
                summary_parts.append("DB:1")

            if self.env_path.exists():
                tar.add(self.env_path, arcname="env/.env")
                components.append("env")
                summary_parts.append("ENV:1")

            if include_configs and config_contents:
                for filename, content in config_contents.items():
                    if filename not in self.CONFIG_FILES:
                        continue
                    _add_bytes(tar, f"antizapret/config/{filename}", content.encode("utf-8"))
                if config_contents:
                    components.append("configs")
                    summary_parts.append(f"CONFIGS:{len(config_contents)}")

            if awg2_archive:
                _add_bytes(tar, self.AWG2_ARCHIVE_MEMBER, awg2_archive)
                components.append("awg2")
                summary_parts.append("AWG2:1")

            if node:
                _add_bytes(tar, self.NODE_MEMBER, json.dumps(node, ensure_ascii=False).encode("utf-8"))

            server_files = collect_server_files(self.mtls_dir, self.ddns_config)
            for name, path in server_files.items():
                tar.add(path, arcname=name)
            components.extend(_server_components(server_files))

    def inspect_backup_archive(self, archive_path: Path) -> dict:
        path = Path(archive_path)
        if not path.is_file():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Файл архива не найден")
        try:
            with tarfile.open(path, "r:gz") as tar:
                self._validate_tar_members(tar)
                member_names = {m.name for m in tar.getmembers()}
                node = self._read_node(tar)
        except tarfile.TarError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Некорректный архив .tar.gz",
            ) from exc

        components: list[str] = []
        if "data/adminpanel.db" in member_names:
            components.append("db")
        if "data/cidr/cidr.db" in member_names:
            components.append("cidr_db")
        if "env/.env" in member_names:
            components.append("env")
        if any(name.startswith("antizapret/config/") for name in member_names):
            components.append("configs")
        if self.AWG2_ARCHIVE_MEMBER in member_names:
            components.append("awg2")

        if not components:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Архив не похож на резервную копию AdminPanel (нет БД, CIDR или .env)",
            )
        components.extend(_server_components(member_names))

        created_at = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {
            "components": components,
            "summary": ",".join(components),
            "created_at": created_at,
            "node": node,
        }

    def _read_node(self, tar: tarfile.TarFile) -> dict | None:
        member = next((item for item in tar.getmembers() if item.name == self.NODE_MEMBER), None)
        extracted = tar.extractfile(member) if member is not None else None
        return parse_node(extracted.read(64 * 1024)) if extracted else None

    def import_uploaded_backup(
        self,
        source_path: Path,
        *,
        original_name: str | None = None,
        password: str | None = None,
    ) -> dict:
        """Add an uploaded archive; an encrypted one is validated with the password and stored as-is."""
        source = source_path.resolve()
        encrypted = archive_is_encrypted(source)
        if encrypted:
            try:
                with decrypted_backup_archive(source, password) as plain:
                    metadata = self.inspect_backup_archive(Path(plain))
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        else:
            metadata = self.inspect_backup_archive(source)
        self._ensure_backup_root()

        target_name = self._upload_target_name(original_name, encrypted=encrypted)
        target_path = self.backup_root / target_name
        if target_path.exists():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            suffix = self.ENCRYPTED_ARCHIVE_SUFFIX if encrypted else self.ARCHIVE_SUFFIX
            target_name = f"adminpanelaz_{stamp}_upload{suffix}"
            target_path = self.backup_root / target_name

        shutil.move(str(source), str(target_path))
        os.chmod(target_path, 0o600)
        meta_path = backup_meta_path(target_path)
        atomic_write_bytes(
            meta_path,
            json.dumps(
                {
                    "created_at": metadata["created_at"],
                    "components": metadata["components"],
                    "summary": metadata["summary"],
                    "source": "upload",
                    "node": metadata["node"],
                },
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8"),
        )
        return {
            "file_name": target_name,
            "file_path": str(target_path),
            "size_bytes": target_path.stat().st_size,
            "created_at": metadata["created_at"],
            "components": metadata["components"],
            "summary": metadata["summary"],
            "node": metadata["node"],
        }

    @staticmethod
    def _panel_counts(path: Path) -> dict[str, int]:
        counts = {}
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                conn.execute("PRAGMA trusted_schema=OFF")
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table in ("users", "nodes", "vpn_configs"):
                    if table in tables:
                        counts[table] = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        except sqlite3.Error:
            # A missing/damaged live DB must not prevent recovery or be reported as zero rows.
            logger.warning("Backup comparison: database counts unavailable", exc_info=True)
        return counts

    def compare_restore_counts(self, file_name: str, password: str | None) -> dict:
        archive = self.get_backup_path(file_name)
        staged: _StagedDatabases = {}
        try:
            with decrypted_backup_archive(archive, password) as source, tarfile.open(source, "r:gz") as tar:
                member = next((m for m in reversed(tar.getmembers()) if m.name == "data/adminpanel.db"), None)
                if member is None or not member.isfile():
                    return {"current": {}, "archive": {}}
                self._ensure_restore_space({"db": member.size}, {})
                with tar.extractfile(member) as stream:
                    self._stage_database("db", stream, staged)
            return {"current": self._panel_counts(self.db_path), "archive": self._panel_counts(staged["db"][1])}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (tarfile.TarError, EOFError, OSError) as exc:
            raise HTTPException(status_code=400, detail="Не удалось прочитать архив для сравнения") from exc
        finally:
            _discard_staged(staged)

    def load_restore_payload(self, file_name: str, *, allow_absolute_path: bool = False) -> dict:
        archive_path = self._resolve_archive(file_name, allow_absolute_path=allow_absolute_path)
        restored: list[str] = []
        restored_configs: dict[str, str] = {}
        files: dict[str, bytes] = {}
        server_files: dict[str, bytes] = {}
        databases: dict[str, tarfile.TarInfo] = {}
        staged: _StagedDatabases = {}

        with tarfile.open(archive_path, "r:gz") as tar:
            members = {m.name: m for m in tar.getmembers()}
            for role, member_name in (("db", "data/adminpanel.db"), ("cidr_db", "data/cidr/cidr.db")):
                member = members.get(member_name)
                if member is None or not member.isfile() or (role == "cidr_db" and self.cidr_db_path is None):
                    continue
                databases[role] = member
                restored.append(role)

            if "env/.env" in members:
                extracted = tar.extractfile(members["env/.env"])
                if extracted:
                    files["env"] = extracted.read()
                    restored.append("env")

            for filename in self.CONFIG_FILES:
                member_name = f"antizapret/config/{filename}"
                if member_name not in members:
                    continue
                extracted = tar.extractfile(members[member_name])
                if not extracted:
                    continue
                restored_configs[filename] = extracted.read().decode("utf-8")
            if restored_configs:
                restored.append("configs")

            if self.AWG2_ARCHIVE_MEMBER in members:
                extracted = tar.extractfile(members[self.AWG2_ARCHIVE_MEMBER])
                if extracted:
                    files["awg2"] = extracted.read()
                    restored.append("awg2")

            if not restored:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Архив не содержит данных для восстановления",
                )
            node = self._read_node(tar)
            for name, member in members.items():
                extracted = tar.extractfile(member) if member.isfile() and is_server_file_member(name) else None
                if extracted:
                    server_files[name] = extracted.read()
            sizes = {role: member.size for role, member in databases.items()}
            self._ensure_restore_space(sizes, files)
            try:
                for role, member in databases.items():
                    extracted = tar.extractfile(member)
                    if extracted is not None:
                        self._stage_database(role, extracted, staged)
            except BaseException:
                _discard_staged(staged)
                raise
        return {
            "restored": restored,
            "file_name": file_name,
            "configs": restored_configs,
            "node": node,
            "_files": files,
            "_server_files": server_files,
            "_staged": staged,
        }

    def _live_paths(self) -> dict[str, Path]:
        paths = {"db": self.db_path, "cidr_db": self.cidr_db_path, "env": self.env_path}
        return {role: path for role, path in paths.items() if path is not None}

    def _stage_database(self, role: str, source: IO[bytes], staged: _StagedDatabases) -> None:
        """Copy the database next to the live one, so that memory use does not depend on its size."""
        live = self._live_paths()[role]
        self._remove_stale_staging(live.parent)
        # The directory goes away with the payload when a restore stops before the replacement.
        directory = tempfile.TemporaryDirectory(dir=live.parent, prefix=self.STAGING_PREFIX)
        path = Path(directory.name) / live.name
        staged[role] = (directory, path)
        with path.open("wb") as fh:
            shutil.copyfileobj(source, fh, 1024 * 1024)
        validate_sqlite_file(path, _DATABASE_LABELS[role])

    def _remove_stale_staging(self, parent: Path) -> None:
        """Left behind when the process was killed in the middle of a restore."""
        cutoff = time.time() - self.STALE_PARTIAL_SECONDS
        for leftover in parent.glob(f"{self.STAGING_PREFIX}*"):
            try:
                if leftover.stat().st_mtime < cutoff:
                    shutil.rmtree(leftover, ignore_errors=True)
            except OSError:
                continue

    def _ensure_restore_space(self, database_sizes: dict[str, int], files: dict[str, bytes]) -> None:
        """Refuse up front: running out of disk mid-restore would happen after node overlays were applied."""
        required: dict[int, tuple[Path, int]] = {}

        def need(directory: Path, size: int) -> None:
            directory.mkdir(parents=True, exist_ok=True)
            dev = directory.stat().st_dev
            anchor, total = required.get(dev, (directory, 0))
            required[dev] = (anchor, total + size)

        sizes = dict(database_sizes)
        if "env" in files:
            sizes["env"] = len(files["env"])
        live_paths = self._live_paths()
        for role, size in sizes.items():
            path = live_paths[role]
            if path.exists():
                need(self.backup_root, path.stat().st_size)
            need(path.parent, size)
        for anchor, size in required.values():
            if shutil.disk_usage(anchor).free < size + self.RESTORE_FREE_SPACE_MARGIN:
                raise HTTPException(
                    status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                    detail=f"Недостаточно места на диске для восстановления ({anchor}) — текущие данные не изменены",
                )

    def apply_restore_payload(self, payload: dict) -> dict:
        files: dict[str, bytes] = payload.get("_files") or {}
        staged: _StagedDatabases = payload.get("_staged") or {}
        try:
            return self._apply_restore_files(payload, files, staged)
        finally:
            _discard_staged(staged)

    def _apply_restore_files(self, payload: dict, files: dict[str, bytes], staged: _StagedDatabases) -> dict:
        targets = [
            (role, path) for role, path in self._live_paths().items() if role in staged or (role == "env" and role in files)
        ]
        snapshot = (
            self._snapshot_live_files(targets, keep_snapshot_id=payload.get("_pre_restore_source"))
            if targets
            else None
        )
        env = files.get("env")
        kept_env_keys: list[str] = []
        # Rolling back a restore returns this server's own file, so it is taken whole.
        if env is not None and "_pre_restore_source" not in payload:
            current = self.env_path.read_bytes() if self.env_path.exists() else None
            kept_env_keys = server_env_differences(env, current)
            env = keep_server_env(env, current)
        replaced: list[tuple[str, Path]] = []
        try:
            for role, path in targets:
                if role in staged:
                    atomic_move_into_place(staged[role][1], path)
                else:
                    atomic_write_bytes(path, env)
                replaced.append((role, path))
                if role in self.SQLITE_ROLES:
                    # A leftover WAL of the old database would be replayed onto the restored file.
                    remove_sqlite_sidecars(path)
        except BaseException:
            self._rollback_from_snapshot(replaced, snapshot)
            raise
        if snapshot is not None:
            self._carry_over_telegram_updates(snapshot / self.PRE_RESTORE_NAMES["db"])
        if "db" in staged:
            self._accept_custom_cidr_list()

        result: dict = {
            "restored": list(payload.get("restored") or []),
            "file_name": payload.get("file_name"),
            "configs": dict(payload.get("configs") or {}),
            "kept_env_keys": kept_env_keys,
            "warnings": restore_server_files(payload.get("_server_files") or {}, self.mtls_dir, self.ddns_config),
        }
        if snapshot is not None:
            result["pre_restore_snapshot"] = str(snapshot)
            if any((snapshot / name).is_file() for name in self.PRE_RESTORE_NAMES.values()):
                result["snapshot_id"] = snapshot.name
        return result

    def _carry_over_telegram_updates(self, live_copy: Path) -> None:
        if not live_copy.is_file():
            return
        from app.services import telegram_update_dedup

        try:
            telegram_update_dedup.carry_over_processed_updates(live_copy, self.db_path)
        except Exception:
            logger.exception(
                "Restore: Telegram update ids were not carried over to the restored DB; "
                "a redelivered bot command may run again"
            )

    def _accept_custom_cidr_list(self) -> None:
        """The CIDR list file is newer than the restored DB: a line it lacks was not deleted by the user."""
        from app.services.cidr.pipeline.manual_entries import CUSTOM_LIST_SEEN_KEY, read_custom_list

        try:
            text = read_custom_list()
            if text is None:
                return
            with closing(sqlite3.connect(self.db_path, timeout=30)) as conn, conn:
                # A backup without the key is older than the feature: the first sync merges everything itself.
                conn.execute("UPDATE app_settings SET value = ? WHERE key = ?", (text, CUSTOM_LIST_SEEN_KEY))
        except (OSError, sqlite3.Error):
            logger.exception("Restore: the custom CIDR list was not matched with the restored DB")

    def _snapshot_live_files(self, targets: list[tuple[str, Path]], *, keep_snapshot_id: str | None = None) -> Path:
        """Copy the files a restore is about to replace, so a bad restore can be undone by hand."""
        root = self.backup_root / self.PRE_RESTORE_DIR
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        stamp = datetime.now(timezone.utc).strftime(_PRE_RESTORE_STAMP)
        snapshot = root / stamp
        snapshot.mkdir(mode=0o700)
        os.chmod(snapshot, 0o700)
        for role, path in targets:
            if not path.exists():
                continue
            dest = snapshot / self.PRE_RESTORE_NAMES[role]
            if not self._copy_sqlite_consistent(path, dest):
                shutil.copyfile(path, dest)
            os.chmod(dest, 0o600)
        self._enforce_pre_restore_retention(root, keep_snapshot_id=keep_snapshot_id)
        return snapshot

    @staticmethod
    def _copy_sqlite_consistent(src: Path, dest: Path) -> bool:
        """Online-backup copy (includes committed WAL frames); False if ``src`` is not a readable database."""
        with src.open("rb") as fh:
            if fh.read(len(_SQLITE_HEADER)) != _SQLITE_HEADER:
                return False
        try:
            source = sqlite3.connect(f"file:{src.resolve().as_posix()}?mode=ro", uri=True)
            try:
                target = sqlite3.connect(str(dest))
                try:
                    source.backup(target)
                finally:
                    target.close()
            finally:
                source.close()
        except sqlite3.DatabaseError:
            dest.unlink(missing_ok=True)
            return False
        return True

    def _rollback_from_snapshot(self, replaced: list[tuple[str, Path]], snapshot: Path | None) -> None:
        for role, path in replaced:
            saved = snapshot / self.PRE_RESTORE_NAMES[role] if snapshot is not None else None
            try:
                if saved is not None and saved.exists():
                    with tempfile.TemporaryDirectory(dir=path.parent, prefix=self.STAGING_PREFIX) as directory:
                        copy = Path(directory) / path.name
                        shutil.copyfile(saved, copy)
                        atomic_move_into_place(copy, path)
                else:
                    path.unlink(missing_ok=True)
                remove_sqlite_sidecars(path)
            except OSError:
                logger.exception("Restore rollback failed for %s (pre-restore copy: %s)", path, snapshot)

    def _enforce_pre_restore_retention(self, root: Path, *, keep_snapshot_id: str | None = None) -> None:
        """``keep_snapshot_id`` is the copy being rolled back to: it may be the oldest, yet the admin still needs it."""
        snapshots = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
        for old in snapshots[self.PRE_RESTORE_KEEP :]:
            if old.name == keep_snapshot_id:
                continue
            shutil.rmtree(old, ignore_errors=True)

    def list_pre_restore_snapshots(self) -> list[dict]:
        root = self.backup_root / self.PRE_RESTORE_DIR
        if not root.is_dir():
            return []
        result = []
        snapshots = (p for p in root.iterdir() if p.is_dir() and _PRE_RESTORE_ID.fullmatch(p.name))
        for snapshot in sorted(snapshots, key=lambda p: p.name, reverse=True):
            files = {
                role: snapshot / name
                for role, name in self.PRE_RESTORE_NAMES.items()
                if (snapshot / name).is_file()
            }
            created_at = datetime.strptime(snapshot.name, _PRE_RESTORE_STAMP).replace(tzinfo=timezone.utc)
            result.append({
                "snapshot_id": snapshot.name,
                "created_at": created_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "size_bytes": sum(path.stat().st_size for path in files.values()),
                "components": list(files),
            })
        return result

    def _resolve_pre_restore_snapshot(self, snapshot_id: str) -> Path:
        snapshot = self.backup_root / self.PRE_RESTORE_DIR / snapshot_id
        if not _PRE_RESTORE_ID.fullmatch(snapshot_id) or not snapshot.is_dir():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Копия перед восстановлением не найдена")
        return snapshot

    def load_pre_restore_payload(self, snapshot_id: str) -> dict:
        """Roll back a restore: the copy holds only the DB, CIDR DB and .env it replaced."""
        snapshot = self._resolve_pre_restore_snapshot(snapshot_id)
        saved = {
            role: snapshot / name
            for role, name in self.PRE_RESTORE_NAMES.items()
            if role in self._live_paths() and (snapshot / name).is_file()
        }
        if not saved:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Копия перед восстановлением пуста")
        files = {"env": saved["env"].read_bytes()} if "env" in saved else {}
        databases = {role: path for role, path in saved.items() if role in self.SQLITE_ROLES}
        self._ensure_restore_space({role: path.stat().st_size for role, path in databases.items()}, files)
        staged: _StagedDatabases = {}
        try:
            for role, path in databases.items():
                with path.open("rb") as source:
                    self._stage_database(role, source, staged)
        except BaseException:
            _discard_staged(staged)
            raise
        return {
            "restored": list(saved),
            "file_name": snapshot_id,
            "configs": {},
            "_files": files,
            "_staged": staged,
            "_pre_restore_source": snapshot_id,
        }

    def delete_pre_restore_snapshot(self, snapshot_id: str) -> None:
        shutil.rmtree(self._resolve_pre_restore_snapshot(snapshot_id))

    def restore_backup(self, file_name: str) -> dict:
        return self.apply_restore_payload(self.load_restore_payload(file_name))

    def label_archive(self, file_name: str, comment: str, pinned: bool) -> None:
        path = self._resolve_archive(file_name)
        metadata = self._read_metadata(path)
        if not metadata:
            raise HTTPException(409, "Нет описания архива. Проверьте целостность копии")
        metadata.update(comment=comment.strip(), pinned=pinned)
        atomic_write_bytes(backup_meta_path(path), json.dumps(metadata, ensure_ascii=False).encode("utf-8"))

    def delete_backup(self, file_name: str) -> None:
        archive_path = self._resolve_archive(file_name)
        if self._read_metadata(archive_path).get("pinned") is True:
            raise HTTPException(409, "Сначала открепите архив")
        archive_path.unlink(missing_ok=True)
        backup_meta_path(archive_path).unlink(missing_ok=True)
        archive_path.with_suffix(".json").unlink(missing_ok=True)

    def get_backup_path(self, file_name: str, *, allow_absolute_path: bool = False) -> Path:
        return self._resolve_archive(file_name, allow_absolute_path=allow_absolute_path)

    def _resolve_archive(self, file_name: str, *, allow_absolute_path: bool = False) -> Path:
        safe_name = os.path.basename(file_name)
        if not safe_name.endswith((self.ARCHIVE_SUFFIX, self.ENCRYPTED_ARCHIVE_SUFFIX)):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимое имя архива")

        if os.path.isabs(file_name):
            if not allow_absolute_path:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Укажите имя архива из каталога резервных копий",
                )
            candidate = Path(file_name)
            if candidate.is_file():
                return candidate

        path = (self.backup_root / safe_name).resolve()
        if path.parent != self.backup_root:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимый путь")
        if not path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Архив не найден")
        return path

    def _upload_target_name(self, original_name: str | None, *, encrypted: bool) -> str:
        stem = os.path.basename(original_name or "").strip()
        for suffix in (self.ENCRYPTED_ARCHIVE_SUFFIX, self.ARCHIVE_SUFFIX, ".tgz", ENCRYPTED_SUFFIX):
            if stem.lower().endswith(suffix):
                stem = stem[: -len(suffix)]
                break
        stem = stem.strip()
        if not stem.startswith("adminpanelaz_"):
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            stem = f"adminpanelaz_{stamp}_upload"
        return f"{stem}{self.ENCRYPTED_ARCHIVE_SUFFIX if encrypted else self.ARCHIVE_SUFFIX}"

    def _add_trimmed_db_snapshot(self, tar: tarfile.TarFile, db_path: Path, arcname: str) -> None:
        """Archive a compact copy of the panel DB; the live file is only read."""
        self._ensure_snapshot_space(db_path)
        work_dir = Path(tempfile.mkdtemp(prefix=self.SNAPSHOT_TMP_PREFIX, dir=self.backup_root))
        try:
            copy = work_dir / "adminpanel.db"
            self._copy_trimmed_db(db_path, copy)
            info = tar.gettarinfo(str(copy), arcname=arcname)
            info.mode = 0o600
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mtime = int(time.time())
            with copy.open("rb") as fh:
                tar.addfile(info, fh)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def _ensure_snapshot_space(self, db_path: Path) -> None:
        """The temp copy takes one DB size and VACUUM up to as much again."""
        size = sum(p.stat().st_size for p in (db_path, Path(f"{db_path}-wal")) if p.exists())
        required = 2 * size + self.RESTORE_FREE_SPACE_MARGIN
        if shutil.disk_usage(self.backup_root).free < required:
            raise HTTPException(
                status_code=status.HTTP_507_INSUFFICIENT_STORAGE,
                detail=(
                    f"Недостаточно места на диске для резервной копии ({self.backup_root}): "
                    f"нужно около {required // (1024 * 1024)} МБ свободного места"
                ),
            )

    @staticmethod
    def _copy_trimmed_db(src: Path, dest: Path) -> None:
        source = sqlite3.connect(f"file:{src.resolve().as_posix()}?mode=ro", uri=True)
        try:
            target = sqlite3.connect(str(dest))
            try:
                source.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
                cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=BACKUP_TRAFFIC_SAMPLE_DAYS)
                has_samples = target.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_traffic_sample'"
                ).fetchone()
                if has_samples:
                    target.execute(
                        "DELETE FROM user_traffic_sample WHERE created_at < ?",
                        (cutoff.strftime("%Y-%m-%d %H:%M:%S.%f"),),
                    )
                    target.commit()
                target.execute("VACUUM")
            finally:
                target.close()
        finally:
            source.close()

    def _validate_tar_members(self, tar: tarfile.TarFile) -> None:
        for member in tar.getmembers():
            name = member.name.replace("\\", "/")
            if name.startswith("/") or name.startswith("../") or "/../" in f"/{name}/":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Архив содержит недопустимые пути",
                )

    def _read_metadata(self, archive_path: Path) -> dict:
        for meta_path in (backup_meta_path(archive_path), archive_path.with_suffix(".json")):
            if meta_path.exists():
                try:
                    return json.loads(meta_path.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    continue
        return {}

    def _has_metadata(self, archive_path: Path) -> bool:
        return backup_meta_path(archive_path).exists() or archive_path.with_suffix(".json").exists()

    def _enforce_retention(self, count: int) -> None:
        """Keep the ``count`` newest archives that have metadata.

        Archives without metadata (interrupted writes of older versions) never push complete
        ones out; they go only when older than the oldest kept complete archive.
        """
        stale_before = time.time() - self.STALE_PARTIAL_SECONDS
        for partial in self.backup_root.glob(f".adminpanelaz_*.tar.gz{self.PARTIAL_SUFFIX}"):
            try:
                if partial.stat().st_mtime < stale_before:
                    partial.unlink()
            except OSError:
                pass

        for leftover in self.backup_root.glob(f"{self.SNAPSHOT_TMP_PREFIX}*"):
            try:
                if leftover.stat().st_mtime < stale_before:
                    shutil.rmtree(leftover, ignore_errors=True)
            except OSError:
                pass

        dated: list[tuple[float, str]] = []
        for pattern in (self.ARCHIVE_SUFFIX, self.ENCRYPTED_ARCHIVE_SUFFIX):
            for name in glob.glob(str(self.backup_root / f"*{pattern}")):
                try:
                    if self._read_metadata(Path(name)).get("pinned") is not True:
                        dated.append((os.path.getmtime(name), name))
                except OSError:
                    continue
        dated.sort(reverse=True)
        complete = [(mtime, name) for mtime, name in dated if self._has_metadata(Path(name))]
        if len(complete) <= count:
            return
        oldest_kept = complete[count - 1][0]
        doomed = [name for _, name in complete[count:]]
        doomed += [
            name for mtime, name in dated if mtime < oldest_kept and not self._has_metadata(Path(name))
        ]
        for old in doomed:
            try:
                old_path = Path(old)
                if self._read_metadata(old_path).get("pinned") is True:
                    continue
                os.remove(old)
                backup_meta_path(old_path).unlink(missing_ok=True)
                old_path.with_suffix(".json").unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Backup rotation failed to remove %s: %s", old, exc)
