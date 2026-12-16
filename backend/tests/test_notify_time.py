from __future__ import annotations

from types import SimpleNamespace

from app.services import notify_time


def test_malicious_timezone_header_is_rejected_without_error():
    request = SimpleNamespace(headers={"X-Client-Timezone": "../../etc/passwd"})

    assert notify_time.get_client_timezone_from_request(request) is None
    assert notify_time._normalize_timezone_name("") is None


def test_request_none_has_no_hidden_fallback_timezone():
    assert notify_time.get_client_timezone_from_request(None) is None


def test_utc_zone_suffix_is_utc_not_utc_plus_zero():
    assert notify_time.format_notify_when("UTC").endswith(" UTC")
    assert "UTC+0" not in notify_time.format_notify_when("UTC")
