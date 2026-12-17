from __future__ import annotations

import json
import subprocess

from app.services import server_monitor as sm


def _proc(stdout: str) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["vnstat"], returncode=0, stdout=stdout, stderr="")


def _fake_vnstat(monkeypatch, *, fiveminute=None, days=None) -> None:
    monkeypatch.setattr(sm, "is_vnstat_available", lambda *a, **k: True)
    monkeypatch.setattr(sm, "vnstat_bin", lambda: "vnstat")

    def fake_run(args, **kwargs):
        if "--json" in args and "f" in args:
            traffic = {}
            if fiveminute is not None:
                traffic["fiveminute"] = fiveminute
            return _proc(json.dumps({"interfaces": [{"name": "eth0", "traffic": traffic}]}))
        traffic = {}
        if days is not None:
            traffic["day"] = days
        return _proc(json.dumps({"interfaces": [{"name": "eth0", "traffic": traffic}]}))

    monkeypatch.setattr(sm.subprocess, "run", fake_run)


def test_1d_without_fiveminute_returns_empty_history(monkeypatch):
    _fake_vnstat(monkeypatch, fiveminute=[], days=[])

    result = sm.ServerMonitorService().get_bandwidth("eth0", "1d")

    assert result["labels"] == []
    assert result["timestamps"] == []
    assert result["rx_mbps"] == []
    assert result["tx_mbps"] == []


def test_7d_returns_only_real_days_without_zero_padding(monkeypatch):
    days = [
        {"date": {"year": 2026, "month": 12, "day": 15}, "rx": 10_800_000_000, "tx": 5_400_000_000},
        {"date": {"year": 2026, "month": 12, "day": 16}, "rx": 21_600_000_000, "tx": 0},
    ]
    _fake_vnstat(monkeypatch, fiveminute=[], days=days)

    result = sm.ServerMonitorService().get_bandwidth("eth0", "7d")

    assert result["labels"] == ["15.12", "16.12"]
    assert result["rx_mbps"] == [1.0, 2.0]
    assert result["tx_mbps"] == [0.5, 0.0]
    assert len(result["timestamps"]) == 2
    assert all(result["timestamps"])
