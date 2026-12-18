"""Port status checks share one `ss -tlnp` snapshot per debounce tick.

Three fields used to fork `ss` three times per keystroke tick on a 1 GB VPS.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import panel_publish_info as ppi


@pytest.fixture(autouse=True)
def _clean_cache():
    ppi._reset_listen_cache()
    yield
    ppi._reset_listen_cache()


def test_three_ports_share_one_ss_snapshot(monkeypatch):
    calls: list[list[str]] = []

    def _run(cmd, **_kwargs):
        calls.append(list(cmd))
        return SimpleNamespace(
            returncode=0,
            stdout=(
                'LISTEN 0 511 0.0.0.0:8000 0.0.0.0:* users:(("uvicorn",pid=1,fd=1))\n'
                'LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=2,fd=1))\n'
            ),
        )

    monkeypatch.setattr(ppi.subprocess, "run", _run)

    ppi.inspect_tcp_port(8000, role="backend")
    ppi.inspect_tcp_port(443, role="nginx_https")
    ppi.inspect_tcp_port(8443, role="nginx_https")

    assert calls == [["ss", "-tlnp"]]
