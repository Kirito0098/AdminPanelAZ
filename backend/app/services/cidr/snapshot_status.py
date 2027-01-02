"""CIDR snapshot provenance shared by manual and scheduled imports."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from app.services.app_setting_store import _get_setting, _set_setting
from app.services.cidr import snapshot

INSTALLED = "cidr_snapshot_installed"
CHECK = "cidr_snapshot_check"
LAST_ERROR = "cidr_snapshot_error"
RETRY = "cidr_snapshot_retry_at"


def snapshot_info(db: Session) -> dict:
    def read(key: str):
        try:
            raw = json.loads(_get_setting(db, key) or "null")
        except ValueError:
            return None
        return raw if isinstance(raw, dict) else None

    return {
        "installed": read(INSTALLED),
        "check": read(CHECK),
        "last_error": _get_setting(db, LAST_ERROR),
    }


def _checked(db: Session, digest: str | None, error: str | None = None):
    check = {"version": digest, "checked_at": datetime.now(timezone.utc).isoformat(), "error": error}
    _set_setting(db, CHECK, json.dumps(check))


def check_snapshot(db: Session) -> dict:
    db.commit()
    try:
        version = snapshot.latest_checksum(time.monotonic() + 15)
    except (snapshot.SnapshotError, OSError) as exc:
        _checked(db, None, str(exc))
    else:
        _checked(db, version)
    db.commit()
    return snapshot_info(db)


def fetch_snapshot(db: Session, *, triggered_by: str, progress_callback=None) -> dict:
    db.commit()
    if progress_callback:
        progress_callback(5, "Скачивание снимка с GitHub…")
    try:
        with snapshot.snapshot_workdir() as tmp_dir:
            archive = snapshot.download_snapshot(Path(tmp_dir))
            digest = snapshot._sha256_file(archive)
            result = snapshot.import_snapshot(
                db, archive, triggered_by=triggered_by, progress_callback=progress_callback
            )
    except (snapshot.SnapshotError, OSError) as exc:
        db.rollback()
        result = {"success": False, "status": "error", "message": str(exc)}
    result["source"] = "github"
    if result.get("success"):
        installed = {"version": digest, "created_at": result.get("snapshot_created_at"), "status": result["status"]}
        _set_setting(db, INSTALLED, json.dumps(installed))
        _checked(db, digest)
        _set_setting(db, RETRY, "")
    _set_setting(db, LAST_ERROR, "" if result.get("status") == "ok" else result["message"])
    db.commit()
    return result
