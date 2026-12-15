import os
import subprocess

from app.services.openvpn_ban_hook import (
    MIRROR_FILENAME,
    build_ban_check_block,
    ensure_openvpn_ban_check,
)


def test_unreadable_source_keeps_existing_mirror(tmp_path):
    az = tmp_path / "antizapret"
    (az / "config" / "banned_clients").mkdir(parents=True)
    server_dir = tmp_path / "server"
    script = server_dir / "scripts" / "client-connect.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    mirror = server_dir / MIRROR_FILENAME
    mirror.write_text("alice\n", encoding="utf-8")

    result = ensure_openvpn_ban_check(az, client_connect_paths=(script,))

    assert result["success"] is False
    assert mirror.read_text(encoding="utf-8") == "alice\n"


def _sh_env(**extra: str) -> dict[str, str]:
    env = {**os.environ}
    env.update(extra)
    return env


def test_ban_check_block_quotes_hostile_mirror_path(tmp_path):
    sentinel = tmp_path / "pwned"
    hostile_path = tmp_path / f'mirror"; touch {sentinel}; echo "'

    block = build_ban_check_block(hostile_path)
    result = subprocess.run(
        ["/bin/sh", "-c", block],
        capture_output=True,
        text=True,
        env=_sh_env(common_name="alice"),
        check=False,
    )

    assert not sentinel.exists()
    assert result.returncode == 0, result.stderr


def test_ban_check_block_keeps_ban_decision_for_safe_path(tmp_path):
    mirror = tmp_path / MIRROR_FILENAME
    mirror.write_text("alice\n", encoding="utf-8")
    block = build_ban_check_block(mirror)

    banned = subprocess.run(
        ["/bin/sh", "-c", block],
        capture_output=True,
        text=True,
        env=_sh_env(common_name="alice"),
        check=False,
    )
    clean = subprocess.run(
        ["/bin/sh", "-c", block],
        capture_output=True,
        text=True,
        env=_sh_env(common_name="bob"),
        check=False,
    )

    assert banned.returncode == 1
    assert "is banned" in banned.stderr
    assert clean.returncode == 0
