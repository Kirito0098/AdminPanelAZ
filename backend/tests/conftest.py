import atexit
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

import bcrypt
import pytest
from sqlalchemy.orm import sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

# Tests run on the production host: these files hold its live secrets and settings.
_LIVE_ENV_FILES = frozenset(
    (BACKEND_ROOT / name).resolve() for name in (".env", "node_agent.env", "proxy_agent.env")
)


# Read at import; the defaults are the client lock, the ban list and the firewall of the live server.
_TEST_STATE_DIR = tempfile.mkdtemp(prefix="adminpanel-tests-")
atexit.register(shutil.rmtree, _TEST_STATE_DIR, ignore_errors=True)
os.environ["AWG2_CLIENT_LOCK"] = os.path.join(_TEST_STATE_DIR, "awg-client.lock")
os.environ["ANTIZAPRET_CLIENT_LOCK"] = os.path.join(_TEST_STATE_DIR, "client-sh.lock")
os.environ["SCANNER_BLOCKS_FILE"] = os.path.join(_TEST_STATE_DIR, "scanner_blocks.json")
os.environ["NODE_AGENT_MTLS_DIR"] = os.path.join(_TEST_STATE_DIR, "mtls")
os.environ["IP_SCANNER_FIREWALL_DRY_RUN"] = "true"
# A test that forgets to replace SessionLocal must fail on an empty base, not write to the live one.
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_STATE_DIR}/adminpanel.db"
os.environ["CIDR_DATABASE_URL"] = f"sqlite:///{_TEST_STATE_DIR}/cidr.db"


def _sessions_like_production() -> None:
    """Default every test sessionmaker to ``autoflush=False``, as ``app.database.SessionLocal`` has it.

    With autoflush on, tests miss a whole class of bugs: a row added twice, a query that does not see
    the pending change.
    """
    original = sessionmaker.__init__

    def init(self, *args, **kwargs):
        kwargs.setdefault("autoflush", False)
        original(self, *args, **kwargs)

    sessionmaker.__init__ = init


_sessions_like_production()


def _cheap_bcrypt() -> None:
    """Hash test passwords at the lowest cost; production keeps the library default."""
    original = bcrypt.gensalt
    bcrypt.gensalt = lambda rounds=4, prefix=b"2b": original(rounds, prefix)


_cheap_bcrypt()


def _refuse_live(path) -> None:
    if Path(path).resolve() in _LIVE_ENV_FILES:
        raise AssertionError(f"test tried to write live {path}; point it at tmp_path")


@pytest.fixture(autouse=True)
def _refuse_live_env_writes(monkeypatch):
    from app.services import atomic_file
    from app.services.env_file import EnvFileService

    real_write = atomic_file.atomic_write_bytes
    real_exclusive = EnvFileService._exclusive

    def guarded_write(path, data):
        _refuse_live(path)
        return real_write(path, data)

    @contextmanager
    def guarded_exclusive(self):
        _refuse_live(self.env_file_path)
        with real_exclusive(self):
            yield

    monkeypatch.setattr(atomic_file, "atomic_write_bytes", guarded_write)
    monkeypatch.setattr(EnvFileService, "_exclusive", guarded_exclusive)


# Tests run on the production host: a hard-coded system path in the code under test
# must fail the test, not overwrite the live PKI or VPN configs.
_PROTECTED_ROOTS = ("/etc", "/root/antizapret")


def _is_protected(path) -> bool:
    if isinstance(path, int):
        return False
    try:
        real = os.path.realpath(os.fspath(path))
    except TypeError:
        return False
    return any(real == root or real.startswith(root + "/") for root in _PROTECTED_ROOTS)


def _refuse_system(*paths) -> None:
    for path in paths:
        if path is not None and _is_protected(path):
            raise AssertionError(f"test tried to modify host path {path}; point it at tmp_path")


@pytest.fixture(autouse=True)
def _refuse_host_system_writes(monkeypatch):
    import builtins
    import io
    import shutil
    import tarfile

    def wrap(owner, name, pick):
        real = getattr(owner, name)

        def guarded(*args, **kwargs):
            _refuse_system(*pick(*args, **kwargs))
            return real(*args, **kwargs)

        monkeypatch.setattr(owner, name, guarded)

    def open_targets(file, mode="r", *args, **kwargs):
        return (file,) if any(flag in mode for flag in "wax+") else ()

    wrap(builtins, "open", open_targets)
    wrap(io, "open", open_targets)
    for name in ("mkdir", "rmdir", "unlink", "remove"):
        wrap(os, name, lambda path, *a, **k: (path,))
    for name in ("rename", "replace"):
        wrap(os, name, lambda src, dst, *a, **k: (src, dst))
    wrap(shutil, "rmtree", lambda path, *a, **k: (path,))
    for name in ("copy", "copy2", "copyfile", "copytree", "move"):
        wrap(shutil, name, lambda src, dst, *a, **k: (dst,))
    wrap(tarfile.TarFile, "extract", lambda self, member, path="", *a, **k: (path or ".",))
    wrap(tarfile.TarFile, "extractall", lambda self, path=".", *a, **k: (path,))


@pytest.fixture
def no_full_read(monkeypatch):
    """Fail when an uploaded archive or a raw request body is read into memory as a whole."""
    import tempfile

    from starlette.requests import Request

    real_read = tempfile.SpooledTemporaryFile.read

    def forbidden(*_args, **_kwargs):
        raise AssertionError("the upload must not be read into memory as a whole")

    def chunked_read(self, size=-1, *_args):
        if size is None or not 0 < size <= 4 * 1024 * 1024:
            forbidden()
        return real_read(self, size)

    monkeypatch.setattr("fastapi.UploadFile.read", forbidden)
    monkeypatch.setattr(Request, "body", forbidden)
    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "read", chunked_read)


@pytest.fixture
def cidr_task_store(tmp_path, monkeypatch):
    """CIDR tasks in a real SQLite file, as in production; returns the session factory."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base
    from app.services import background_tasks
    from app.services.cidr import cidr_tasks

    engine = create_engine(
        f"sqlite:///{tmp_path / 'cidr-tasks.db'}", connect_args={"check_same_thread": False, "timeout": 30}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(background_tasks, "SessionLocal", factory)
    for task_id in list(cidr_tasks._CANCEL_REQUESTED):
        cidr_tasks.clear_cancel(task_id)
    yield factory
    engine.dispose()


@pytest.fixture(autouse=True)
def _node_js_present(monkeypatch):
    """Тесты обновления не зависят от того, стоит ли Node.js на машине, где они идут."""
    from app.services import system_update

    monkeypatch.setattr(system_update, "local_build_node_error", lambda: None)
