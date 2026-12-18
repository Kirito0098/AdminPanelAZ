"""Node link error classification: forbidden agent operations are not API-key auth errors."""

from __future__ import annotations

from app.services import node_link_errors


def test_forbidden_operation_error_is_not_api_key_auth_error():
    code, message = node_link_errors.classify_http_status(
        403, "Нет прав на запись в setup", mtls_enabled=False, from_agent=True
    )
    assert code == node_link_errors.CODE_ERROR
    assert message == "Нет прав на запись в setup"
    assert node_link_errors.http_status_for_code(code, upstream_status=403) == 403

    auth_code, _ = node_link_errors.classify_http_status(
        403, "Доступ запрещён с вашего IP", mtls_enabled=False, from_agent=True
    )
    assert auth_code == node_link_errors.CODE_AUTH
