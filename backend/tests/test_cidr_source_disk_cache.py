"""Persistent last-good on-disk cache for CIDR provider sources."""

import hashlib
import io
import ipaddress
import json
import os
import time
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest

from app.services.cidr.pipeline import db_service, dbip_geo
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService
from app.services.cidr.pipeline.dbip_geo import DbipGeo

URL = "https://example.test/provider.txt"
PAYLOAD = "10.0.0.0/24\n10.1.0.0/24\n"
CACHED_CIDRS = {"10.0.0.0/24", "10.1.0.0/24"}


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    cache_dir = tmp_path / "staging" / "source_cache"
    monkeypatch.setattr(db_service, "_source_disk_cache_dir", lambda: cache_dir)
    monkeypatch.setattr(CidrDbUpdaterService, "_source_cache", {})
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    monkeypatch.delenv("CIDR_DB_SOURCE_DISK_CACHE_MAX_AGE_SECONDS", raising=False)
    return cache_dir


def _service():
    # __init__ opens sessions; the download helpers do not use them.
    return CidrDbUpdaterService.__new__(CidrDbUpdaterService)


def _sources(*, url=URL, name="test"):
    return [{"name": name, "url": url, "format": "cidr_text", "timeout": 5}]


def _write_entry(fetched_at, *, url=URL, payload=PAYLOAD):
    path = db_service._source_disk_cache_path(url, "cidr_text")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "url": url,
                "format": "cidr_text",
                "fetched_at": fetched_at,
                "payload": payload,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_successful_fetch_writes_disk_cache(monkeypatch):
    monkeypatch.setattr(db_service, "_download_text", lambda url, timeout=45: PAYLOAD)

    items, _source_used = _service()._download_cidrs_with_meta(_sources())

    assert {item["cidr"] for item in items} == CACHED_CIDRS
    path = db_service._source_disk_cache_path(URL, "cidr_text")
    entry = json.loads(path.read_text(encoding="utf-8"))
    assert entry["url"] == URL
    assert entry["format"] == "cidr_text"
    assert entry["payload"] == PAYLOAD
    assert entry["fetched_at"] > 0
    # Atomic write must not leave temp files behind.
    assert list(path.parent.glob("*.tmp")) == []


def test_live_memory_cache_skips_http(monkeypatch):
    calls = []

    def fake_download(url, timeout=45):
        calls.append(url)
        return PAYLOAD

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    svc = _service()

    svc._download_cidrs_with_meta(_sources())
    svc._download_cidrs_with_meta(_sources())

    assert len(calls) == 1


def test_upstream_failure_serves_stale_disk_cache(monkeypatch):
    monkeypatch.setattr(db_service, "_download_text", lambda url, timeout=45: PAYLOAD)
    svc = _service()
    svc._download_cidrs_with_meta(_sources())

    # Drop the in-memory layer so only the disk fallback can answer.
    monkeypatch.setattr(CidrDbUpdaterService, "_source_cache", {})

    def timeout_download(url, timeout=45):
        raise TimeoutError("upstream timed out")

    monkeypatch.setattr(db_service, "_download_text", timeout_download)

    items, _source_used, details = svc._download_cidrs_with_meta(
        _sources(), return_source_details=True
    )

    assert {item["cidr"] for item in items} == CACHED_CIDRS
    assert details[0]["status"] == "ok"
    assert details[0]["cache_hit"] is True
    assert details[0]["stale"] is True


def test_expired_disk_cache_is_not_used(monkeypatch):
    monkeypatch.setattr(db_service, "SOURCE_DISK_CACHE_MAX_AGE_SECONDS", 60)
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    _write_entry(time.time() - 3600)

    def timeout_download(url, timeout=45):
        raise TimeoutError("upstream timed out")

    monkeypatch.setattr(db_service, "_download_text", timeout_download)

    with pytest.raises(ValueError):
        _service()._download_cidrs_with_meta(_sources())


def test_lru_eviction_keeps_fresh_entries(monkeypatch):
    now = time.time()
    paths = [
        _write_entry(now - 300, url=f"https://example.test/a{i}.txt") for i in range(3)
    ]
    # Fast writes can share an mtime on tmpfs. Set the eviction order explicitly.
    for i, path in enumerate(paths):
        os.utime(path, (now - 3 + i, now - 3 + i))
    oldest, fresh_one, fresh_two = paths
    total = sum(path.stat().st_size for path in paths)
    # Evicting the single oldest entry is exactly enough to fit the limit.
    monkeypatch.setattr(
        db_service, "SOURCE_DISK_CACHE_MAX_BYTES", total - oldest.stat().st_size
    )
    db_service._prune_source_disk_cache()

    assert not oldest.exists()
    assert fresh_one.exists()
    assert fresh_two.exists()


def test_disk_cache_errors_do_not_break_refresh(tmp_path, monkeypatch):
    # Point the cache at a path that cannot be created (a file in the way).
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(db_service, "_source_disk_cache_dir", lambda: blocker / "source_cache")
    monkeypatch.setattr(db_service, "_download_text", lambda url, timeout=45: PAYLOAD)

    items, _source_used = _service()._download_cidrs_with_meta(_sources())

    assert {item["cidr"] for item in items} == CACHED_CIDRS
    assert Path(blocker).is_file()


class _FakeResponse:
    def __init__(self, body, headers=None, chunk_size=7, final_url=None):
        self._stream = io.BytesIO(body)
        self.headers = headers or {}
        self._chunk_size = chunk_size
        self._final_url = final_url

    def geturl(self):
        return self._final_url

    def read(self, size=-1):
        if size is None or size < 0:
            size = self._chunk_size
        return self._stream.read(min(size, self._chunk_size))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._stream.close()
        return False


def _ip(text):
    return int(ipaddress.IPv4Address(text))


def _range(start, end, code):
    return (_ip(start), _ip(end), code)


def _csv_body(rows):
    return "".join(f"{start},{end},{code}\n" for start, end, code in rows).encode("ascii")


def _asset_date(days=0):
    return format_datetime(datetime.now(timezone.utc) + timedelta(days=days), usegmt=True)


def _install_fake_urlopen(
    monkeypatch,
    *,
    csv_body,
    checksum_body=None,
    last_modified=None,
    csv_headers=None,
    delay=0.0,
    final_urls=None,
):
    if checksum_body is None:
        digest = hashlib.sha256(csv_body).hexdigest()
        checksum_body = f"{digest}  {dbip_geo.DBIP_CSV_FILENAME}\n".encode("ascii")
    if last_modified is None:
        last_modified = _asset_date()
    calls = []

    def fake_urlopen(url, timeout=None):
        calls.append((str(url), timeout))
        if delay:
            time.sleep(delay)
        final_url = (final_urls or {}).get(str(url), str(url))
        if str(url) == dbip_geo.DBIP_CHECKSUM_URL:
            return _FakeResponse(
                checksum_body,
                {"Content-Length": str(len(checksum_body))},
                final_url=final_url,
            )
        if str(url) == dbip_geo.DBIP_CSV_URL:
            headers = {
                "Last-Modified": last_modified,
                "Content-Length": str(len(csv_body)),
            }
            headers.update(csv_headers or {})
            return _FakeResponse(csv_body, headers, final_url=final_url)
        raise AssertionError(f"unexpected URL: {url}")

    monkeypatch.setattr(dbip_geo.request, "urlopen", fake_urlopen)
    return calls


def test_dbip_geo_checksum_mismatch_fails_once_per_instance(monkeypatch):
    csv_body = _csv_body([_range("10.0.0.0", "10.0.0.255", "DE")])
    checksum_body = f"{'0' * 64}  {dbip_geo.DBIP_CSV_FILENAME}\n".encode("ascii")
    calls = _install_fake_urlopen(
        monkeypatch,
        csv_body=csv_body,
        checksum_body=checksum_body,
    )
    geo = DbipGeo()
    items = [{"cidr": "10.0.0.0/24", "region": None, "countries": None}]

    with pytest.raises(ValueError):
        geo.enrich(items)
    assert geo.version is None
    with pytest.raises(ValueError):
        geo.enrich(items)
    assert len(calls) == 2


@pytest.mark.parametrize("days", [-46, 2])
def test_dbip_geo_rejects_stale_and_future_asset_date(monkeypatch, days):
    csv_body = _csv_body([_range("10.0.0.0", "10.0.0.255", "DE")])
    _install_fake_urlopen(
        monkeypatch,
        csv_body=csv_body,
        last_modified=_asset_date(days=days),
    )

    with pytest.raises(ValueError):
        DbipGeo().enrich([{"cidr": "10.0.0.0/24", "region": None, "countries": None}])


def test_dbip_geo_splits_country_boundaries_and_preserves_region_and_geo(monkeypatch):
    rows = [
        _range("1.2.3.0", "1.2.3.127", "AU"),
        _range("1.2.3.128", "1.2.3.191", "CN"),
        _range("1.2.3.192", "1.2.3.255", "CN"),
    ]
    _install_fake_urlopen(monkeypatch, csv_body=_csv_body(rows))
    geo = DbipGeo()

    result = geo.enrich([
        {"cidr": "1.2.3.0/24", "region": "edge-eu", "countries": None},
        {"cidr": "1.2.3.0/25", "region": None, "countries": ["DE"]},
    ])

    assert geo.version == datetime.now(timezone.utc).date().isoformat()
    assert result == [
        {"cidr": "1.2.3.0/25", "region": "edge-eu", "countries": ["AU"]},
        {"cidr": "1.2.3.128/25", "region": "edge-eu", "countries": ["CN"]},
        {"cidr": "1.2.3.0/25", "region": None, "countries": ["DE"]},
    ]


def test_dbip_geo_partial_edge_ranges_keep_exact_minimal_union(monkeypatch):
    rows = [
        _range("10.0.0.0", "10.0.0.191", "AU"),
        _range("10.0.0.192", "10.0.1.63", "CN"),
        _range("10.0.1.64", "10.0.1.255", "CN"),
    ]
    _install_fake_urlopen(monkeypatch, csv_body=_csv_body(rows))
    geo = DbipGeo()

    result = geo.enrich([{"cidr": "10.0.0.128/25", "region": None, "countries": None}])

    assert result == [
        {"cidr": "10.0.0.128/26", "region": None, "countries": ["AU"]},
        {"cidr": "10.0.0.192/26", "region": None, "countries": ["CN"]},
    ]
    ranges = [
        (
            int(ipaddress.ip_network(item["cidr"]).network_address),
            int(ipaddress.ip_network(item["cidr"]).broadcast_address) + 1,
        )
        for item in result
    ]
    assert ranges == [
        (_ip("10.0.0.128"), _ip("10.0.0.192")),
        (_ip("10.0.0.192"), _ip("10.0.1.0")),
    ]


@pytest.mark.parametrize(
    "rows",
    [
        [_range("10.0.0.0", "10.0.0.127", "AU")],
        [_range("10.0.0.0", "10.0.0.255", "ZZ")],
        [_range("10.0.0.0", "10.0.0.127", "DE"), _range("10.0.0.64", "10.0.0.255", "FR")],
        [],
    ],
)
def test_dbip_geo_rejects_uncovered_pseudo_and_invalid_dataset(monkeypatch, rows):
    _install_fake_urlopen(monkeypatch, csv_body=_csv_body(rows))

    with pytest.raises(ValueError):
        DbipGeo().enrich([{"cidr": "10.0.0.0/24", "region": None, "countries": None}])


@pytest.mark.parametrize(
    "items",
    [
        [],
        None,
        [{"cidr": ""}],
        [{"cidr": "2001:db8::/32"}],
        [{"cidr": "10.0.0.0/0"}],
        [{"cidr": "10.0.0.0/24", "countries": 123}],
    ],
)
def test_dbip_geo_rejects_invalid_or_empty_items_without_loading(monkeypatch, items):
    calls = _install_fake_urlopen(
        monkeypatch,
        csv_body=_csv_body([_range("10.0.0.0", "10.0.0.255", "DE")]),
    )

    with pytest.raises(ValueError):
        DbipGeo().enrich(items)
    assert calls == []


def test_dbip_geo_is_lazy_thread_safe_and_loads_once(monkeypatch):
    csv_body = _csv_body([_range("10.0.0.0", "10.0.0.255", "DE")])
    calls = _install_fake_urlopen(monkeypatch, csv_body=csv_body, delay=0.02)
    geo = DbipGeo()
    items = [{"cidr": "10.0.0.0/24", "region": None, "countries": None}]

    assert geo.version is None
    assert calls == []
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: geo.enrich(items), range(4)))

    assert results == [[{"cidr": "10.0.0.0/24", "region": None, "countries": ["DE"]}]] * 4
    assert len(calls) == 2
    assert geo.version == datetime.now(timezone.utc).date().isoformat()


def test_dbip_geo_failed_property_tracks_load_outcome(monkeypatch):
    csv_body = _csv_body([_range("10.0.0.0", "10.0.0.255", "DE")])
    items = [{"cidr": "10.0.0.0/24", "region": None, "countries": None}]
    _install_fake_urlopen(
        monkeypatch,
        csv_body=csv_body,
        checksum_body=f"{'0' * 64}  {dbip_geo.DBIP_CSV_FILENAME}\n".encode("ascii"),
    )
    failed_geo = DbipGeo()
    assert failed_geo.failed is False

    with pytest.raises(ValueError):
        failed_geo.enrich(items)

    assert failed_geo.failed is True

    _install_fake_urlopen(monkeypatch, csv_body=csv_body)
    ok_geo = DbipGeo()
    assert ok_geo.failed is False
    ok_geo.enrich(items)
    assert ok_geo.failed is False


def test_dbip_geo_deadline_exceeded_marks_failed(monkeypatch):
    csv_body = _csv_body([_range("10.0.0.0", "10.0.0.255", "DE")])
    calls = _install_fake_urlopen(monkeypatch, csv_body=csv_body)
    clock = {"now": 0.0}

    def fake_monotonic():
        clock["now"] += 3.0
        return clock["now"]

    monkeypatch.setattr(dbip_geo, "time", types.SimpleNamespace(monotonic=fake_monotonic))
    monkeypatch.setattr(dbip_geo, "DOWNLOAD_DEADLINE_SECONDS", 5)
    geo = DbipGeo()

    with pytest.raises(ValueError):
        geo.enrich([{"cidr": "10.0.0.0/24", "region": None, "countries": None}])

    assert geo.failed is True
    assert len(calls) == 1


@pytest.mark.parametrize("target", [dbip_geo.DBIP_CHECKSUM_URL, dbip_geo.DBIP_CSV_URL])
def test_dbip_geo_rejects_non_https_final_url(monkeypatch, target):
    csv_body = _csv_body([_range("10.0.0.0", "10.0.0.255", "DE")])
    _install_fake_urlopen(
        monkeypatch,
        csv_body=csv_body,
        final_urls={target: "http://insecure.test/dbip.csv"},
    )
    geo = DbipGeo()

    with pytest.raises(ValueError):
        geo.enrich([{"cidr": "10.0.0.0/24", "region": None, "countries": None}])

    assert geo.failed is True
