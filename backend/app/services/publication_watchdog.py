"""Independent systemd recovery process. Do not import panel settings or require a working .env here."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing, contextmanager
from pathlib import Path

from app.services.atomic_file import atomic_write_text
from app.services.process_identity import is_owner_alive

ROOT = Path(__file__).resolve().parents[3]
UNIT = "adminpanelaz-publication.service"
PANEL = "adminpanelaz.service"
JOURNAL = ROOT / "scripts" / "publication-journal.sh"
STATE = Path(os.environ.get("ADMINPANELAZ_STATE_DIR", ROOT / ".runtime")) / "publication"
PENDING = "pending.json"
CONFIRM_SECONDS = 120


def now() -> float:
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def boot_id() -> str:
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


@contextmanager
def locked():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not STATE.is_absolute() or STATE.is_symlink() or STATE.stat().st_mode & 0o077:
        raise RuntimeError("Небезопасный каталог состояния публикации")
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def load() -> dict | None:
    try:
        return json.loads((STATE / PENDING).read_text())
    except FileNotFoundError:
        return None


def save(state: dict, phase: str, **fields) -> None:
    state.update(phase=phase, **fields)
    atomic_write_text(STATE / PENDING, json.dumps(state))


def expired(state: dict) -> bool:
    return state["boot"] != boot_id() or now() >= state["deadline"]


def journal_dir(state: dict) -> Path:
    return STATE / state["operation_id"]


def journal_env(state: dict) -> dict[str, str]:
    return {"APAZ_PUBLISH_JOURNAL": str(journal_dir(state)), "ENV_FILE": str(ROOT / "backend/.env")}


def journal(state: dict, action: str) -> None:
    subprocess.run(["bash", str(JOURNAL), action], env={**os.environ, **journal_env(state)},
                   cwd=ROOT, timeout=180, check=True)


def systemctl(action: str, unit: str = PANEL) -> None:
    subprocess.run(["systemctl", action, unit], timeout=70, check=True, stdout=subprocess.DEVNULL)


def panel_started() -> None:
    """Only a fresh systemd invocation reaching the end of lifespan startup opens the window."""
    invocation = os.environ.get("INVOCATION_ID")
    if not invocation or not load():
        return
    with locked():
        state = load()
        if not state or state["phase"] != "starting" or expired(state) or invocation == state["previous"]:
            return
        save(state, "pending", deadline=now() + CONFIRM_SECONDS)


def _restore_portal(state: dict) -> None:
    if "database" not in state:
        return
    # Open only the original DB, even when the new .env is broken. Never run startup/migrations.
    uri = Path(state["database"]).as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
        if state["old_portal"] is None:
            db.execute("DELETE FROM app_settings WHERE key='portal_domain' AND value=?", (state["portal"],))
        else:
            db.execute(
                "UPDATE app_settings SET value=? WHERE key='portal_domain' AND value=?",
                (state["old_portal"], state["portal"]),
            )


def discard(state: dict) -> None:
    """Caller owns the lock. Remove the decision first so a crash cannot replay without a journal."""
    (STATE / PENDING).unlink()
    if journal_dir(state).exists():
        shutil.rmtree(journal_dir(state))


def _recover(state: dict) -> bool:
    failures = []

    def attempt(name, fn, *args):
        try:
            fn(*args)
            return True
        except Exception as exc:  # noqa: BLE001 - attempt every independent repair, always bring the panel back
            logging.exception("Публикация %s: %s", state["operation_id"], name)
            failures.append(f"{name}: {exc}"[:500])
            return False

    if state["phase"] == "rollback":
        # Stop the whole cgroup, including orphaned setup processes and port listeners.
        if attempt("stop", systemctl, "stop"):
            attempt("journal", journal, state, "rollback")
            attempt("portal", _restore_portal, state)
        # A crash after this checkpoint must never cause another stop on recovery.
        with locked():
            save(state, "restored", failures=failures)
    else:
        failures.extend(state["failures"])
    attempt("reset-failed", systemctl, "reset-failed")
    attempt("start", systemctl, "start")
    if failures:
        with locked():
            save(state, "rollback_failed", failures=failures)
        return False
    return True


def tick() -> bool:
    """Single systemd consumer. Claim decisions under flock, never hold it over a panel stop/start."""
    if not (STATE / PENDING).exists():
        return False
    with locked():
        state = load()
        if not state:
            return False
        phase = state["phase"]
        if phase in {"arming", "armed"}:
            if expired(state) or not is_owner_alive(state["owner"]):
                save(state, "discard")
            elif phase == "arming":
                save(state, "armed")
                return True
            else:
                return True
        elif phase in {"applying", "restart", "starting", "pending"}:
            if expired(state) or (phase == "applying" and not is_owner_alive(state["owner"])):
                save(state, "rollback")
            elif phase == "restart" and now() >= state["restart_at"]:
                save(state, "starting", deadline=now() + 90)
            else:
                return True

    phase = state["phase"]
    if phase == "starting":
        try:
            systemctl("restart")
        except (OSError, subprocess.SubprocessError):
            logging.exception("Не удалось перезапустить панель")
            with locked():
                current = load()
                if current and current["phase"] == "starting":
                    save(current, "rollback")
        return True
    if phase in {"rollback", "restored"}:
        if not _recover(state):
            return False
    elif phase in {"rollback_failed", "commit_failed"}:
        return False
    elif phase == "confirmed":
        try:
            journal(state, "commit")
        except (OSError, subprocess.SubprocessError) as exc:
            logging.exception("Не удалось закрыть журнал публикации %s", state["operation_id"])
            with locked():
                save(state, "commit_failed", failures=[str(exc)[:500]])
            return False
    elif phase != "discard":
        raise RuntimeError(f"Неизвестное состояние публикации: {phase}")
    logging.info("Публикация %s: %s", state["operation_id"], phase)
    with locked():
        if load() == state:
            discard(state)
    return False


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    # Stay resident: systemctl start can otherwise report success just as the idle process exits.
    while True:
        time.sleep(0.5 if tick() else 1)
