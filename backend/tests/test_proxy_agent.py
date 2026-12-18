"""Proxy agent startup tightens sensitive env/key files and discovers them from the repo root."""

from __future__ import annotations

import asyncio
import stat
from pathlib import Path


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_proxy_agent_startup_tightens_env_and_mtls_key(tmp_path, monkeypatch):
    monkeypatch.setenv("PROXY_AGENT_MODE", "dev")
    import proxy_agent.main as proxy_main

    env_file = tmp_path / "backend" / "proxy_agent.env"
    env_file.parent.mkdir(parents=True)
    key_file = tmp_path / "agent.key"
    for path in (env_file, key_file):
        path.write_text("x", encoding="utf-8")
        path.chmod(0o644)
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_SERVER_KEY", str(key_file))
    monkeypatch.setattr(proxy_main, "_agent_sensitive_paths", lambda: [env_file, key_file])
    monkeypatch.setattr(
        "app.services.systemd_refresh.migrate_stale_systemd_units_on_startup",
        lambda *_args, **_kwargs: None,
    )

    async def run():
        async with proxy_main._proxy_agent_lifespan(proxy_main.app):
            pass

    asyncio.run(run())

    assert _mode(env_file) == 0o600
    assert _mode(key_file) == 0o600


def test_proxy_agent_sensitive_paths_include_repo_env_and_key(tmp_path, monkeypatch):
    monkeypatch.setenv("PROXY_AGENT_MODE", "dev")
    import proxy_agent.main as proxy_main

    key_file = tmp_path / "agent.key"
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_SERVER_KEY", str(key_file))
    monkeypatch.setattr("app.services.node_update.resolve_repo_root", lambda: tmp_path)

    paths = [str(path) for path in proxy_main._agent_sensitive_paths()]

    assert str(tmp_path / "backend" / "proxy_agent.env") in paths
    assert str(key_file) in paths