"""Regression: мёртвые эндпоинты и цепочка portal-readiness остаются удалёнными.

POST /api/alert-rules/evaluate и POST /api/security/portal-readiness-{check,prepare}
не имели потребителей (docs/dead-code-audit-2.27.2.md §1.3). Удаление API-поверхности
не должно задеть соседние админские маршруты и вернуть типы фоновых задач.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import alert_rules, security
from app.services import background_tasks

REMOVED_ROUTES = (
    ("post", "/api/alert-rules/evaluate"),
    ("post", "/api/security/portal-readiness-check"),
    ("post", "/api/security/portal-readiness-prepare"),
)

KEPT_ROUTES = (
    ("get", "/api/alert-rules"),
    ("post", "/api/alert-rules"),
    ("get", "/api/alert-rules/metrics"),
    ("patch", "/api/alert-rules/{rule_id}"),
    ("delete", "/api/alert-rules/{rule_id}"),
    ("get", "/api/security"),
    ("patch", "/api/security"),
    ("post", "/api/security/portal-publish"),
    ("get", "/api/security/portal-publish-status"),
    ("get", "/api/security/active-sessions"),
)

REMOVED_TASK_TYPES = ("portal_readiness_check", "portal_readiness_prepare")


@pytest.fixture(scope="module")
def app() -> FastAPI:
    application = FastAPI()
    application.include_router(alert_rules.router, prefix="/api")
    application.include_router(security.router, prefix="/api")
    return application


def test_removed_routes_are_not_registered(app: FastAPI):
    paths = app.openapi()["paths"]
    for method, path in REMOVED_ROUTES:
        assert method not in paths.get(path, {}), f"{method.upper()} {path} всё ещё зарегистрирован"


def test_removed_routes_return_404_or_405(app: FastAPI):
    client = TestClient(app)
    for _, path in REMOVED_ROUTES:
        # /api/alert-rules/evaluate совпадает с шаблоном /api/alert-rules/{rule_id} (PATCH/DELETE),
        # поэтому Starlette отвечает 405, а не 404; главное — маршрута POST нет.
        response = client.post(path, json={})
        assert response.status_code in (404, 405), f"POST {path} → {response.status_code}"


def test_neighbour_routes_still_registered(app: FastAPI):
    paths = app.openapi()["paths"]
    for method, path in KEPT_ROUTES:
        assert method in paths.get(path, {}), f"{method.upper()} {path} пропал"


def test_portal_readiness_task_types_removed():
    for task_type in REMOVED_TASK_TYPES:
        assert task_type not in background_tasks._TASK_START_PROGRESS
        assert task_type not in background_tasks._TASK_DONE_PROGRESS


def test_portal_readiness_service_module_removed():
    import importlib.util

    assert importlib.util.find_spec("app.services.portal_readiness") is None
