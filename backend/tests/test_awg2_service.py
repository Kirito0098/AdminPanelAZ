from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.services import awg2


@pytest.mark.parametrize("ports", [
    (1023, 65535), (65536, 1024), (12000, None), (None, 12000),
    (12000, 12000), (52443, 21000), (21000, 22000),
])
def test_install_rejects_bad_ports_before_launch(tmp_path, monkeypatch, ports):
    monkeypatch.setattr(awg2, "AWG2_INSTALL_LOCK", tmp_path / "lock")
    monkeypatch.setattr(awg2, "AWG2_SERVICES_ENV", tmp_path / "services.env")
    monkeypatch.setattr(awg2, "base_installed", lambda: True)
    monkeypatch.setattr(awg2, "is_awg2_installed", lambda: False)
    monkeypatch.setattr(awg2, "_udp_port_free", lambda port: port != 22000)
    with patch.object(awg2.subprocess, "Popen") as launch:
        events = list(awg2.iter_install_stream_events("install", az_port=ports[0], vpn_port=ports[1]))
        assert [e["event"] for e in events] == ["error"]
        launch.assert_not_called()


@pytest.mark.parametrize("ports,expected", [((None, None), "20001,20002"), ((1024, 65535), "1024,65535")])
def test_install_pins_free_ports_and_verifies_update(tmp_path, monkeypatch, ports, expected):
    env = tmp_path / "services.env"
    monkeypatch.setattr(awg2, "AWG2_INSTALL_LOCK", tmp_path / "lock")
    monkeypatch.setattr(awg2, "AWG2_SERVICES_ENV", env)
    monkeypatch.setattr(awg2, "base_installed", lambda: True)
    monkeypatch.setattr(awg2, "is_awg2_installed", lambda: False)
    monkeypatch.setattr(awg2, "_udp_port_free", lambda port: port != 20000)
    choices = iter([32443, 0, 1, 1, 2])
    monkeypatch.setattr(awg2.secrets, "randbelow", lambda _: next(choices))
    az, vpn = expected.split(",")
    with patch.object(awg2.subprocess, "Popen") as launch:
        proc = launch.return_value
        proc.stdout.readline.return_value = ""
        proc.poll.return_value = proc.returncode = 0
        proc.poll.side_effect = lambda: env.write_text(f"AZ_PORT={az}\nVPN_PORT={vpn}\n") and 0
        events = list(awg2.iter_install_stream_events("install", az_port=ports[0], vpn_port=ports[1]))
        assert events[-1]["success"]
        assert launch.call_args.args[0][-2:] == ["--awg-ports", expected]
        proc.poll.side_effect = None
        assert list(awg2.iter_install_stream_events("install"))[-1]["event"] == "error"
        assert list(awg2.iter_install_stream_events("update", az_port=1234, vpn_port=2345))[-1]["event"] == "error"
        assert launch.call_count == 1
        assert list(awg2.iter_install_stream_events("update"))[-1]["success"]
        assert launch.call_args.args[0][4:] == ["--update"]
        proc.poll.side_effect = lambda: env.write_text("AZ_PORT=5555\nVPN_PORT=6666\n") and 0
        assert list(awg2.iter_install_stream_events("update"))[-1]["event"] == "error"


def test_add_client_runs_both_tunnels_and_rolls_back(tmp_path: Path):
    bin_path = tmp_path / "awg-client"
    bin_path.write_text("#!/bin/sh\n")
    bin_path.chmod(0o755)
    overlay = tmp_path / "overlay"
    overlay.mkdir()
    (overlay / "clients").mkdir()
    amnezia = tmp_path / "amnezia"
    amnezia.mkdir()
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        result = MagicMock()
        result.returncode = 0
        result.stdout = "ok"
        result.stderr = ""
        add_calls = [c for c in calls if "add" in c]
        if len(add_calls) == 2:
            result.returncode = 1
            result.stderr = "boom"
        return result

    with (
        patch.object(awg2, "AWG2_CLIENT_BIN", bin_path),
        patch.object(awg2, "AWG2_OVERLAY_DIR", overlay),
        patch.object(awg2, "AWG2_CLIENT_DIR", overlay / "clients"),
        patch.object(awg2, "AWG2_AMNEZIA_DIR", amnezia),
        patch.object(awg2, "AWG2_CLIENT_LOCK", tmp_path / "lock"),
        patch("app.services.awg2.subprocess.run", side_effect=fake_run),
    ):
        svc = awg2.Awg2Service()
        with pytest.raises(RuntimeError, match="boom"):
            svc.add_client("ivan")
    assert any(c[-3:] == ["add", "ivan", "antizapret"] or c[-3:] == ["add", "ivan", "vpn"] for c in calls)
    assert any(c[-3:] == ["del", "ivan", "antizapret"] for c in calls)


def test_add_client_rolls_back_orphan_conf_when_first_tunnel_fails(tmp_path: Path):
    """If awg-client writes conf then dies (e.g. QR overflow), still delete it."""
    bin_path = tmp_path / "awg-client"
    bin_path.write_text("#!/bin/sh\n")
    bin_path.chmod(0o755)
    overlay = tmp_path / "overlay"
    clients = overlay / "clients"
    (clients / "antizapret").mkdir(parents=True)
    amnezia = tmp_path / "amnezia"
    amnezia.mkdir()
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        result = MagicMock()
        result.returncode = 0
        result.stdout = "ok"
        result.stderr = ""
        if "add" in cmd and "antizapret" in cmd:
            (clients / "antizapret" / "antizapret-ivan-am.conf").write_text("[Interface]\n")
            result.returncode = 1
            result.stderr = "DataOverflowError"
        return result

    with (
        patch.object(awg2, "AWG2_CLIENT_BIN", bin_path),
        patch.object(awg2, "AWG2_OVERLAY_DIR", overlay),
        patch.object(awg2, "AWG2_CLIENT_DIR", clients),
        patch.object(awg2, "AWG2_AMNEZIA_DIR", amnezia),
        patch.object(awg2, "AWG2_CLIENT_LOCK", tmp_path / "lock"),
        patch("app.services.awg2.subprocess.run", side_effect=fake_run),
    ):
        svc = awg2.Awg2Service()
        with pytest.raises(RuntimeError, match="DataOverflowError"):
            svc.add_client("ivan")

    assert any(c[-3:] == ["del", "ivan", "antizapret"] for c in calls)
    assert not any(c[-3:] == ["add", "ivan", "vpn"] for c in calls)


def test_read_profile_file_allows_awg2_root_and_blocks_outside(tmp_path: Path):
    clients = tmp_path / "clients"
    conf = clients / "antizapret" / "antizapret-ivan-am.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("[Interface]\n")
    outside = tmp_path / "elsewhere" / "ivan.conf"
    outside.parent.mkdir(parents=True)
    outside.write_text("blocked\n")
    with patch.object(awg2, "AWG2_CLIENT_DIR", clients):
        svc = awg2.Awg2Service()
        assert svc.read_profile_file(str(conf)) == "[Interface]\n"
        with pytest.raises(HTTPException) as exc:
            svc.read_profile_file(str(outside))
    assert exc.value.status_code == 403


@pytest.mark.parametrize("on_disk_before", [True, False], ids=["name-taken", "parallel-create"])
def test_add_client_never_deletes_client_it_did_not_create(tmp_path: Path, on_disk_before: bool):
    bin_path = tmp_path / "awg-client"
    bin_path.write_text("#!/bin/sh\n")
    bin_path.chmod(0o755)
    clients = tmp_path / "overlay" / "clients"
    conf = clients / "antizapret" / "antizapret-ivan-am.conf"
    conf.parent.mkdir(parents=True)
    amnezia = tmp_path / "amnezia"
    amnezia.mkdir()
    if on_disk_before:
        conf.write_text("[Interface]\n")
    calls: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        calls.append(list(cmd))
        conf.write_text("[Interface]\n")
        return MagicMock(returncode=1, stdout="", stderr="Клиент 'ivan' (antizapret) уже существует")

    with (
        patch.object(awg2, "AWG2_CLIENT_BIN", bin_path),
        patch.object(awg2, "AWG2_OVERLAY_DIR", tmp_path / "overlay"),
        patch.object(awg2, "AWG2_CLIENT_DIR", clients),
        patch.object(awg2, "AWG2_AMNEZIA_DIR", amnezia),
        patch.object(awg2, "AWG2_CLIENT_LOCK", tmp_path / "lock"),
        patch("app.services.awg2.subprocess.run", side_effect=fake_run),
        pytest.raises(Exception, match="уже"),
    ):
        awg2.Awg2Service().add_client("ivan")
    assert not any("del" in call for call in calls)


def test_status_reports_missing_expired_profile_only_for_failed_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(awg2, "is_awg2_installed", lambda: True)
    monkeypatch.setattr(awg2, "_read_services_env", dict)
    monkeypatch.setattr(awg2, "AWG2_CLIENT_DIR", tmp_path)
    monkeypatch.setattr(awg2, "AWG2_EXPIRY_TSV", tmp_path / "expiry.tsv")
    awg2.AWG2_EXPIRY_TSV.write_text("later\tvpn\t9999999999\nold\tantizapret\t1\n")
    service = awg2.Awg2Service()
    monkeypatch.setattr(service, "list_clients", lambda tunnel: [])
    with patch("app.services.service_failure.subprocess.run") as run:
        run.return_value.returncode = 0
        run.return_value.stdout = "ActiveState=failed\nResult=exit-code\nExecMainStatus=1\nExecMainExitTimestamp=@123"
        assert service.get_status()["expiry_failure"] == {
            "result": "exit-code", "exit_code": 1, "failed_at": 123, "missing_profile": "old", "tunnel": "antizapret",
        }
        run.return_value.stdout = "ActiveState=inactive\nResult=success"
        assert service.get_status()["expiry_failure"] is None
