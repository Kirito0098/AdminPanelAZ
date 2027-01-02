from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import require_admin
from app.routers import site_diagnostics as api
from app.services import site_diagnostics as diag


def test_scoped_report_runs_only_requested_checks(monkeypatch, tmp_path):
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[require_admin] = lambda: object()
    monkeypatch.setattr(api, "resolve_diagnostics_context", lambda: diag.DiagnosticsContext(str(tmp_path)))

    def unexpected(*args):
        raise AssertionError("unselected check")

    for name in ("systemd", "project_files", "port", "http_probe", "nginx", "ip_access", "firewall_tools"):
        monkeypatch.setattr(diag, "_check_" + name, unexpected)
    client = TestClient(app)
    assert client.post("/site-diagnostics/run?steps=summary").status_code == 422
    ticks = iter([1_000_000, 3_125_000, 4_000_000, 4_012_000])
    monkeypatch.setattr(diag, "perf_counter_ns", lambda: next(ticks))
    response = client.post("/site-diagnostics/run?steps=https")
    assert response.status_code == 200
    report = response.json()
    assert [step["id"] for step in report["steps"]] == ["https", "summary"]
    assert [step["duration_ms"] for step in report["steps"]] == [2.125, 0.012]
    assert {row["category"] for row in report["results"]} == {"https", "summary"}
