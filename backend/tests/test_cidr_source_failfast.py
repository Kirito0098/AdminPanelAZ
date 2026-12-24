"""Hanging optional CIDR sources must not block ASN ingestion.

These tests drive the real production source lists (``_download_asn_cidrs_with_meta``
builds them from module constants); only ``db_service._download_text`` is faked.
"""

import hashlib
import io
import ipaddress
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import format_datetime

import pytest

from app.services.cidr.pipeline import db_service
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService

MAIN_PREFIX = "1.1.1.0/24"
GEO_PREFIX = "2.2.2.0/24"
OPTIONAL_PREFIX = "9.9.9.0/24"


def _ripe_json(prefix):
    return json.dumps({"data": {"prefixes": [{"prefix": prefix}]}})


def _ripe_geo_json(prefix):
    return json.dumps({
        "data": {
            "located_resources": [
                {"locations": [{"country": "US", "resources": [prefix]}]},
            ],
        },
    })


def _bgp_state_json(prefix):
    return json.dumps({"data": {"bgp_state": [{"target_prefix": prefix}]}})


@pytest.fixture(autouse=True)
def _fast_optional_source(tmp_path, monkeypatch):
    monkeypatch.setattr(db_service, "OPTIONAL_SOURCE_GRACE_SECONDS", 0.2)
    monkeypatch.setattr(CidrDbUpdaterService, "_source_cache", {})
    monkeypatch.setattr(db_service, "_source_disk_cache_dir", lambda: tmp_path / "source_cache")
    monkeypatch.setenv("CIDR_DB_SOURCE_FETCH_WORKERS", "4")


def _service():
    # __init__ opens sessions; the download helpers do not use them.
    return CidrDbUpdaterService.__new__(CidrDbUpdaterService)


def _asn_sources(asn=64500):
    """Only for tests targeting the generic method a caller would pass."""
    return [
        {
            "name": f"ripe-as{asn}",
            "url": db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=asn),
            "format": "ripe_json",
            "timeout": db_service.ASN_FETCH_SOURCE_TIMEOUT_SECONDS,
        },
        {
            "name": f"ripe-as{asn}-geo",
            "url": db_service.RIPE_GEO_BY_ASN_URL.format(asn=asn),
            "format": "ripe_geo_json",
            "timeout": db_service.ASN_FETCH_SOURCE_TIMEOUT_SECONDS,
        },
        {
            "name": f"ripe-as{asn}-bgpstate",
            "url": db_service.RIPE_BGP_STATE_URL.format(asn=asn),
            "format": "ripe_bgp_state_json",
            "timeout": db_service.ASN_OPTIONAL_SOURCE_TIMEOUT_SECONDS,
            "optional": True,
            "retries": 1,
        },
    ]


def test_hung_optional_source_does_not_block_asn_result(monkeypatch):
    svc = _service()
    release = threading.Event()

    def fake_download(url, timeout=45):
        if "bgp-state" in url:
            release.wait(5)
            raise OSError("optional worker released")
        if "announced-prefixes" in url:
            return _ripe_json(MAIN_PREFIX)
        return _ripe_geo_json(GEO_PREFIX)

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    try:
        started = time.monotonic()
        items, _source_used, error = svc._download_asn_cidrs_with_meta(64500)
        elapsed = time.monotonic() - started

        assert elapsed < 1.5
        assert error is None
        assert items
        assert {item["cidr"] for item in items} == {MAIN_PREFIX, GEO_PREFIX}
    finally:
        release.set()


def test_optional_source_retries_once_from_real_config(monkeypatch):
    svc = _service()
    # Pin the default retry count: dropping `retries: 1` from the production
    # source list must show up as extra bgp-state calls instead of passing.
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 3)
    # Wide grace so a regression to SOURCE_FETCH_RETRIES=3 is visible as extra calls.
    monkeypatch.setattr(db_service, "OPTIONAL_SOURCE_GRACE_SECONDS", 3.5)
    bgp_state_calls = []

    def fake_download(url, timeout=45):
        if "bgp-state" in url:
            bgp_state_calls.append(url)
            raise OSError("timed out")
        if "announced-prefixes" in url:
            return _ripe_json(MAIN_PREFIX)
        return _ripe_geo_json(GEO_PREFIX)

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    _items, _source_used, error = svc._download_asn_cidrs_with_meta(64501)

    assert error is None
    assert len(bgp_state_calls) == 1


def test_real_asn_source_list_uses_short_optional_timeout(monkeypatch):
    svc = _service()
    captured = {}

    def fake_download_cidrs(sources, *, return_source_details=False):
        captured["sources"] = list(sources)
        return [], "stub"

    monkeypatch.setattr(svc, "_download_cidrs_with_meta", fake_download_cidrs)

    items, source_used, error = svc._download_asn_cidrs_with_meta(64505)

    assert items == []
    assert source_used == "stub"
    assert error is None
    by_name = {source["name"]: source for source in captured["sources"]}
    bgp_state = by_name["ripe-as64505-bgpstate"]
    assert bgp_state["timeout"] == db_service.ASN_OPTIONAL_SOURCE_TIMEOUT_SECONDS


def test_all_sources_down_returns_error_without_raising(monkeypatch):
    svc = _service()
    # Keep the retry/backoff loops from stretching the test past its time budget.
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    monkeypatch.setattr(db_service, "ASN_FETCH_ATTEMPTS", 1)

    def fake_download(url, timeout=45):
        raise OSError("HTTP 503")

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    items, source_used, error = svc._download_asn_cidrs_with_meta(64502)

    assert items == []
    assert source_used is None
    assert error
    assert "503" in error


def test_empty_source_list_raises(monkeypatch):
    svc = _service()

    with pytest.raises(ValueError):
        svc._download_cidrs_with_meta([])


def test_hung_optional_source_does_not_block_general_method(monkeypatch):
    svc = _service()
    release = threading.Event()

    def fake_download(url, timeout=45):
        if "bgp-state" in url:
            release.wait(5)
            raise OSError("optional worker released")
        if "announced-prefixes" in url:
            return _ripe_json(MAIN_PREFIX)
        return _ripe_geo_json(GEO_PREFIX)

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    try:
        started = time.monotonic()
        items, _source_used, details = svc._download_cidrs_with_meta(
            _asn_sources(64503),
            return_source_details=True,
        )
        elapsed = time.monotonic() - started

        assert elapsed < 1.5
        assert {item["cidr"] for item in items} == {MAIN_PREFIX, GEO_PREFIX}

        by_name = {detail["name"]: detail for detail in details}
        assert by_name["ripe-as64503"]["status"] == "ok"
        bgp_state = by_name["ripe-as64503-bgpstate"]
        assert bgp_state["status"] == "error"
        assert "не получен за отведённое время" in bgp_state["error"]
    finally:
        release.set()


def test_optional_source_used_when_required_sources_fail(monkeypatch):
    svc = _service()
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)

    def fake_download(url, timeout=45):
        if "bgp-state" in url:
            return _bgp_state_json(OPTIONAL_PREFIX)
        raise OSError("HTTP 503")

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    items, source_used, details = svc._download_cidrs_with_meta(
        _asn_sources(64504),
        return_source_details=True,
    )

    assert [item["cidr"] for item in items] == [OPTIONAL_PREFIX]
    assert source_used == "ripe-as64504-bgpstate"
    by_name = {detail["name"]: detail for detail in details}
    assert by_name["ripe-as64504-bgpstate"]["status"] == "ok"
    assert by_name["ripe-as64504"]["status"] == "error"


class _FakeDbipResponse:
    def __init__(self, body, headers=None):
        self._stream = io.BytesIO(body)
        self.headers = headers or {}

    def read(self, size=-1):
        if size is None or size < 0:
            size = 65536
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._stream.close()
        return False


def _dbip_range(start, end, code):
    return (int(ipaddress.IPv4Address(start)), int(ipaddress.IPv4Address(end)), code)


def _dbip_csv(rows):
    return "".join(f"{start},{end},{code}\n" for start, end, code in rows).encode("ascii")


def _install_dbip_fixture(monkeypatch, rows, *, delay=0.0):
    from app.services.cidr.pipeline import dbip_geo

    csv_body = _dbip_csv(rows)
    checksum_body = (
        f"{hashlib.sha256(csv_body).hexdigest()}  {dbip_geo.DBIP_CSV_FILENAME}\n"
    ).encode("ascii")
    calls = []

    def fake_urlopen(url, timeout=None):
        calls.append(str(url))
        if delay:
            time.sleep(delay)
        if str(url) == dbip_geo.DBIP_CHECKSUM_URL:
            return _FakeDbipResponse(
                checksum_body,
                {"Content-Length": str(len(checksum_body))},
            )
        if str(url) == dbip_geo.DBIP_CSV_URL:
            headers = {
                "Last-Modified": format_datetime(datetime.now(timezone.utc), usegmt=True),
                "Content-Length": str(len(csv_body)),
            }
            return _FakeDbipResponse(csv_body, headers)
        raise AssertionError(f"unexpected DB-IP URL: {url}")

    monkeypatch.setattr(dbip_geo.request, "urlopen", fake_urlopen)
    return calls


def _provider_geo_sources(asn):
    return [
        {
            "name": f"ripe-as{asn}-geo",
            "url": db_service.RIPE_GEO_BY_ASN_URL.format(asn=asn),
            "format": "ripe_geo_json",
            "timeout": 5,
            "retries": 1,
        },
        {
            "name": f"ripe-as{asn}-announced",
            "url": db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=asn),
            "format": "ripe_json",
            "timeout": 5,
            "retries": 1,
        },
    ]


def _refresh_context(
    svc,
    name,
    sources,
    *,
    prev_cidr_count=0,
    prev_asn_count=0,
    prev_active_asn_count=0,
    previous_source=None,
):
    return svc._fetch_provider_refresh_context(
        file_name=name,
        sources=sources,
        prev_cidr_count=prev_cidr_count,
        prev_asn_count=prev_asn_count,
        prev_active_asn_count=prev_active_asn_count,
        previous_source=previous_source,
    )


def test_geo_fallback_concurrent_uses_one_loader_and_replaces_parents(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    calls = _install_dbip_fixture(
        monkeypatch,
        [
            _dbip_range("10.0.0.0", "10.0.0.127", "DE"),
            _dbip_range("10.0.0.128", "10.0.0.255", "FR"),
            _dbip_range("10.0.1.0", "10.0.1.127", "DE"),
            _dbip_range("10.0.1.128", "10.0.1.255", "FR"),
        ],
        delay=0.02,
    )

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("10.0.1.0/24" if "AS64510" in url else "10.0.0.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    svc = _service()
    providers = [
        ("alpha-ips.txt", 64500, "10.0.0.0/24"),
        ("beta-ips.txt", 64510, "10.0.1.0/24"),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_refresh_context, svc, name, _provider_geo_sources(asn))
            for name, asn, _prefix in providers
        ]
        results = [future.result() for future in futures]

    version = datetime.now(timezone.utc).date().isoformat()
    assert len(calls) == 2
    for result, (_name, asn, prefix) in zip(results, providers):
        assert result["status"] == "ok"
        assert result["source"].startswith(f"dbip:{version}; ")
        cidrs = {item["cidr"] for item in result["merged_items"]}
        assert prefix not in cidrs
        assert all(item.get("countries") for item in result["merged_items"])
        geo_detail = next(
            detail
            for detail in result["source_details"]
            if detail["name"] == f"ripe-as{asn}-geo"
        )
        assert geo_detail["status"] == "error"
        assert "HTTP 500" in geo_detail["error"]
        assert geo_detail.get("resolved_by_fallback") is True
        assert geo_detail.get("fallback_version") == version
        assert result["partial_reasons_by_source"] == []


def test_geo_fallback_recovers_without_other_direct_sources(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    _install_dbip_fixture(
        monkeypatch,
        [
            _dbip_range("10.0.20.0", "10.0.20.127", "DE"),
            _dbip_range("10.0.20.128", "10.0.20.255", "FR"),
        ],
    )

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 503 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("10.0.20.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    result = _refresh_context(
        _service(),
        "solo-ips.txt",
        [_provider_geo_sources(64520)[0]],
    )

    version = datetime.now(timezone.utc).date().isoformat()
    assert result["status"] == "ok"
    assert result["source"].startswith(f"dbip:{version}; ")
    cidrs = {item["cidr"] for item in result["merged_items"]}
    assert cidrs == {"10.0.20.0/25", "10.0.20.128/25"}
    assert result["source_details"][0]["status"] == "error"
    assert result["source_details"][0].get("resolved_by_fallback") is True


def test_geo_fallback_accepts_nested_announcements(monkeypatch):
    """Akamai и Hetzner анонсируют /15 и /16 внутри неё: вложение — не пробел в покрытии."""
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    _install_dbip_fixture(
        monkeypatch,
        [
            _dbip_range("10.0.20.0", "10.0.21.127", "DE"),
            _dbip_range("10.0.21.128", "10.0.21.255", "FR"),
        ],
    )
    prefixes = ["10.0.20.0/23", "10.0.20.0/24", "10.0.21.0/24", "10.0.21.192/26"]

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return json.dumps({"data": {"prefixes": [{"prefix": p} for p in prefixes]}})
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    result = _refresh_context(_service(), "nested-ips.txt", _provider_geo_sources(64520))

    assert result["status"] == "ok"
    assert result["partial_reasons_by_source"] == []
    assert {item["cidr"]: item["countries"] for item in result["merged_items"]} == {
        "10.0.20.0/24": ["DE"],
        "10.0.21.0/25": ["DE"],
        "10.0.21.128/25": ["FR"],
        "10.0.21.192/26": ["FR"],
    }


def test_geo_fallback_hard_failure_keeps_provider_partial(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    factory_calls = []

    class FailingGeo:
        version = None

        def enrich(self, items):
            raise ValueError("DB-IP не покрывает диапазон IPv4")

    def fake_factory():
        factory_calls.append(1)
        return FailingGeo()

    monkeypatch.setattr(db_service, "_create_dbip_geo", fake_factory)

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 502 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("10.0.30.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    result = _refresh_context(
        _service(),
        "fail-ips.txt",
        _provider_geo_sources(64530),
    )

    assert result["status"] == "partial"
    assert not result["source"].startswith("dbip:")
    assert factory_calls == [1]
    geo_detail = next(
        detail
        for detail in result["source_details"]
        if detail["name"] == "ripe-as64530-geo"
    )
    assert geo_detail["status"] == "error"
    assert "HTTP 502" in geo_detail["error"]
    assert not geo_detail.get("resolved_by_fallback")
    assert "DB-IP не покрывает" in geo_detail.get("fallback_error", "")
    reason = next(
        item["reason"]
        for item in result["partial_reasons_by_source"]
        if item["source"] == "ripe-as64530-geo"
    )
    assert "HTTP 502" in reason
    assert "DB-IP" in reason
    assert {"10.0.30.0/24"} <= {
        item["cidr"] for item in result["merged_items"]
    }


def test_secondary_asn_geo_fallback_prunes_direct_parent(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    _install_dbip_fixture(
        monkeypatch,
        [
            _dbip_range("10.0.41.0", "10.0.41.127", "DE"),
            _dbip_range("10.0.41.128", "10.0.41.255", "FR"),
        ],
    )
    announced_urls = []

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            announced_urls.append(url)
            return _ripe_json("10.0.41.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    sources = [_provider_geo_sources(64541)[1]]
    result = _refresh_context(_service(), "multi-ips.txt", sources)

    assert result["status"] == "ok"
    assert result["source"].startswith("dbip:")
    cidrs = {item["cidr"] for item in result["merged_items"]}
    assert "10.0.41.0/24" not in cidrs
    assert {"10.0.41.0/25", "10.0.41.128/25"} <= cidrs
    assert all(item.get("countries") for item in result["merged_items"])
    assert set(announced_urls) == {db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=64541)}


def test_secondary_asn_geo_fallback_failure_keeps_provider_partial(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)

    class FailingGeo:
        version = None

        def enrich(self, items):
            raise ValueError("DB-IP не покрывает диапазон IPv4")

    monkeypatch.setattr(db_service, "_create_dbip_geo", lambda: FailingGeo())

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("10.0.40.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    result = _refresh_context(
        _service(),
        "secondary-fail-ips.txt",
        [_provider_geo_sources(64640)[1]],
    )

    assert result["status"] == "partial"
    assert not result["source"].startswith("dbip:")
    assert any("DB-IP" in error for error in result["asn_errors"])
    assert any(item["cidr"] == "10.0.40.0/24" for item in result["merged_items"])


def test_dbip_geo_preserves_announced_boundaries_before_safe_fallback(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    prefixes = ["10.0.80.0/24", "10.0.81.0/24", "10.0.82.0/24", "10.0.83.0/24"]
    enrich_inputs = []

    class CollapsingGeo:
        version = "2026-12-01"

        def enrich(self, items):
            enrich_inputs.append([item["cidr"] for item in items])
            return [{"cidr": "10.0.80.0/22", "region": None, "countries": ["DE"]}]

    monkeypatch.setattr(db_service, "_create_dbip_geo", lambda: CollapsingGeo())

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return json.dumps({"data": {"prefixes": [{"prefix": p} for p in prefixes]}})
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    result = _refresh_context(
        _service(),
        "bounds-ips.txt",
        _provider_geo_sources(64620),
        prev_cidr_count=len(prefixes),
        prev_asn_count=1,
        prev_active_asn_count=1,
        previous_source="legacy-source",
    )

    assert enrich_inputs == [prefixes]
    assert result["fallback_applied"] is False
    assert result["candidate_cidr_count"] == len(prefixes)
    assert result["cidr_count"] == len(prefixes)
    assert result["source"].startswith("dbip:2026-12-01; ")
    by_cidr = {item["cidr"]: item for item in result["merged_items"]}
    assert set(by_cidr) == set(prefixes)
    assert all(item["countries"] == ["DE"] for item in by_cidr.values())


def test_safe_pool_preserves_previous_source_instead_of_dbip_label(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    _install_dbip_fixture(
        monkeypatch,
        [
            _dbip_range("10.0.81.0", "10.0.81.127", "DE"),
            _dbip_range("10.0.81.128", "10.0.81.255", "FR"),
        ],
    )

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("10.0.81.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    result = _refresh_context(
        _service(),
        "label-ips.txt",
        _provider_geo_sources(64630),
        prev_cidr_count=10,
        prev_asn_count=1,
        prev_active_asn_count=1,
        previous_source="legacy-source",
    )

    assert result["fallback_applied"] is True
    assert result["source"] == "legacy-source"
    assert "dbip:" not in result["source"]
    geo_detail = next(
        detail
        for detail in result["source_details"]
        if detail["name"] == "ripe-as64630-geo"
    )
    assert geo_detail["status"] == "error"
    assert "HTTP 500" in geo_detail["error"]
    assert not geo_detail.get("resolved_by_fallback")
    assert not geo_detail.get("fallback_source")
    assert geo_detail.get("fallback_discarded") is True


def test_persist_safe_pool_keeps_previous_meta_source(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import models as m
    from app.database import Base

    engine = create_engine(f"sqlite:///{tmp_path / 'panel.db'}")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        db.add(
            m.ProviderMeta(
                provider_key="label-ips.txt",
                cidr_count=10,
                source_used="dbip:2025-01-02; ripe-stat",
                refresh_status="ok",
            )
        )
        db.commit()
        svc = CidrDbUpdaterService.__new__(CidrDbUpdaterService)
        svc.db = db
        svc.cidr_db = None
        svc._owns_cidr_db = False
        result = {
            "status": "partial",
            "cidr_count": 10,
            "candidate_cidr_count": 2,
            "source": "dbip:2026-12-01; stale-candidate",
            "fallback_applied": True,
            "expected_asn_min": 0,
            "asn_count": 1,
            "active_asn_count": 1,
            "anomaly_level": "warning",
            "anomaly_reason": "safe-fallback",
        }

        persisted = svc._persist_provider_refresh_context(
            file_name="label-ips.txt",
            result=result,
            dry_run=False,
        )

        assert persisted["ok"] is True
        db.expire_all()
        meta = db.query(m.ProviderMeta).filter_by(provider_key="label-ips.txt").one()
        assert meta.source_used == "dbip:2025-01-02; ripe-stat"
        assert meta.refresh_status == "partial"
    finally:
        db.close()


def test_all_direct_geo_failure_recovers_with_same_as_prefixes(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    _install_dbip_fixture(
        monkeypatch,
        [
            _dbip_range("10.0.110.0", "10.0.110.127", "DE"),
            _dbip_range("10.0.110.128", "10.0.110.255", "FR"),
            _dbip_range("10.0.111.0", "10.0.111.127", "DE"),
            _dbip_range("10.0.111.128", "10.0.111.255", "FR"),
        ],
    )
    announced_urls = []

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            announced_urls.append(url)
            return _ripe_json("10.0.111.0/24" if "AS64611" in url else "10.0.110.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    sources = [
        _provider_geo_sources(64610)[0],
        _provider_geo_sources(64611)[0],
    ]
    result = _refresh_context(_service(), "allgeo-ips.txt", sources)

    assert result["status"] == "ok"
    assert result["source"].startswith("dbip:")
    cidrs = {item["cidr"] for item in result["merged_items"]}
    assert "10.0.110.0/24" not in cidrs
    assert "10.0.111.0/24" not in cidrs
    assert {
        "10.0.110.0/25",
        "10.0.110.128/25",
        "10.0.111.0/25",
        "10.0.111.128/25",
    } <= cidrs
    assert all(item.get("countries") for item in result["merged_items"])
    assert set(announced_urls) == {
        db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=64610),
        db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=64611),
    }


def test_primary_geo_success_skips_fallback_for_failed_secondary_asn(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    factory_calls = []
    monkeypatch.setattr(
        db_service,
        "_create_dbip_geo",
        lambda: factory_calls.append(1),
    )

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            if "AS64601" in url:
                raise RuntimeError("HTTP 500 secondary geo down")
            return _ripe_geo_json("1.1.1.0/24")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("2.2.2.0/24" if "AS64601" in url else "1.1.1.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    sources = [
        _provider_geo_sources(64600)[0],
        _provider_geo_sources(64601)[1],
    ]
    result = _refresh_context(_service(), "primary-ips.txt", sources)

    assert result["status"] == "ok"
    assert not result["source"].startswith("dbip:")
    assert factory_calls == []
    by_cidr = {item["cidr"]: item for item in result["merged_items"]}
    assert by_cidr["1.1.1.0/24"]["countries"] == ["US"]
    assert by_cidr["2.2.2.0/24"].get("countries") is None


def test_native_geo_success_skips_dbip_and_preserves_regions(monkeypatch):
    factory_calls = []

    def fail_factory():
        factory_calls.append(1)
        raise AssertionError("DbipGeo must not be constructed when geo works")

    monkeypatch.setattr(db_service, "_create_dbip_geo", fail_factory)

    def fake_download(url, timeout=45):
        if "geo.json" in url:
            return _ripe_geo_json(GEO_PREFIX)
        if "aws.json" in url:
            return json.dumps({"prefixes": [{"ip_prefix": "3.3.3.0/24", "region": "eu-west-1"}]})
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    sources = [
        {
            "name": "ripe-geo",
            "url": "https://example.test/geo.json",
            "format": "ripe_geo_json",
            "timeout": 5,
            "retries": 1,
        },
        {
            "name": "aws-native",
            "url": "https://example.test/aws.json",
            "format": "aws_json",
            "timeout": 5,
            "retries": 1,
        },
    ]
    result = _refresh_context(_service(), "native-ips.txt", sources)

    assert result["status"] == "ok"
    assert not result["source"].startswith("dbip:")
    assert factory_calls == []
    by_cidr = {item["cidr"]: item for item in result["merged_items"]}
    assert by_cidr[GEO_PREFIX]["countries"] == ["US"]
    assert by_cidr["3.3.3.0/24"]["region"] == "eu-west-1"


def test_optional_bgp_failure_does_not_trigger_geo_fallback(monkeypatch):
    factory_calls = []
    monkeypatch.setattr(
        db_service,
        "_create_dbip_geo",
        lambda: factory_calls.append(1),
    )
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)

    def fake_download(url, timeout=45):
        if "bgp-state" in url:
            raise OSError("HTTP 503 bgp down")
        if "announced-prefixes" in url:
            return _ripe_json(MAIN_PREFIX)
        return _ripe_geo_json(GEO_PREFIX)

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    items, source_used, error = _service()._download_asn_cidrs_with_meta(64560)

    assert error is None
    assert {item["cidr"] for item in items} == {MAIN_PREFIX, GEO_PREFIX}
    assert not str(source_used).startswith("dbip:")
    assert factory_calls == []


def test_stale_announced_cache_is_not_fake_dbip_success(monkeypatch):
    factory_calls = []
    monkeypatch.setattr(
        db_service,
        "_create_dbip_geo",
        lambda: factory_calls.append(1),
    )
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    announced_url = db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=64570)
    db_service._write_source_disk_cache(announced_url, "ripe_json", _ripe_json("10.0.70.0/24"))

    def fake_download(url, timeout=45):
        raise OSError("HTTP 500 upstream down")

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    result = _refresh_context(
        _service(),
        "stale-ips.txt",
        _provider_geo_sources(64570),
    )

    assert result["status"] == "partial"
    assert not result["source"].startswith("dbip:")
    assert factory_calls == []
    details = {detail["name"]: detail for detail in result["source_details"]}
    assert details["ripe-as64570-announced"]["stale"] is True
    assert details["ripe-as64570-announced"]["status"] == "ok"
    geo_detail = details["ripe-as64570-geo"]
    assert geo_detail["status"] == "error"
    assert "HTTP 500" in geo_detail["error"]
    assert "announced-prefixes" in geo_detail.get("fallback_error", "")


def _overlap_items(ungeo, geo):
    items = [
        {"cidr": cidr, "region": None, "countries": None}
        for cidr in ungeo
    ]
    items.extend(
        {"cidr": cidr, "region": None, "countries": [country]}
        for cidr, country in geo
    )
    return items


def _ipv4_union_size(items):
    intervals = []
    for item in items:
        network = ipaddress.ip_network(item["cidr"])
        intervals.append((
            int(network.network_address),
            int(network.broadcast_address),
        ))
    intervals.sort()
    total = 0
    current_start = None
    current_end = None
    for start, end in intervals:
        if current_start is None:
            current_start, current_end = start, end
        elif start <= current_end + 1:
            current_end = max(current_end, end)
        else:
            total += current_end - current_start + 1
            current_start, current_end = start, end
    if current_start is not None:
        total += current_end - current_start + 1
    return total


@pytest.mark.parametrize(
    ("ungeo", "geo", "expected_remainders"),
    [
        (
            ["10.0.0.0/23"],
            [("10.0.0.0/24", "DE")],
            {"10.0.1.0/24"},
        ),
        (
            ["10.10.0.0/24"],
            [("10.10.0.64/26", "DE"), ("10.10.0.192/26", "FR")],
            {"10.10.0.0/26", "10.10.0.128/26"},
        ),
        (
            ["10.20.0.0/23", "10.20.2.0/24"],
            [
                ("10.20.0.128/25", "DE"),
                ("10.20.1.0/25", "FR"),
                ("10.20.2.128/25", "US"),
            ],
            {"10.20.0.0/25", "10.20.1.128/25", "10.20.2.0/25"},
        ),
        (
            ["10.30.0.0/24"],
            [("10.30.0.0/25", "DE"), ("10.30.0.128/25", "FR")],
            set(),
        ),
    ],
)
def test_prune_ungl_overlapping_items_keeps_uncovered_remainder(
    ungeo, geo, expected_remainders
):
    items = _overlap_items(ungeo, geo)

    result = CidrDbUpdaterService._prune_ungl_overlapping_items(items)

    remainders = {
        item["cidr"]
        for item in result
        if not (item.get("region") or item.get("countries"))
    }
    assert remainders == expected_remainders
    assert {
        item["cidr"] for item in result if item.get("countries")
    } == {cidr for cidr, _country in geo}
    original_ungeo = [ipaddress.ip_network(cidr) for cidr in ungeo]
    for cidr in remainders:
        network = ipaddress.ip_network(cidr)
        assert any(network.subnet_of(original) for original in original_ungeo)
    assert _ipv4_union_size(result) == _ipv4_union_size(items)


def test_normalize_dbip_enriched_items_large_input_is_fast_and_exact():
    base = int(ipaddress.IPv4Address("10.0.0.0"))
    candidates = []
    enriched = []
    expected = set()
    total_size = 0
    for index in range(5000):
        start = base + index * 256
        candidate = ipaddress.IPv4Network((start, 24))
        candidates.append({
            "cidr": str(candidate),
            "region": None,
            "countries": None,
        })
        total_size += candidate.num_addresses
        low = str(ipaddress.IPv4Network((start, 25)))
        high = str(ipaddress.IPv4Network((start + 128, 25)))
        enriched.append({"cidr": low, "region": None, "countries": ["DE"]})
        enriched.append({"cidr": high, "region": None, "countries": ["FR"]})
        expected.add((low, "DE"))
        expected.add((high, "FR"))

    started = time.monotonic()
    normalized = CidrDbUpdaterService._normalize_dbip_enriched_items(
        enriched, candidates
    )
    elapsed = time.monotonic() - started

    assert elapsed < 5.0
    assert len(normalized) == len(expected)
    assert {
        (item["cidr"], item["countries"][0]) for item in normalized
    } == expected
    assert all(
        set(item) == {"cidr", "region", "countries"}
        and item["region"] is None
        and item["countries"] is not None
        for item in normalized
    )
    assert sum(
        ipaddress.ip_network(item["cidr"]).num_addresses for item in normalized
    ) == total_size


def test_fetch_fresh_announced_items_retries_and_bypasses_caches(monkeypatch):
    asn = 64555
    url = db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=asn)
    cache_key = f"{url}|ripe_json|{db_service.ASN_FETCH_SOURCE_TIMEOUT_SECONDS}"
    monkeypatch.setitem(
        CidrDbUpdaterService._source_cache,
        cache_key,
        {"ts": time.time(), "payload": _ripe_json("10.0.55.0/24")},
    )
    db_service._write_source_disk_cache(url, "ripe_json", _ripe_json("10.0.56.0/24"))
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 3)
    sleeps = []
    monkeypatch.setattr(db_service.time, "sleep", sleeps.append)
    calls = []

    def fake_download(target_url, timeout=45):
        calls.append(target_url)
        if len(calls) < 3:
            raise OSError(f"HTTP 503 attempt {len(calls)}")
        return _ripe_json("10.0.57.0/24")

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    items = _service()._fetch_fresh_announced_items(asn)

    assert {item["cidr"] for item in items} == {"10.0.57.0/24"}
    assert calls == [url, url, url]
    assert sleeps == [1, 2]


def test_asn_geo_fallback_error_keeps_announced_items(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)

    class FailingGeo:
        version = None
        failed = False

        def enrich(self, items):
            raise ValueError("DB-IP не покрывает диапазон IPv4")

    monkeypatch.setattr(db_service, "_create_dbip_geo", lambda: FailingGeo())

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("10.0.90.0/24")
        if "direct-64580" in url:
            return _ripe_json("10.0.80.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    sources = [
        {
            "name": "ripe-as64580-announced",
            "url": "https://example.test/direct-64580",
            "format": "ripe_json",
            "timeout": 5,
            "retries": 1,
        },
    ]

    result = _refresh_context(_service(), "asn-fallback-ips.txt", sources)

    assert result["status"] == "partial"
    assert result["asn_fetch_errors"]
    cidrs = {item["cidr"] for item in result["merged_items"]}
    assert {"10.0.80.0/24", "10.0.90.0/24"} <= cidrs
    meta = result["asn_fetch_meta"][64580]
    assert meta["status"] == "error"
    assert meta["prefix_count"] == 1
    assert meta["error"]


def test_failed_dbip_loader_is_replaced_on_next_refresh(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import models as m
    from app.cidr_database import CidrBase
    from app.database import Base
    from app.services.cidr.pipeline import cidr_csv_import, provider_sources

    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    monkeypatch.delenv("CIDR_DB_PROVIDER_FETCH_WORKERS", raising=False)
    monkeypatch.setattr(
        provider_sources,
        "PROVIDER_SOURCES",
        {
            "akamai-ips.txt": [
                {
                    "name": "ripe-as64590-geo",
                    "url": db_service.RIPE_GEO_BY_ASN_URL.format(asn=64590),
                    "format": "ripe_geo_json",
                    "timeout": 5,
                    "retries": 1,
                },
                {
                    "name": "ripe-as64590-announced",
                    "url": db_service.RIPE_ANNOUNCED_PREFIXES_URL.format(asn=64590),
                    "format": "ripe_json",
                    "timeout": 5,
                    "retries": 1,
                },
            ],
        },
    )

    def fake_download(url, timeout=45):
        if "maxmind-geo-lite" in url:
            raise RuntimeError("HTTP 500 geo down")
        if "bgp-state" in url:
            raise OSError("optional bgp down")
        if "announced-prefixes" in url:
            return _ripe_json("10.0.90.0/24")
        raise AssertionError(url)

    monkeypatch.setattr(db_service, "_download_text", fake_download)

    class FailingGeo:
        version = None

        def __init__(self):
            self.failed = False
            self.enrich_calls = 0

        def enrich(self, items):
            self.enrich_calls += 1
            self.failed = True
            raise ValueError("DB-IP не покрывает диапазон IPv4")

    class WorkingGeo:
        version = "2026-12-01"

        def __init__(self):
            self.failed = False
            self.enrich_calls = 0

        def enrich(self, items):
            self.enrich_calls += 1
            result = []
            for item in items:
                network = ipaddress.ip_network(item["cidr"])
                low, high = network.subnets(new_prefix=network.prefixlen + 1)
                result.append({"cidr": str(low), "region": None, "countries": ["DE"]})
                result.append({"cidr": str(high), "region": None, "countries": ["FR"]})
            return result

    created = []

    def fake_factory():
        loader = FailingGeo() if not created else WorkingGeo()
        created.append(loader)
        return loader

    monkeypatch.setattr(db_service, "_create_dbip_geo", fake_factory)

    main_engine = create_engine(f"sqlite:///{tmp_path / 'panel.db'}")
    Base.metadata.create_all(main_engine)
    cidr_path = tmp_path / "cidr.db"
    cidr_engine = create_engine(f"sqlite:///{cidr_path}")
    CidrBase.metadata.create_all(cidr_engine)
    monkeypatch.setattr(cidr_csv_import, "get_staging_dir", lambda: tmp_path / "staging")
    monkeypatch.setattr(cidr_csv_import, "get_sqlite_db_path", lambda: cidr_path)
    db = sessionmaker(bind=main_engine)()
    cidr_db = sessionmaker(bind=cidr_engine)()
    svc = CidrDbUpdaterService(db=db, cidr_db=cidr_db)
    try:
        first = svc.refresh_all_providers(
            selected_files=["akamai-ips.txt"], triggered_by="test"
        )
        assert first["per_provider"]["akamai-ips.txt"]["status"] == "partial"
        assert isinstance(svc._dbip_geo_instance, FailingGeo)
        assert svc._dbip_geo_instance.failed is True
        assert created[0].enrich_calls == 1

        second = svc.refresh_all_providers(
            selected_files=["akamai-ips.txt"], triggered_by="test"
        )
        second_provider = second["per_provider"]["akamai-ips.txt"]
        assert second_provider["status"] == "ok"
        assert second_provider["cidr_count"] == 2
        assert isinstance(svc._dbip_geo_instance, WorkingGeo)
        assert created[0].enrich_calls == 1
        assert created[1].enrich_calls == 1
        with sessionmaker(bind=cidr_engine)() as check_db:
            stored = {
                row.cidr
                for row in check_db.query(m.ProviderCidr)
                .filter_by(provider_key="akamai-ips.txt")
                .all()
            }
        assert stored == {"10.0.90.0/25", "10.0.90.128/25"}

        third = svc.refresh_all_providers(
            selected_files=["akamai-ips.txt"], triggered_by="test"
        )
        assert third["per_provider"]["akamai-ips.txt"]["status"] == "ok"
        assert len(created) == 2
        assert created[1].enrich_calls == 2
    finally:
        svc.close()
        db.close()
        cidr_db.close()
