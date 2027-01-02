"""Install validated, locally staged GeoLite2 releases without credentials in the panel."""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import shutil
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import geoip2.database
import geoip2.errors
from fastapi import HTTPException
from maxminddb.errors import InvalidDatabaseError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import SessionLocal
from app.services.action_log import log_action
from app.services.admin_action_context import AdminActor, audit_admin_action
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.atomic_file import atomic_move_into_place
from app.services.background_gate import run_long_background_step
from app.services.ip_geo import _resolve_geoip_path

_KEY = "geoip_update_schedule"
_EDITIONS = ("GeoLite2-City", "GeoLite2-ASN")
logger = logging.getLogger(__name__)


def _paths() -> tuple[Path, Path, Path]:
    cfg = get_settings()
    city = _resolve_geoip_path(Path(cfg.geoip_city_mmdb_path))
    asn = _resolve_geoip_path(Path(cfg.geoip_asn_mmdb_path))
    return city, asn, city.parent / "incoming"


def schedule(db: Session) -> dict:
    value = json.loads(_get_setting(db, _KEY) or "{}")
    incoming = str(_paths()[2])
    if value.get("incoming", incoming) != incoming:
        # A previous directory's check must not offer an update for the new source.
        value = {k: value[k] for k in ("period", "next_check") if k in value}
    return {"period": 0, "next_check": None, "last_check": None, "result": None, **value, "incoming": incoming}


def change_schedule(db: Session, actor: AdminActor, period: int) -> dict:
    current = schedule(db)
    current["period"] = period
    current["next_check"] = int(time.time()) + period * 86400 if period else None
    _set_setting(db, _KEY, json.dumps(current), commit=True)
    label = f"каждые {period} дн." if period else "только вручную"
    audit_admin_action(db, actor, "geoip_schedule", f"Расписание GeoIP · {label}")
    return current


class InvalidRelease(ValueError):
    pass


def _version(path: Path, edition: str) -> int:
    try:
        with geoip2.database.Reader(str(path)) as reader:
            meta = reader.metadata()
            if meta.database_type != edition or not 0 < meta.build_epoch <= time.time() + 86400:
                raise InvalidRelease(f"Проверьте тип и дату сборки {edition}.")
            try:
                (reader.city if edition == "GeoLite2-City" else reader.asn)("1.1.1.1")
            except geoip2.errors.AddressNotFoundError:
                pass
            return meta.build_epoch
    except InvalidRelease:
        raise
    except (InvalidDatabaseError, OSError, TypeError, KeyError, ValueError, geoip2.errors.GeoIP2Error) as exc:
        raise InvalidRelease(f"Не удалось прочитать {edition}. Проверьте файл MMDB.") from exc


def _install(paths: tuple[Path, Path], incoming: Path, apply: bool) -> tuple[bool, str]:
    if paths[0].resolve() == paths[1].resolve() or any(p.is_symlink() for p in paths):
        raise InvalidRelease("Для обновления нужны два разных файла без символических ссылок.")
    updates = []
    for path, edition in zip(paths, _EDITIONS, strict=True):
        src = incoming / (edition + ".mmdb")
        if src.is_symlink() or not src.is_file() or src.resolve() in {p.resolve() for p in paths}:
            raise InvalidRelease(f"Поместите {src.name} в папку входящих файлов.")
        new = _version(src, edition)
        old = 0
        if path.is_file():
            try:
                old = _version(path, edition)
            except InvalidRelease:
                pass  # Replace an unreadable local database with a validated one.
        if new < old:
            raise InvalidRelease(f"Версия {edition} во входящих файлах старее установленной.")
        if new > old:
            updates.append((path, src, edition, new))
    if not updates:
        return False, "Установлены актуальные версии из входящей папки."
    if not apply:
        return True, "Доступно обновление · " + ", ".join(item[2] for item in updates)
    with ExitStack() as stack:
        prepared = []
        for path, src, edition, version in updates:
            path.parent.mkdir(parents=True, exist_ok=True)
            folder = Path(stack.enter_context(TemporaryDirectory(dir=path.parent, prefix=".tmp_geoip_")))
            staged = folder / "next"
            if src.stat().st_size > 512 * 1024**2:
                raise InvalidRelease("Размер файла GeoIP превышает 512 МБ.")
            shutil.copyfile(src, staged)
            if _version(staged, edition) != version:
                raise InvalidRelease("Входящие файлы изменились. Повторите проверку.")
            backup = folder / "previous" if path.exists() else None
            if backup:
                os.link(path, backup)
            prepared.append((path, staged, backup))
        replaced = []
        try:
            for path, staged, backup in prepared:
                atomic_move_into_place(staged, path)
                replaced.append((path, backup))
        except OSError:
            for path, backup in reversed(replaced):
                if backup:
                    os.replace(backup, path)
                else:
                    path.unlink(missing_ok=True)
            raise
    return False, "Базы GeoIP обновлены."


def check(db: Session, actor: AdminActor | None, apply: bool) -> dict:
    city, asn, incoming = _paths()
    now = int(time.time())
    available = failed = False
    try:
        if not incoming.is_dir():
            raise InvalidRelease("Создайте входящую папку и поместите в неё GeoLite2-City.mmdb и GeoLite2-ASN.mmdb.")
        with (city.parent / ".geoip-update.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise HTTPException(409, "Проверка GeoIP уже выполняется.") from exc
            available, message = _install((city, asn), incoming, apply)
    except InvalidRelease as exc:
        failed, message = True, str(exc)
    except OSError:
        failed, message = True, "Не удалось обновить GeoIP. Проверьте права на каталоги и свободное место."
    current = schedule(db)
    current.update(last_check=now, result=message, failed=failed, available=available)
    if actor is None and current["period"]:
        current["next_check"] = now + current["period"] * 86400
    _set_setting(db, _KEY, json.dumps(current), commit=True)
    action = "geoip_update" if apply else "geoip_check"
    if failed:
        action += "_failed"
    if actor is None:
        log_action(db, action=action, details="GeoIP · " + message)
    else:
        audit_admin_action(db, actor, action, "GeoIP · " + message)
    return current


def _tick() -> None:
    with SessionLocal() as db:
        state = schedule(db)
        if state["period"] and state["next_check"] and state["next_check"] <= time.time():
            db.rollback()
            check(db, None, True)


async def geoip_loop() -> None:
    while True:
        try:
            await run_long_background_step(_tick)
        except Exception:  # noqa: BLE001 - unrelated workers must continue after a storage or database failure
            logger.exception("GeoIP update check failed")
        await asyncio.sleep(300)
