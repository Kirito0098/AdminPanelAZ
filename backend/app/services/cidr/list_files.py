"""Atomic writes for CIDR list files."""

import os
import tempfile
from pathlib import Path


def write_list_bytes(path: Path, data: bytes) -> None:
    """Write via a sibling temp file so a crash never leaves a truncated list.

    Keeps the mode of an existing file (``644`` for a new one): lists are not secrets, and
    AntiZapret scripts may read them as another user.
    """
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = 0o644
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def write_list_text(path: Path, content: str) -> None:
    write_list_bytes(path, content.encode("utf-8"))
