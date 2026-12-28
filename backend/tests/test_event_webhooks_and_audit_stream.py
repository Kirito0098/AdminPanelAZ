from __future__ import annotations

from datetime import datetime, timedelta, timezone

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import require_admin
from app.database import Base, get_db
from app.models import User, UserRole, WebhookDelivery
from app.routers import security as security_router
from app.services import audit_stream as audit_stream_mod
from app.services import event_webhooks as event_webhooks_mod
from app.services import secrets_rotation as sr
from app.services.audit_stream import audit_stream_service
from app.services.event_webhooks import event_webhook_service

PUBLIC_IP = "93.184.216.34"


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def allow_internal(monkeypatch):
    from app.services import outbound_target_validation as target_validation

    def _set(allowed: bool):
        monkeypatch.setattr(
            target_validation,
            "get_settings",
            lambda: SimpleNamespace(allow_internal_nodes=allowed),
        )

    return _set


def _router_client(db):
    app = FastAPI()
    app.include_router(security_router.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[require_admin] = lambda: User(id=1, username="admin", role=UserRole.admin)
    return TestClient(app)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8080/hook",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/hook",
        "http://10.0.0.5/hook",
        "http://192.168.1.20/hook",
        "file:///etc/passwd",
        "ftp://example.com/hook",
        "gopher://example.com/_x",
        "http://user:pass@8.8.8.8/hook",
        "https://example.com/hook?x=1 2",
    ],
)
def test_event_webhook_rejects_non_public_or_bad_target(db, allow_internal, url):
    allow_internal(False)

    with pytest.raises(ValueError):
        event_webhook_service.update_settings(db, {"url": url})

    assert event_webhook_service.get_settings(db)["url"] == ""


def test_event_webhook_accepts_public_http_url(db, allow_internal):
    allow_internal(False)
    url = f"https://{PUBLIC_IP}/hooks/adminpanel"

    result = event_webhook_service.update_settings(db, {"url": url, "enabled": True})

    assert result["url"] == url
    assert result["enabled"] is True


def test_existing_saved_private_webhook_stays_readable_and_fails_clearly_at_send_time(db, allow_internal, monkeypatch):
    allow_internal(False)
    event_webhooks_mod._set_setting(db, event_webhooks_mod.WEBHOOK_SETTING_KEYS["url"], "http://127.0.0.1:9000/hook")
    db.commit()

    assert event_webhook_service.get_settings(db)["url"] == "http://127.0.0.1:9000/hook"

    def _must_not_connect(*args, **kwargs):
        raise AssertionError("HTTP-клиент не должен открываться для запрещённой цели")

    monkeypatch.setattr(event_webhooks_mod.httpx, "Client", _must_not_connect)

    ok, status, error = event_webhook_service._post_once("http://127.0.0.1:9000/hook", b"{}", "")
    assert ok is False
    assert status is None
    assert error and "ALLOW_INTERNAL_NODES" in error


def test_private_webhook_target_is_allowed_with_explicit_opt_in(db, allow_internal, monkeypatch):
    allow_internal(True)

    class FakeResponse:
        status_code = 204
        text = ""

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def post(self, url, content, headers):
            return FakeResponse()

    monkeypatch.setattr(event_webhooks_mod.httpx, "Client", FakeClient)

    updated = event_webhook_service.update_settings(db, {"url": "http://127.0.0.1:9000/hook", "enabled": True})
    assert updated["url"] == "http://127.0.0.1:9000/hook"
    ok, status, error = event_webhook_service._post_once("http://127.0.0.1:9000/hook", b"{}", "")
    assert (ok, status, error) == (True, 204, None)


@pytest.mark.parametrize("host", ["127.0.0.1", "192.168.1.10", "10.1.2.3", "[::1]", "http://siem.example.com", "siem.local:514"])
def test_audit_stream_rejects_private_or_malformed_syslog_host(db, allow_internal, host):
    allow_internal(False)

    with pytest.raises(ValueError):
        audit_stream_service.update_settings(db, {"syslog_host": host})

    assert audit_stream_service.get_settings(db)["syslog_host"] == ""


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8080/ingest", "http://169.254.169.254/latest", "file:///etc/passwd", "http://u:p@8.8.8.8/x"],
)
def test_audit_stream_rejects_private_or_bad_http_url(db, allow_internal, url):
    allow_internal(False)

    with pytest.raises(ValueError):
        audit_stream_service.update_settings(db, {"http_url": url})

    assert audit_stream_service.get_settings(db)["http_url"] == ""


def test_audit_stream_accepts_public_targets(db, allow_internal):
    allow_internal(False)

    result = audit_stream_service.update_settings(
        db,
        {"http_url": f"https://{PUBLIC_IP}/ingest", "syslog_host": PUBLIC_IP, "syslog_port": 514},
    )

    assert result["http_url"] == f"https://{PUBLIC_IP}/ingest"
    assert result["syslog_host"] == PUBLIC_IP


def test_send_syslog_blocks_private_host_without_opt_in(allow_internal, monkeypatch):
    allow_internal(False)

    def _must_not_connect(*args, **kwargs):
        raise AssertionError("соединение не должно открываться для запрещённого хоста")

    monkeypatch.setattr(audit_stream_mod.socket, "create_connection", _must_not_connect)
    monkeypatch.setattr(audit_stream_mod.socket, "socket", _must_not_connect)

    ok, error = audit_stream_service.send_syslog("udp://127.0.0.1:514", "{}")
    assert ok is False
    assert error and "ALLOW_INTERNAL_NODES" in error


def test_send_syslog_handles_bracketed_ipv6_destination_with_opt_in(allow_internal, monkeypatch):
    allow_internal(True)
    captured = {}

    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def sendall(self, data):
            captured["data"] = data

    def fake_create_connection(target, timeout):
        captured["target"] = target
        return FakeSocket()

    monkeypatch.setattr(audit_stream_mod.socket, "create_connection", fake_create_connection)
    dest = audit_stream_mod.build_syslog_destination("tcp", "2606:4700:4700::1111", 1514)
    assert dest == "tcp://[2606:4700:4700::1111]:1514"

    ok, error = audit_stream_service.send_syslog(dest, "hello")

    assert (ok, error) == (True, None)
    assert captured["target"] == ("2606:4700:4700::1111", 1514)
    assert captured["data"] == b"hello\n"


def test_security_router_returns_400_for_invalid_webhook_and_audit_stream_targets(db, allow_internal):
    allow_internal(False)
    client = _router_client(db)

    response = client.patch("/api/security/event-webhooks", json={"url": "http://169.254.169.254/latest"})
    assert response.status_code == 400
    assert "ALLOW_INTERNAL_NODES" in response.json()["detail"]

    response = client.patch("/api/security/audit-stream", json={"syslog_host": "192.168.1.5"})
    assert response.status_code == 400
    assert "ALLOW_INTERNAL_NODES" in response.json()["detail"]


def test_cef_format_escapes_newlines_and_delimiters():
    payload = {
        "event.action": "login|fake\\action",
        "source.ip": "1.2.3.4\r\nsrc=9.9.9.9",
        "user.name": "evil\nCEF:0|Fake|Fake|1.0|fake|fake|10|src=1.1.1.1",
        "message": "line1\r\nline2|x=y\\z",
    }

    line = audit_stream_service.format_message(payload, "cef")

    assert "\n" not in line
    assert "\r" not in line
    assert line.count("CEF:0|") == 1
    assert "login\\|fake\\\\action" in line
    assert "1.2.3.4\\r\\nsrc\\=9.9.9.9" in line
    assert "evil\\nCEF:0\\|Fake" in line
    assert "line1\\r\\nline2\\|x\\=y\\\\z" in line


class _FailingClient:
    message = f"connection failed for https://user:topsecret@{PUBLIC_IP}/hook?token=SECRET123"

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def post(self, url, content, headers):
        raise RuntimeError(self.message)


def test_webhook_error_redacts_url_userinfo_and_query(monkeypatch):
    monkeypatch.setattr(event_webhooks_mod.httpx, "Client", _FailingClient)

    ok, status, error = event_webhook_service._post_once(
        f"https://{PUBLIC_IP}/hook?token=SECRET123", b"{}", ""
    )

    assert ok is False
    assert status is None
    assert error is not None
    assert "SECRET123" not in error
    assert "topsecret" not in error
    assert "user:" not in error
    assert "/hook" not in error
    assert "RuntimeError" in error
    assert PUBLIC_IP in error


def test_worker_stores_sanitized_last_error(db, monkeypatch):
    engine = db.get_bind()
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(event_webhooks_mod, "SessionLocal", session_factory)
    monkeypatch.setattr(event_webhooks_mod.httpx, "Client", _FailingClient)
    db.add(
        WebhookDelivery(
            event_action="login_success",
            payload_json="{}",
            url=f"https://{PUBLIC_IP}/hook?token=SECRET123",
            destination_type="http",
            status="pending",
            attempts=0,
            next_retry_at=event_webhooks_mod.datetime.now(event_webhooks_mod.timezone.utc),
        )
    )
    db.commit()

    processed = event_webhook_service.process_pending_deliveries()
    assert processed == 1

    inspect = session_factory()
    try:
        row = inspect.query(WebhookDelivery).one()
        assert row.last_error
        assert "SECRET123" not in row.last_error
        assert "topsecret" not in row.last_error
        assert "/hook" not in row.last_error
    finally:
        inspect.close()


def test_mask_secret_hides_prefix_and_suffix():
    secret = "key_live_ABCDEFGHIJKLMNOPqrstuvwxyz0123456789"

    masked = sr._mask_secret(secret)

    assert secret[:4] not in masked
    assert secret[-4:] not in masked
    assert "ABCDEFGHIJKLMNOP" not in masked


def test_rotation_catalog_and_preview_do_not_leak_secret_edges(db, monkeypatch):
    secret_key = "secret-key-value-0123456789-abcdefghij"
    agent_key = "agent-api-key-value-0123456789-abcdefghij"
    bot_token = "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"

    def _fake_read(defn, _db, _settings):
        return {
            "secret_key": secret_key,
            "node_agent_api_key": agent_key,
            "telegram_bot_token": bot_token,
        }[defn.secret_id]

    settings = SimpleNamespace(secret_key=secret_key, is_production=False)
    monkeypatch.setattr(sr, "get_settings", lambda: settings)
    monkeypatch.setattr(sr, "_read_secret_value", _fake_read)
    monkeypatch.setattr(sr, "resolve_node_agent_env_file", lambda: None)
    monkeypatch.setattr(sr, "_panel_env_path", lambda: None)

    items = {item["secret_id"]: item for item in sr.SecretsRotationService().list_secrets(db)}
    for secret_id, value in {
        "secret_key": secret_key,
        "node_agent_api_key": agent_key,
        "telegram_bot_token": bot_token,
    }.items():
        masked = items[secret_id]["masked_current"]
        assert value[:4] not in masked
        assert value[-4:] not in masked
        assert items[secret_id]["configured"] is True

    preview = sr.SecretsRotationService().preview(db, "secret_key")
    assert preview["new_value"] not in preview["masked_new_value"]
    assert preview["new_value"][:4] not in preview["masked_new_value"]
    assert preview["new_value"][-4:] not in preview["masked_new_value"]


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (204, "delivered"),
        (302, "failed"),
        (401, "failed"),
        (404, "failed"),
        (408, "pending"),
        (429, "pending"),
        (503, "pending"),
    ],
)
def test_receiver_refusal_is_not_a_delivery(db, monkeypatch, status_code, expected):
    class _Client:
        def __init__(self, **_kwargs): ...

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def post(self, *_args, **_kwargs):
            return SimpleNamespace(status_code=status_code, text="body")

    session_factory = sessionmaker(bind=db.get_bind())
    monkeypatch.setattr(event_webhooks_mod, "SessionLocal", session_factory)
    monkeypatch.setattr(event_webhooks_mod.httpx, "Client", _Client)
    db.add(
        WebhookDelivery(
            event_action="login_success",
            payload_json="{}",
            url=f"https://{PUBLIC_IP}/hook",
            destination_type="http",
            status="pending",
            attempts=0,
            next_retry_at=event_webhooks_mod.datetime.now(event_webhooks_mod.timezone.utc),
        )
    )
    db.commit()

    event_webhook_service.process_pending_deliveries()

    db.expire_all()
    row = db.query(WebhookDelivery).one()
    assert (row.status, row.last_status_code) == (expected, status_code)


def _pending(url: str, *, destination_type: str = "http", created_ago: timedelta = timedelta()) -> WebhookDelivery:
    now = datetime.now(timezone.utc)
    return WebhookDelivery(
        event_action="node_offline",
        payload_json='{"text": "node down"}',
        url=url,
        destination_type=destination_type,
        status="pending",
        attempts=0,
        next_retry_at=now,
        created_at=now.replace(tzinfo=None) - created_ago,
    )


def test_silent_address_does_not_hold_the_others(db, monkeypatch):
    monkeypatch.setattr(event_webhooks_mod, "SessionLocal", sessionmaker(bind=db.get_bind()))
    asked: list[str] = []

    def deliver(_db, row, _secret):
        asked.append(row.url)
        return (True, 204, None) if row.url == "good" else (False, None, "timeout")

    monkeypatch.setattr(event_webhook_service, "_deliver_row", deliver)
    db.add_all([*(_pending("dead") for _ in range(30)), _pending("good"), _pending("good")])
    db.commit()

    event_webhook_service.process_pending_deliveries()

    assert sorted(asked) == ["dead", "good", "good"]
    assert event_webhook_service.get_settings(db)["pending_count"] == 30


@pytest.mark.parametrize(
    ("created_ago", "delivered", "expected"),
    [
        (timedelta(hours=1), True, "delivered"),
        (timedelta(hours=1), False, "pending"),
        (timedelta(hours=7), False, "failed"),
    ],
)
def test_late_telegram_alert_is_repeated_for_hours_only(db, monkeypatch, created_ago, delivered, expected):
    monkeypatch.setattr(event_webhooks_mod, "SessionLocal", sessionmaker(bind=db.get_bind()))
    monkeypatch.setattr("app.services.admin_notify.can_send_admin_telegram", lambda _db: True)
    monkeypatch.setattr(
        "app.services.telegram.send_tg_message_result", lambda *_a: (delivered, 200 if delivered else None)
    )
    db.add(User(username="root", password_hash="x", role=UserRole.admin, telegram_id="42"))
    db.add_all([_pending("42", destination_type="telegram", created_ago=created_ago), _pending("7", destination_type="telegram")])
    db.commit()

    event_webhook_service.process_pending_deliveries()

    db.expire_all()
    statuses = {row.url: row.status for row in db.query(WebhookDelivery)}
    # "7" is not an admin of the panel any more.
    assert statuses == {"42": expected, "7": "failed"}
