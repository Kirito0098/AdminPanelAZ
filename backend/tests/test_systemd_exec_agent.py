from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "systemd-exec-agent.sh"


@pytest.mark.parametrize("flag", ["1", "YES", "True"])
@pytest.mark.parametrize("mode,prefix,component,app", [
    ("strict", "NODE_AGENT", "node", "node_agent.main:app"),
    ("lenient", "PROXY_AGENT", "proxy", "proxy_agent.main:app"),
])
def test_systemd_exec_agent_accepts_same_mtls_flag_spellings(monkeypatch, tmp_path, flag, mode, prefix, component, app):
    result = _run_exec_agent(
        monkeypatch,
        tmp_path,
        prefix=prefix,
        component=component,
        app=app,
        mode=mode,
        flag=flag,
        certs=True,
    )

    assert result.returncode == 0, result.stderr
    assert "--ssl-certfile" in result.stdout
    assert "--ssl-cert-reqs 2" in result.stdout


def test_systemd_exec_agent_strict_still_fails_closed_without_certs(monkeypatch, tmp_path):
    result = _run_exec_agent(
        monkeypatch,
        tmp_path,
        prefix="NODE_AGENT",
        component="node",
        app="node_agent.main:app",
        mode="strict",
        flag="YES",
        certs=False,
    )

    assert result.returncode == 1
    assert "сертификатов нет" in result.stderr


def test_systemd_exec_agent_lenient_logs_actual_flag_without_certs(monkeypatch, tmp_path):
    result = _run_exec_agent(
        monkeypatch,
        tmp_path,
        prefix="PROXY_AGENT",
        component="proxy",
        app="proxy_agent.main:app",
        mode="lenient",
        flag="YES",
        certs=False,
    )

    assert result.returncode == 0, result.stderr
    assert "--ssl-certfile" not in result.stdout
    assert "PROXY_AGENT_MTLS_ENABLED=YES" in result.stderr


def _run_exec_agent(monkeypatch, tmp_path, *, prefix: str, component: str, app: str, mode: str, flag: str, certs: bool):
    root = tmp_path / "repo"
    uvicorn = root / "backend" / ".venv" / "bin" / "uvicorn"
    uvicorn.parent.mkdir(parents=True)
    uvicorn.write_text("#!/usr/bin/env bash\nprintf 'ARGV:%s\\n' \"$*\"\n", encoding="utf-8")
    uvicorn.chmod(0o755)
    cert_dir = tmp_path / "mtls"
    cert_dir.mkdir()
    if certs:
        for name in ("agent.crt", "agent.key", "ca.crt"):
            (cert_dir / name).write_text(name, encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "ROOT_DIR": str(root),
            f"{prefix}_MTLS_ENABLED": flag,
            f"{prefix}_MTLS_SERVER_CERT": str(cert_dir / "agent.crt"),
            f"{prefix}_MTLS_SERVER_KEY": str(cert_dir / "agent.key"),
            f"{prefix}_MTLS_CA_CERT": str(cert_dir / "ca.crt"),
            f"{prefix}_API_KEY": "x" * 32,
        }
    )
    command = (
        f'source "{SCRIPT}"; '
        f"systemd_exec_agent {component} {app} {prefix} 0.0.0.0 9101 {mode}"
    )
    return subprocess.run(
        ["bash", "-c", command],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )