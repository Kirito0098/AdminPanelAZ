"""Streamed archive imports for the node agent: archives are read from a temp file, never RAM."""

from __future__ import annotations

import shutil
import tarfile
import tempfile
import zlib
from collections.abc import Callable
from pathlib import Path

from fastapi import HTTPException, status

from app.services import antizapret as antizapret_lib
from app.services import awg2 as awg2_lib

_EMPTY_AWG2_STATE_MESSAGE = (
    "На primary нет состояния AZ-AWG2 (пустые конфиги сервера или клиентов). "
    "Создайте клиентов или дождитесь завершения установки на primary и повторите синхронизацию."
)


def _extract_to_staging(
    archive_path: str,
    parent: Path,
    select: Callable[[str], bool],
    what: str,
) -> tuple[Path, bool]:
    if Path(archive_path).stat().st_size == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Пустой архив {what}")
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".import-", dir=parent))
    has_any_file = False
    try:
        with tarfile.open(archive_path, mode="r|gz") as archive:
            for member in archive:
                if member.isfile():
                    has_any_file = True
                if not select(member.name):
                    continue
                archive.extract(member, path=staging, filter="data")
    except (tarfile.TarError, EOFError, zlib.error, OSError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Архив {what} повреждён или не распаковывается ({exc}) — текущие файлы не изменены",
        ) from exc
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return staging, has_any_file


def import_easyrsa3_from_path(archive_path: str) -> None:
    root = antizapret_lib.EASYRSA3_ROOT
    staging, _ = _extract_to_staging(
        archive_path,
        root.parent,
        lambda name: name == "easyrsa3" or name.startswith("easyrsa3/"),
        "easyrsa3",
    )
    try:
        extracted = staging / "easyrsa3"
        if not extracted.is_dir():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Архив easyrsa3 не содержит каталог easyrsa3 — текущий PKI не изменён",
            )
        with antizapret_lib.stashed([root]):
            antizapret_lib._install_staged(extracted, root)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _replace_client_profile_dirs(
    service,
    archive_path: str,
    subdirs: tuple[str, ...],
    *,
    what: str,
    missing_detail: str,
) -> None:
    client_dir = Path(service.client_dir)
    prefixes = tuple(f"client/{sub}" for sub in subdirs)
    staging, archive_has_any_file = _extract_to_staging(
        archive_path,
        client_dir,
        lambda name: name in prefixes or name.startswith(tuple(f"{prefix}/" for prefix in prefixes)),
        what,
    )
    try:
        extracted = staging / "client"
        has_profile_files = any(
            path.is_file() for sub in subdirs for path in (extracted / sub).rglob("*")
        )
        # An archive with no file members at all is the valid "zero profiles" export
        # (last client deleted): clear the target dirs. An archive carrying only
        # unrelated members is still rejected so a wrong upload cannot wipe profiles.
        if not has_profile_files and archive_has_any_file:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=missing_detail)
        with antizapret_lib.stashed([client_dir / sub for sub in subdirs]):
            for sub in subdirs:
                if (extracted / sub).is_dir():
                    antizapret_lib._install_staged(extracted / sub, client_dir / sub)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def import_wireguard_profiles_from_path(service, archive_path: str) -> None:
    _replace_client_profile_dirs(
        service,
        archive_path,
        antizapret_lib.WIREGUARD_CLIENT_PROFILE_DIRS,
        what="профилей WireGuard",
        missing_detail="Архив профилей WireGuard не содержит файлов client/wireguard или client/amneziawg",
    )


def import_openvpn_profiles_from_path(service, archive_path: str) -> None:
    _replace_client_profile_dirs(
        service,
        archive_path,
        (antizapret_lib.OPENVPN_CLIENT_PROFILE_DIR,),
        what="профилей OpenVPN",
        missing_detail="Архив профилей OpenVPN не содержит файлов client/openvpn",
    )


def import_awg2_state_archive_from_path(archive_path: str) -> None:
    if Path(archive_path).stat().st_size == 0:
        raise ValueError(_EMPTY_AWG2_STATE_MESSAGE)
    awg2_lib._ensure_replica_installed()
    with tempfile.TemporaryDirectory(prefix="awg2-import-") as temp_dir:
        temp_root = Path(temp_dir)
        with tarfile.open(archive_path, mode="r|gz") as archive:
            for member in archive:
                archive.extract(member, path=temp_root, filter="data")
        awg2_lib._replace_awg2_snapshot(
            source_amnezia=temp_root / "amneziawg",
            source_clients=temp_root / "clients",
            source_expiry=temp_root / "awgstate" / "expiry.tsv",
        )


def import_awg2_narrow_backup_from_path(archive_path: str) -> None:
    if Path(archive_path).stat().st_size == 0:
        raise ValueError("empty AWG2 backup")
    awg2_lib._ensure_replica_installed()
    with tempfile.TemporaryDirectory(prefix="awg2-backup-restore-") as temp_dir:
        temp_root = Path(temp_dir)
        with tarfile.open(archive_path, mode="r|gz") as archive:
            for member in archive:
                awg2_lib._validate_narrow_backup_members([member])
                archive.extract(member, path=temp_root, filter="data")
        manifest_kind = awg2_lib._read_manifest_kind(temp_root / "MANIFEST")
        if manifest_kind != awg2_lib.AWG2_NARROW_BACKUP_KIND:
            raise ValueError(
                f"AWG2 backup MANIFEST kind must be {awg2_lib.AWG2_NARROW_BACKUP_KIND}"
            )
        awg2_lib._replace_awg2_snapshot(
            source_amnezia=temp_root / "amneziawg",
            source_clients=temp_root / "clients",
            source_expiry=temp_root / "awgstate" / "expiry.tsv",
        )
