from __future__ import annotations

import concurrent.futures
import importlib
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from proxy_agent.iptables_dest import (
    IptablesApplyError,
    apply_iptables_plan,
    detect_proxy_destination,
    is_proxy_installed,
    plan_destination_rewrite,
    rewrite_destination_rules,
)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "systemd-exec-agent.sh"

QUOTED_FIXTURE = """\
*nat
:PREROUTING ACCEPT [0:0]
:POSTROUTING ACCEPT [0:0]
-A PREROUTING -i wg0 -j ACCEPT
-A PREROUTING -p tcp -m tcp --dport 80 -m comment --comment "az proxy" -j DNAT --to-destination 203.0.113.10:50080
-A PREROUTING -p tcp -m tcp --dport 443 -j DNAT --to-destination 203.0.113.10:50443
-A PREROUTING -j RETURN
-A POSTROUTING -d 203.0.113.10/32 -m comment --comment "az snat" -j SNAT --to-source 198.51.100.1
COMMIT
"""

DOCKER_FIXTURE = """\
*nat
:PREROUTING ACCEPT [0:0]
:POSTROUTING ACCEPT [0:0]
:DOCKER - [0:0]
-A PREROUTING -m addrtype --dst-type LOCAL -j DOCKER
-A DOCKER -p tcp --dport 80 -j DNAT --to-destination 172.17.0.2:80
-A POSTROUTING -s 172.17.0.0/16 ! -o docker0 -j MASQUERADE
COMMIT
"""

OLD_IP = "203.0.113.10"
NEW_IP = "203.0.113.99"


def _proxy_main(monkeypatch):
    monkeypatch.setenv("PROXY_AGENT_MODE", "dev")
    return importlib.import_module("proxy_agent.main")


def test_plan_uses_replace_at_same_position_and_keeps_quoted_comment():
    plan = plan_destination_rewrite(QUOTED_FIXTURE, OLD_IP, NEW_IP)

    assert len(plan) == 3
    first = plan[0]
    assert first[:7] == ["iptables", "-w", "-t", "nat", "-R", "PREROUTING", "2"]
    assert "-D" not in first and "-A" not in first
    assert "az proxy" in first
    assert "203.0.113.99:50080" in first
    assert first.rollback_argv[:7] == ["iptables", "-w", "-t", "nat", "-R", "PREROUTING", "2"]
    assert "203.0.113.10:50080" in first.rollback_argv
    assert plan[1][:7] == ["iptables", "-w", "-t", "nat", "-R", "PREROUTING", "3"]
    assert plan[2][:7] == ["iptables", "-w", "-t", "nat", "-R", "POSTROUTING", "1"]


def test_rewrite_keeps_other_chains_and_quotes():
    rewritten = rewrite_destination_rules(QUOTED_FIXTURE, OLD_IP, NEW_IP)

    assert "-A PREROUTING -i wg0 -j ACCEPT" in rewritten
    assert "-A PREROUTING -j RETURN" in rewritten
    assert '--comment "az proxy"' in rewritten
    assert "--to-destination 203.0.113.99:50080" in rewritten
    assert "-d 203.0.113.99/32" in rewritten
    assert OLD_IP not in rewritten
    assert detect_proxy_destination(rewritten) == NEW_IP


def test_apply_rolls_back_replace_step_to_old_rule_at_same_position():
    plan = plan_destination_rewrite(QUOTED_FIXTURE, OLD_IP, NEW_IP)
    calls: list[list[str]] = []

    def fake_run(argv, **_kwargs):
        calls.append(list(argv))
        if argv == list(plan[1]):
            return SimpleNamespace(returncode=1, stderr="boom", stdout="")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    with pytest.raises(IptablesApplyError):
        apply_iptables_plan(plan, runner=fake_run)

    rollback = calls[-1]
    assert rollback[:7] == ["iptables", "-w", "-t", "nat", "-R", "PREROUTING", "2"]
    assert "--to-destination" in rollback
    assert f"{OLD_IP}:50080" in rollback


def test_docker_dnat_is_not_detected_or_rewritten():
    assert is_proxy_installed(DOCKER_FIXTURE) is False
    assert detect_proxy_destination(DOCKER_FIXTURE) is None
    assert rewrite_destination_rules(DOCKER_FIXTURE, "172.17.0.2", NEW_IP) == DOCKER_FIXTURE
    assert plan_destination_rewrite(DOCKER_FIXTURE, "172.17.0.2", NEW_IP) == []


def test_foreign_chain_dnat_does_not_make_proxy_installed():
    rules = """\
*nat
-A DOCKER -p tcp --dport 80 -j DNAT --to-destination 172.17.0.2:80
COMMIT
"""
    assert is_proxy_installed(rules) is False
    assert detect_proxy_destination(rules) is None


def _fake_destination_env(monkeypatch, proxy_main, rules):
    monkeypatch.setattr(proxy_main, "_run_iptables_save_nat", lambda: rules)
    monkeypatch.setattr(proxy_main, "_persist_nat_rules", lambda: (True, None))
    monkeypatch.setattr(proxy_main, "_apply_iptables_plan", lambda _plan: None)


def test_same_destination_still_persists_and_returns_warning(monkeypatch):
    proxy_main = _proxy_main(monkeypatch)
    monkeypatch.setattr(proxy_main, "_run_iptables_save_nat", lambda: QUOTED_FIXTURE)
    monkeypatch.setattr(proxy_main, "_persist_nat_rules", lambda: (False, "не сохранено"))
    monkeypatch.setattr(proxy_main, "_apply_iptables_plan", lambda _plan: None)

    result = proxy_main.proxy_destination(proxy_main.DestinationBody(destination_ip=OLD_IP), None)

    assert result["destination_ip"] == OLD_IP
    assert result["persisted"] is False
    assert result["warn"] == "не сохранено"


def test_concurrent_destination_puts_are_serialized(monkeypatch):
    proxy_main = _proxy_main(monkeypatch)
    state = {"rules": QUOTED_FIXTURE, "active": 0, "max_active": 0}
    guard = threading.Lock()

    def enter():
        with guard:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])

    def leave():
        with guard:
            state["active"] -= 1

    def fake_save():
        enter()
        try:
            time.sleep(0.03)
            return state["rules"]
        finally:
            leave()

    def fake_apply(plan):
        enter()
        try:
            time.sleep(0.05)
            joined = " ".join(plan[0])
            match = re.search(r"203\.0\.113\.(?:99|88)", joined)
            if match is None:
                raise AssertionError(joined)
            new_ip = match.group(0)
            old_ip = detect_proxy_destination(state["rules"])
            state["rules"] = rewrite_destination_rules(state["rules"], old_ip, new_ip)
        finally:
            leave()

    monkeypatch.setattr(proxy_main, "_run_iptables_save_nat", fake_save)
    monkeypatch.setattr(proxy_main, "_apply_iptables_plan", fake_apply)
    monkeypatch.setattr(proxy_main, "_persist_nat_rules", lambda: (True, None))

    def call(ip):
        return proxy_main.proxy_destination(proxy_main.DestinationBody(destination_ip=ip), None)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(call, "203.0.113.99"), pool.submit(call, "203.0.113.88")]
        results = [future.result(timeout=5) for future in futures]

    assert state["max_active"] == 1
    assert all(result["persisted"] is True for result in results)
    assert detect_proxy_destination(state["rules"]) in {"203.0.113.99", "203.0.113.88"}


def test_proxy_agent_rejects_non_ascii_key_without_500(monkeypatch):
    proxy_main = _proxy_main(monkeypatch)
    client = TestClient(proxy_main.app, raise_server_exceptions=False)

    response = client.get("/health", headers=[(b"X-Node-Key", b"\xe4\xe4\xe4")])

    assert response.status_code == 401
    assert response.json()["detail"] == "Неверный API-ключ узла"


def test_proxy_agent_docs_and_openapi_are_disabled(monkeypatch):
    proxy_main = _proxy_main(monkeypatch)
    client = TestClient(proxy_main.app, raise_server_exceptions=False)

    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_proxy_agent_health_listen_tls_is_fixed_at_startup(monkeypatch, tmp_path):
    proxy_main = _proxy_main(monkeypatch)
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_ENABLED", True)
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_SERVER_CERT", str(tmp_path / "agent.crt"))
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_SERVER_KEY", str(tmp_path / "agent.key"))
    monkeypatch.setattr(proxy_main, "PROXY_AGENT_MTLS_CA_CERT", str(tmp_path / "ca.crt"))
    monkeypatch.setattr(proxy_main, "_agent_sensitive_paths", lambda: [])
    monkeypatch.setattr(
        "app.services.systemd_refresh.migrate_stale_systemd_units_on_startup",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(proxy_main.app.state, "listen_tls", None, raising=False)
    headers = {"X-Node-Key": proxy_main.PROXY_AGENT_API_KEY}

    with TestClient(proxy_main.app) as client:
        assert client.get("/health", headers=headers).json()["listen_tls"] is False
        for name in ("agent.crt", "agent.key", "ca.crt"):
            (tmp_path / name).write_text(name, encoding="utf-8")
        assert client.get("/health", headers=headers).json()["listen_tls"] is False

    with TestClient(proxy_main.app) as client:
        assert client.get("/health", headers=headers).json()["listen_tls"] is True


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
