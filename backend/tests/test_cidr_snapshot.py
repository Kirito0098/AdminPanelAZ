"""Снимок CIDR-БД: сборка в CI и загрузка в панели.

Экспорт и импорт идут на отдельных SQLite-файлах в tmp_path, сеть не используется.
"""

import hashlib
import http.client
import json
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models as m
from app.cidr_database import CidrBase
from app.database import Base
from app.services.cidr import snapshot
from app.services.cidr.pipeline import cidr_csv_import, dbip_geo
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService
from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY, PROVIDER_SOURCES

KEY_A, KEY_B = [key for key in PROVIDER_SOURCES if key != CUSTOM_PROVIDER_KEY][:2]
NET_1 = "8.8.8.0/24"
NET_2 = "1.1.1.0/24"
NET_3 = "9.9.9.0/24"
WORKFLOW_PATH = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "cidr-snapshot.yml"


def _open(root):
    root.mkdir()
    main_engine = create_engine(f"sqlite:///{root / 'adminpanel.db'}")
    Base.metadata.create_all(main_engine)
    cidr_path = root / "cidr.db"
    cidr_engine = create_engine(f"sqlite:///{cidr_path}")
    CidrBase.metadata.create_all(cidr_engine)
    return sessionmaker(bind=main_engine)(), sessionmaker(bind=cidr_engine)(), cidr_path


def _seed(
    db,
    cidr_db,
    key,
    cidrs,
    *,
    status="ok",
    region=None,
    countries=None,
    last_refreshed_at=None,
    source_used="ripe-stat",
):
    db.add(
        m.ProviderMeta(
            provider_key=key,
            cidr_count=len(cidrs),
            refresh_status=status,
            source_used=source_used,
            expected_asn_min=1,
            asn_count=1,
            active_asn_count=1,
            anomaly_level="none",
            last_refreshed_at=last_refreshed_at,
        )
    )
    db.add(m.ProviderAsn(provider_key=key, asn=64500, active=True, status="ok", prefix_count=len(cidrs)))
    geo_countries = countries if countries is not None else ("DE,FR" if region else None)
    for cidr in cidrs:
        cidr_db.add(
            m.ProviderCidr(
                provider_key=key,
                cidr=cidr,
                region_scope=region,
                country_codes=geo_countries,
            )
        )
    db.commit()
    cidr_db.commit()


def _pool(cidr_db, key):
    cidr_db.expire_all()
    return {row.cidr for row in cidr_db.query(m.ProviderCidr).filter_by(provider_key=key)}


def _write_archive(
    path: Path, providers_cidrs, *, created_at=None, asns=None, schema_version=None, countries=""
):
    providers = {}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for key, cidrs in providers_cidrs.items():
            payload = "".join(f'{cidr},,"{countries}"\n' for cidr in cidrs).encode("utf-8")
            member = f"providers/{key}.csv"
            archive.writestr(member, payload)
            providers[key] = {
                "file": member,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "cidr_count": len(cidrs),
                "status": "ok",
                "source": "ripe-stat",
                "expected_asn_min": 1,
                "asn_count": 1,
                "active_asn_count": 1,
                "anomaly_level": "none",
                "anomaly_reason": None,
                "asns": asns
                if asns is not None
                else [{"asn": 64500, "status": "ok", "error": None, "prefix_count": len(cidrs)}],
            }
        manifest = {
            "schema_version": snapshot.SCHEMA_VERSION if schema_version is None else schema_version,
            "created_at": (created_at or datetime.now(timezone.utc)).isoformat(),
            "commit": "abc",
            "providers": providers,
        }
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    return path


def _rewrite(path, mutate):
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    mutate(members)
    with zipfile.ZipFile(path, "w") as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)


@pytest.fixture
def source(tmp_path):
    db, cidr_db, _ = _open(tmp_path / "source")
    yield db, cidr_db
    db.close()
    cidr_db.close()


@pytest.fixture
def dest(tmp_path, monkeypatch):
    db, cidr_db, cidr_path = _open(tmp_path / "dest")
    monkeypatch.setattr(cidr_csv_import, "get_staging_dir", lambda: tmp_path / "staging")
    monkeypatch.setattr(cidr_csv_import, "get_sqlite_db_path", lambda: cidr_path)
    yield db, cidr_db
    db.close()
    cidr_db.close()


@pytest.fixture
def archive(source, tmp_path):
    db, cidr_db = source
    _seed(db, cidr_db, KEY_A, [NET_1, NET_2], region="eu")
    _seed(db, cidr_db, KEY_B, [NET_3])
    path = tmp_path / "snapshot.zip"
    snapshot.export_snapshot(db, cidr_db, path, commit="abc")
    return path


class _FakeResponse:
    def __init__(self, payload: bytes, *, headers=None, fail_first=0, error=None):
        self._payload = payload
        self._pos = 0
        self.headers = headers or {}
        self.read_sizes: list[int] = []
        self._fail_first = fail_first
        self._error = error
        self._reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, amt: int = -1) -> bytes:
        self.read_sizes.append(amt)
        self._reads += 1
        if self._reads <= self._fail_first and self._error is not None:
            raise self._error
        if amt is None or amt < 0:
            chunk = self._payload[self._pos :]
        else:
            chunk = self._payload[self._pos : self._pos + amt]
        self._pos += len(chunk)
        return chunk


def _url_of(request) -> str:
    return getattr(request, "full_url", str(request))


def test_export_keeps_only_usable_non_local_providers(source, tmp_path):
    db, cidr_db = source
    _seed(db, cidr_db, KEY_A, [NET_1])
    _seed(db, cidr_db, KEY_B, [NET_2], status="error")
    _seed(db, cidr_db, CUSTOM_PROVIDER_KEY, [NET_3])

    manifest = snapshot.export_snapshot(db, cidr_db, tmp_path / "out.zip")

    assert set(manifest["providers"]) == {KEY_A}
    assert manifest["providers"][KEY_A]["cidr_count"] == 1


def test_export_without_usable_providers_is_refused(source, tmp_path):
    db, cidr_db = source
    _seed(db, cidr_db, KEY_A, [NET_1], status="error")

    with pytest.raises(snapshot.SnapshotError):
        snapshot.export_snapshot(db, cidr_db, tmp_path / "out.zip")
    assert not (tmp_path / "out.zip").exists()


def test_import_restores_pool_meta_and_asns(archive, dest):
    db, cidr_db = dest

    result = snapshot.import_snapshot(db, archive, triggered_by="snapshot:test")

    assert result["status"] == "ok"
    assert result["providers_updated"] == 2
    assert _pool(cidr_db, KEY_A) == {NET_1, NET_2}
    assert _pool(cidr_db, KEY_B) == {NET_3}
    meta = db.query(m.ProviderMeta).filter_by(provider_key=KEY_A).one()
    assert (meta.refresh_status, meta.cidr_count, meta.active_asn_count) == ("ok", 2, 1)
    assert meta.source_used == "snapshot:ripe-stat"
    assert [row.asn for row in db.query(m.ProviderAsn).filter_by(provider_key=KEY_A, active=True)] == [64500]
    geo = cidr_db.query(m.ProviderCidr).filter_by(provider_key=KEY_A, cidr=NET_1).one()
    assert (geo.region_scope, geo.country_codes) == ("eu", "DE,FR")
    plain = cidr_db.query(m.ProviderCidr).filter_by(provider_key=KEY_B).one()
    assert (plain.region_scope, plain.country_codes) == (None, None)
    log = db.query(m.CidrDbRefreshLog).one()
    assert (log.status, log.triggered_by, log.total_cidrs) == ("ok", "snapshot:test", 3)


def test_corrupted_provider_keeps_previous_pool(archive, dest):
    db, cidr_db = dest
    _seed(db, cidr_db, KEY_B, [NET_1, NET_2])
    _rewrite(archive, lambda members: members.update({f"providers/{KEY_B}.csv": b"192.0.2.0/24,,\n"}))

    result = snapshot.import_snapshot(db, archive, triggered_by="snapshot:test")

    assert result["status"] == "partial"
    assert result["per_provider"][KEY_B]["status"] == "error"
    assert result["per_provider"][KEY_A]["status"] == "ok"
    assert _pool(cidr_db, KEY_B) == {NET_1, NET_2}
    assert _pool(cidr_db, KEY_A) == {NET_1, NET_2}


def test_pool_drop_of_half_or_more_is_skipped(archive, dest):
    db, cidr_db = dest
    previous = [f"10.0.{index}.0/24" for index in range(10)]
    _seed(db, cidr_db, KEY_A, previous)

    result = snapshot.import_snapshot(db, archive, triggered_by="snapshot:test")

    assert result["per_provider"][KEY_A]["status"] == "skipped"
    assert _pool(cidr_db, KEY_A) == set(previous)
    assert result["per_provider"][KEY_B]["status"] == "ok"


def test_newer_schema_is_rejected_before_any_write(archive, dest):
    db, cidr_db = dest

    def _bump(members):
        manifest = json.loads(members["manifest.json"])
        manifest["schema_version"] = snapshot.SCHEMA_VERSION + 1
        members["manifest.json"] = json.dumps(manifest).encode()

    _rewrite(archive, _bump)

    with pytest.raises(snapshot.SnapshotError):
        snapshot.import_snapshot(db, archive, triggered_by="snapshot:test")
    assert db.query(m.CidrDbRefreshLog).count() == 0
    assert _pool(cidr_db, KEY_A) == set()


def test_asset_name_contains_schema_version():
    versioned = f"-v{snapshot.SCHEMA_VERSION}.zip"
    assert snapshot.SNAPSHOT_ASSET.endswith(versioned)
    assert snapshot.snapshot_url().endswith(snapshot.SNAPSHOT_ASSET)
    assert snapshot.snapshot_url(".sha256").endswith(f"{snapshot.SNAPSHOT_ASSET}.sha256")


def test_workflow_asset_name_matches_snapshot_module():
    doc = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert doc["env"]["SNAPSHOT_ASSET"] == snapshot.SNAPSHOT_ASSET


def test_download_converts_incomplete_read_to_snapshot_error(tmp_path, monkeypatch):
    payload = b"zip-bytes"
    good = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    def fake_urlopen(request, timeout=None):
        url = _url_of(request)
        if url.endswith(".sha256"):
            return _FakeResponse(f"{good}  {snapshot.SNAPSHOT_ASSET}\n".encode())
        return _FakeResponse(b"", fail_first=1000, error=http.client.IncompleteRead(b"partial"))

    monkeypatch.setattr(snapshot.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(snapshot.SnapshotError) as exc:
        snapshot.download_snapshot(tmp_path)
    assert "IncompleteRead" not in str(exc.value)


def test_download_retries_transient_timeout(tmp_path, monkeypatch):
    payload = b"zip-bytes"
    good = hashlib.sha256(payload).hexdigest()
    archive_attempts = {"count": 0}
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    def fake_urlopen(request, timeout=None):
        url = _url_of(request)
        if url.endswith(".sha256"):
            return _FakeResponse(f"{good}  {snapshot.SNAPSHOT_ASSET}\n".encode())
        archive_attempts["count"] += 1
        if archive_attempts["count"] == 1:
            raise TimeoutError("timed out")
        return _FakeResponse(payload, headers={"Content-Length": str(len(payload))})

    monkeypatch.setattr(snapshot.urllib.request, "urlopen", fake_urlopen)

    path = snapshot.download_snapshot(tmp_path)
    assert path.read_bytes() == payload
    assert archive_attempts["count"] == 2


def test_download_retries_checksum_pair_once(tmp_path, monkeypatch):
    payload_old = b"old-zip"
    payload_new = b"new-zip"
    old_hash = hashlib.sha256(payload_old).hexdigest()
    new_hash = hashlib.sha256(payload_new).hexdigest()
    checks = {"count": 0}
    archives = {"count": 0}
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    def fake_urlopen(request, timeout=None):
        url = _url_of(request)
        if url.endswith(".sha256"):
            checks["count"] += 1
            value = old_hash if checks["count"] == 1 else new_hash
            return _FakeResponse(f"{value}  {snapshot.SNAPSHOT_ASSET}\n".encode())
        archives["count"] += 1
        return _FakeResponse(payload_new)

    monkeypatch.setattr(snapshot.urllib.request, "urlopen", fake_urlopen)

    path = snapshot.download_snapshot(tmp_path)
    assert path.read_bytes() == payload_new
    assert checks["count"] == 2
    assert archives["count"] == 2


def test_download_checksum_mismatch_raises_snapshot_error(tmp_path, monkeypatch):
    good = hashlib.sha256(b"expected").hexdigest()
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    def fake_urlopen(request, timeout=None):
        url = _url_of(request)
        if url.endswith(".sha256"):
            return _FakeResponse(f"{good}  {snapshot.SNAPSHOT_ASSET}\n".encode())
        return _FakeResponse(b"other-bytes")

    monkeypatch.setattr(snapshot.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(snapshot.SnapshotError):
        snapshot.download_snapshot(tmp_path)
    assert not (tmp_path / snapshot.SNAPSHOT_ASSET).exists()


@pytest.mark.parametrize(
    "bad_cidr",
    ["10.0.0.0/8", "0.0.0.0/1", "127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4", "100.64.0.0/10"],
)
def test_private_and_reserved_ranges_are_rejected(tmp_path, dest, bad_cidr):
    db, cidr_db = dest
    archive_path = _write_archive(tmp_path / "bad.zip", {KEY_A: [bad_cidr]})

    result = snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")

    assert result["per_provider"][KEY_A]["status"] == "error"
    assert _pool(cidr_db, KEY_A) == set()


def test_unreasonable_pool_growth_is_skipped(tmp_path, dest):
    db, cidr_db = dest
    previous = [f"8.8.{index}.0/24" for index in range(10)]
    _seed(db, cidr_db, KEY_A, previous)
    grown = [f"8.8.{index}.0/24" for index in range(100, 131)]
    archive_path = _write_archive(tmp_path / "growth.zip", {KEY_A: grown})

    result = snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")

    assert result["per_provider"][KEY_A]["status"] == "skipped"
    assert _pool(cidr_db, KEY_A) == set(previous)


def test_absolute_provider_limit_works_with_empty_previous_pool(tmp_path, dest, monkeypatch):
    db, cidr_db = dest
    monkeypatch.setattr(snapshot, "MAX_PROVIDER_CIDRS", 5, raising=False)
    cidrs = [f"8.8.{index}.0/24" for index in range(6)]
    archive_path = _write_archive(tmp_path / "huge.zip", {KEY_A: cidrs})

    result = snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")

    assert result["per_provider"][KEY_A]["status"] == "skipped"
    assert _pool(cidr_db, KEY_A) == set()


def test_bad_manifest_asns_returns_provider_error_without_running_log(archive, dest):
    db, cidr_db = dest

    def _break_asns(members):
        manifest = json.loads(members["manifest.json"])
        manifest["providers"][KEY_A]["asns"] = [{"status": "ok"}]
        members["manifest.json"] = json.dumps(manifest).encode()

    _rewrite(archive, _break_asns)

    result = snapshot.import_snapshot(db, archive, triggered_by="snapshot:test")

    info = result["per_provider"][KEY_A]
    assert info["status"] == "error"
    assert info["error"]
    assert "'asn'" not in info["error"]
    log = db.query(m.CidrDbRefreshLog).one()
    assert log.status != "running"
    assert log.finished_at is not None


def test_persist_exception_finalizes_refresh_log(tmp_path, archive, dest, monkeypatch):
    db, cidr_db = dest

    def exploding_persist(self, **kwargs):
        raise RuntimeError("'asn'")

    monkeypatch.setattr(CidrDbUpdaterService, "_persist_provider_refresh_context", exploding_persist)

    result = snapshot.import_snapshot(db, archive, triggered_by="snapshot:test")

    log = db.query(m.CidrDbRefreshLog).one()
    assert log.status != "running"
    assert log.finished_at is not None
    assert log.error is None or "'asn'" not in log.error
    for info in result["per_provider"].values():
        assert "'asn'" not in str(info.get("error") or "")


def test_download_streams_archive_in_chunks(tmp_path, monkeypatch):
    payload = b"x" * 5000
    good = hashlib.sha256(payload).hexdigest()
    requests: list[int] = []

    def fake_urlopen(request, timeout=None):
        url = _url_of(request)
        if url.endswith(".sha256"):
            return _FakeResponse(f"{good}  {snapshot.SNAPSHOT_ASSET}\n".encode())
        response = _FakeResponse(payload, headers={"Content-Length": str(len(payload))})
        requests.append(response)
        return response

    monkeypatch.setattr(snapshot.urllib.request, "urlopen", fake_urlopen)

    path = snapshot.download_snapshot(tmp_path)
    assert path.read_bytes() == payload
    chunk_limit = getattr(snapshot, "DOWNLOAD_CHUNK_BYTES", 1024 * 1024)
    assert requests
    assert max(requests[0].read_sizes) <= chunk_limit


def test_import_rejects_total_uncompressed_over_limit(tmp_path, dest, monkeypatch):
    db, cidr_db = dest
    monkeypatch.setattr(snapshot, "MAX_TOTAL_UNCOMPRESSED_BYTES", 20, raising=False)
    archive_path = _write_archive(tmp_path / "big.zip", {KEY_A: [NET_1], KEY_B: [NET_2]})

    with pytest.raises(snapshot.SnapshotError):
        snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")
    assert db.query(m.CidrDbRefreshLog).count() == 0


def test_snapshot_workdir_is_under_backup_root_and_cleans_up(tmp_path, monkeypatch):
    root = tmp_path / "backups"
    monkeypatch.setattr(snapshot, "get_snapshot_temp_root", lambda: root, raising=False)

    with snapshot.snapshot_workdir() as workdir:
        assert workdir.parent == root
        (workdir / "file").write_text("data")
        saved = workdir

    assert not saved.exists()
    assert not any(root.iterdir())


def test_stale_snapshot_is_rejected(tmp_path, dest):
    db, cidr_db = dest
    created = datetime.now(timezone.utc) - timedelta(days=30)
    archive_path = _write_archive(tmp_path / "stale.zip", {KEY_A: [NET_1]}, created_at=created)

    with pytest.raises(snapshot.SnapshotError):
        snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")
    assert db.query(m.CidrDbRefreshLog).count() == 0


def test_newer_local_pool_is_skipped_and_reported(tmp_path, dest):
    db, cidr_db = dest
    created = datetime.now(timezone.utc) - timedelta(days=1)
    previous = ["8.8.100.0/24"]
    _seed(
        db,
        cidr_db,
        KEY_A,
        previous,
        last_refreshed_at=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    archive_path = _write_archive(tmp_path / "old.zip", {KEY_A: [NET_1], KEY_B: [NET_2]}, created_at=created)

    result = snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")

    assert result["per_provider"][KEY_A]["status"] == "skipped"
    assert _pool(cidr_db, KEY_A) == set(previous)
    assert result["per_provider"][KEY_B]["status"] == "ok"
    assert result["status"] == "partial"
    assert KEY_A in result["message"]


@pytest.mark.parametrize("recovers", [False, True])
def test_snapshot_retries_only_partial_provider_and_requires_recovery(dest, tmp_path, monkeypatch, capsys, recovers):
    from app import cidr_database, database
    from app.services.cidr.pipeline import db_service, provider_sources

    db, cidr_db = dest
    monkeypatch.setattr(database, "engine", db.get_bind())
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(cidr_database, "cidr_engine", cidr_db.get_bind())
    monkeypatch.setattr(cidr_database, "CidrSessionLocal", lambda: cidr_db)
    monkeypatch.setattr(db_service, "_source_disk_cache_dir", lambda: tmp_path / "cache")
    monkeypatch.setattr(CidrDbUpdaterService, "_source_cache", {})
    monkeypatch.setattr(db_service, "SOURCE_FETCH_RETRIES", 1)
    monkeypatch.setattr(snapshot.time, "sleep", lambda _: None)
    monkeypatch.setattr(provider_sources, "PROVIDER_SOURCES", {
        KEY_A: [{"name": "plain", "url": "plain", "format": "cidr_text"},
                {"name": "geo", "url": "geo", "format": "ripe_geo_json"}],
        KEY_B: [{"name": "other", "url": "other", "format": "cidr_text"}],
    })
    calls = []

    def download(url, timeout):
        calls.append(url)
        if url != "geo":
            return NET_1 if url == "plain" else NET_2
        if not recovers or calls.count(url) == 1:
            raise OSError("HTTP Error 500: upstream\n::warning::unexpected")
        return json.dumps({"data": {"located_resources": [
            {"locations": [{"country": "US", "resources": [NET_1]}]},
        ]}})

    monkeypatch.setattr(db_service, "_download_text", download)
    out = tmp_path / "snapshot.zip"
    if recovers:
        manifest = snapshot.build_snapshot(out)
        assert manifest["providers"][KEY_A]["status"] == "ok"
        assert out.is_file()
    else:
        with pytest.raises(snapshot.SnapshotError):
            snapshot.build_snapshot(out)
        assert not out.exists()
    assert calls.count("geo") == 2
    assert calls.count("other") == 1
    log = capsys.readouterr().err
    assert any(KEY_A in line and "geo" in line and "HTTP Error 500" in line for line in log.splitlines())
    assert "::warning::" not in log


@pytest.mark.parametrize("recovers", [True, False])
def test_snapshot_ci_reports_fallback_and_reuses_service_for_retry(dest, tmp_path, monkeypatch, capsys, recovers):
    from app import cidr_database, database
    from app.services.cidr.pipeline import db_service, provider_sources

    db, cidr_db = dest
    monkeypatch.setattr(database, "engine", db.get_bind())
    monkeypatch.setattr(database, "SessionLocal", lambda: db)
    monkeypatch.setattr(cidr_database, "cidr_engine", cidr_db.get_bind())
    monkeypatch.setattr(cidr_database, "CidrSessionLocal", lambda: cidr_db)
    monkeypatch.setattr(snapshot.time, "sleep", lambda _: None)
    monkeypatch.setattr(provider_sources, "PROVIDER_SOURCES", {
        KEY_A: [{"name": "plain", "url": "plain", "format": "cidr_text"}],
        KEY_B: [{"name": "other", "url": "other", "format": "cidr_text"}],
    })
    instances = []
    calls = []

    class FakeUpdater:
        def __init__(self, *, db, cidr_db=None):
            self.db = db
            self.cidr_db = cidr_db
            instances.append(self)

        def refresh_all_providers(self, *, triggered_by, selected_files=None, **kwargs):
            calls.append((id(self), selected_files))
            if selected_files is None:
                _seed(self.db, self.cidr_db, KEY_A, [NET_1], status="partial", source_used="plain")
                _seed(self.db, self.cidr_db, KEY_B, [NET_2], source_used="ripe-stat")
                return {
                    "status": "partial",
                    "providers_updated": 2,
                    "providers_failed": 0,
                    "per_provider": {
                        KEY_A: {
                            "status": "partial",
                            "cidr_count": 1,
                            "source": "plain",
                            "error": None,
                            "partial_reasons_by_source": [{"source": "dbip", "reason": "ValueError: unavailable"}],
                            "source_details": [],
                        },
                        KEY_B: {
                            "status": "ok",
                            "cidr_count": 1,
                            "source": "ripe-stat",
                            "error": None,
                            "partial_reasons_by_source": [],
                            "source_details": [],
                        },
                    },
                }
            meta = self.db.query(m.ProviderMeta).filter_by(provider_key=KEY_A).one()
            meta.refresh_status = "ok" if recovers else "partial"
            meta.source_used = "dbip:2026-12-01; plain" if recovers else "plain"
            self.db.commit()
            info = {
                "status": "ok" if recovers else "partial",
                "cidr_count": 1,
                "source": "dbip:2026-12-01; plain" if recovers else "plain",
                "error": None,
                "partial_reasons_by_source": []
                if recovers
                else [{"source": "dbip", "reason": "ValueError: checksum mismatch"}],
                "source_details": [],
            }
            return {
                "status": "ok" if recovers else "partial",
                "providers_updated": 1,
                "providers_failed": 0,
                "per_provider": {KEY_A: info},
            }

    monkeypatch.setattr(db_service, "CidrDbUpdaterService", FakeUpdater)
    out = tmp_path / "ci.zip"
    if recovers:
        manifest = snapshot.build_snapshot(out)
        assert manifest["providers"][KEY_A]["provenance"]["version"] == "2026-12-01"
        assert out.is_file()
    else:
        with pytest.raises(snapshot.SnapshotError):
            snapshot.build_snapshot(out)
        assert not out.exists()
    assert len(instances) == 1
    assert [selected for _, selected in calls] == [None, [KEY_A]]
    assert all(instance_id == id(instances[0]) for instance_id, _ in calls)
    log = capsys.readouterr().err
    if recovers:
        assert any(
            KEY_A in line and "recovered via fallback" in line and "dbip:2026-12-01" in line
            for line in log.splitlines()
        )
        assert any("providers recovered via fallback" in line and KEY_A in line for line in log.splitlines())
    else:
        assert any(KEY_A in line and "checksum mismatch" in line for line in log.splitlines())
        assert any("снимок неполный, диагностика" in line and KEY_A in line for line in log.splitlines())


def test_export_require_all_refuses_incomplete_snapshot(source, tmp_path):
    db, cidr_db = source
    _seed(db, cidr_db, KEY_A, [NET_1])
    out = tmp_path / "incomplete.zip"

    with pytest.raises(snapshot.SnapshotError):
        snapshot.export_snapshot(db, cidr_db, out, require_all=True)
    assert not out.exists()


def test_export_adds_dbip_provenance_and_notice_when_used(source, tmp_path):
    db, cidr_db = source
    dbip_version, used_key = "2026-12-01", KEY_A
    _seed(db, cidr_db, KEY_A, [NET_1], source_used=f"dbip:{dbip_version}; ripe-stat")
    _seed(db, cidr_db, KEY_B, [NET_2], source_used="ripe-stat")
    out = tmp_path / "provenance.zip"

    manifest = snapshot.export_snapshot(db, cidr_db, out, commit="abc")

    assert manifest["schema_version"] == snapshot.SCHEMA_VERSION == 2
    assert manifest["providers"][KEY_A]["source"] == f"dbip:{dbip_version}; ripe-stat"
    provenance = manifest["providers"][KEY_A]["provenance"]
    assert provenance["version"] == dbip_version
    assert provenance["source"] == dbip_geo.DBIP_CSV_URL
    assert provenance["mirror"] == dbip_geo.DBIP_MIRROR_URL
    assert provenance["checksum"] == dbip_geo.DBIP_CHECKSUM_URL
    assert provenance["license"] == "CC BY 4.0"
    assert provenance["license_url"] == dbip_geo.DBIP_LICENSE_URL
    assert provenance["notice"] == snapshot.DBIP_NOTICE_MEMBER
    assert "https://db-ip.com" in provenance["attribution"]
    assert "https://creativecommons.org/licenses/by/4.0/" in provenance["attribution"]
    assert "provenance" not in manifest["providers"][KEY_B]
    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
        assert snapshot.DBIP_NOTICE_MEMBER in names
        notice = archive.read(snapshot.DBIP_NOTICE_MEMBER).decode("utf-8")
    for expected in (
        "DB-IP",
        "db-ip.com",
        dbip_geo.DBIP_LICENSE_URL,
        dbip_geo.DBIP_MIRROR_URL,
        dbip_geo.DBIP_CSV_URL,
        dbip_geo.DBIP_CHECKSUM_URL,
        dbip_version,
        used_key,
        "adapted",
    ):
        assert expected in notice
    assert KEY_B not in notice


def test_export_without_dbip_has_no_provenance_or_notice(source, tmp_path):
    db, cidr_db = source
    _seed(db, cidr_db, KEY_A, [NET_1])
    out = tmp_path / "plain.zip"

    manifest = snapshot.export_snapshot(db, cidr_db, out)

    assert "provenance" not in manifest["providers"][KEY_A]
    with zipfile.ZipFile(out) as archive:
        assert snapshot.DBIP_NOTICE_MEMBER not in archive.namelist()


@pytest.mark.parametrize("source_used", ["dbip:2026-12-01; ripe-stat", "snapshot:dbip:2026-12-01; ripe-stat"])
def test_dbip_snapshot_roundtrip_preserves_source(source, dest, tmp_path, monkeypatch, source_used):
    src_db, src_cidr_db = source
    _seed(src_db, src_cidr_db, KEY_A, [NET_1], source_used=source_used)
    monkeypatch.setattr(snapshot, "_snapshot_provider_keys", lambda: [KEY_A])
    path = tmp_path / "dbip.zip"
    manifest = snapshot.export_snapshot(src_db, src_cidr_db, path, require_all=True)
    assert manifest["providers"][KEY_A]["provenance"]["version"] == "2026-12-01"

    db, cidr_db = dest
    result = snapshot.import_snapshot(db, path, triggered_by="snapshot:test")

    assert result["status"] == "ok"
    assert result["per_provider"][KEY_A]["source"] == source_used
    assert result["per_provider"][KEY_A]["provenance"]["version"] == "2026-12-01"
    assert _pool(cidr_db, KEY_A) == {NET_1}
    meta = db.query(m.ProviderMeta).filter_by(provider_key=KEY_A).one()
    assert meta.source_used == f"snapshot:{source_used}"


def test_export_rejects_malformed_dbip_source_marker(source, tmp_path):
    db, cidr_db = source
    _seed(db, cidr_db, KEY_A, [NET_1], source_used="dbip:not-a-date; ripe-stat")
    out = tmp_path / "bad-dbip.zip"

    with pytest.raises(snapshot.SnapshotError):
        snapshot.export_snapshot(db, cidr_db, out)
    assert not out.exists()
    assert not out.with_name(out.name + ".tmp").exists()


@pytest.mark.parametrize("source_used", ["ripe-stat", "dbip:2026-12-01; ripe-stat"])
def test_export_require_all_refuses_partial_provider(source, tmp_path, monkeypatch, source_used):
    db, cidr_db = source
    _seed(db, cidr_db, KEY_A, [NET_1])
    _seed(db, cidr_db, KEY_B, [NET_2], status="partial", source_used=source_used)
    monkeypatch.setattr(snapshot, "_snapshot_provider_keys", lambda: [KEY_A, KEY_B])
    out = tmp_path / "partial.zip"

    with pytest.raises(snapshot.SnapshotError):
        snapshot.export_snapshot(db, cidr_db, out, require_all=True)
    assert not out.exists()
    assert not out.with_name(out.name + ".tmp").exists()


GEO_SPLIT = ["8.8.8.0/24", "8.8.9.0/24", "8.8.10.0/24", "8.8.11.0/24"]
GEO_WHOLE = ["8.8.8.0/22"]


def test_same_coverage_split_into_more_cidrs_is_accepted(tmp_path, dest):
    db, cidr_db = dest
    _seed(db, cidr_db, KEY_A, GEO_WHOLE)
    archive_path = _write_archive(tmp_path / "split.zip", {KEY_A: GEO_SPLIT}, countries="DE")

    result = snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")

    assert result["per_provider"][KEY_A]["status"] == "ok"
    assert _pool(cidr_db, KEY_A) == set(GEO_SPLIT)


def test_same_coverage_in_fewer_cidrs_is_accepted(tmp_path, dest):
    db, cidr_db = dest
    _seed(db, cidr_db, KEY_A, GEO_SPLIT)
    archive_path = _write_archive(tmp_path / "whole.zip", {KEY_A: GEO_WHOLE})

    result = snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")

    assert result["per_provider"][KEY_A]["status"] == "ok"
    assert _pool(cidr_db, KEY_A) == set(GEO_WHOLE)


def test_snapshot_without_geo_does_not_replace_geo_pool(tmp_path, dest):
    db, cidr_db = dest
    _seed(db, cidr_db, KEY_A, GEO_SPLIT, countries="DE")
    archive_path = _write_archive(tmp_path / "nogeo.zip", {KEY_A: GEO_WHOLE})

    result = snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")

    info = result["per_provider"][KEY_A]
    assert info["status"] == "skipped"
    assert info["error"]
    assert _pool(cidr_db, KEY_A) == set(GEO_SPLIT)


def _workflow_doc():
    return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def _on_block(doc):
    return doc.get("on", doc.get(True))


def test_workflow_runs_only_on_owner_repository():
    doc = _workflow_doc()
    jobs = doc["jobs"]
    assert "build" in jobs and "publish" in jobs and "snapshot" not in jobs
    guard = "github.repository == 'Kirito0098/AdminPanelAZ'"
    assert jobs["build"]["if"] == guard
    assert jobs["publish"]["if"] == guard
    assert "build" in jobs["publish"]["needs"]


def test_workflow_separates_read_build_and_write_publish():
    doc = _workflow_doc()
    assert doc["permissions"] == {"contents": "read"}
    build = doc["jobs"]["build"]
    publish = doc["jobs"]["publish"]
    assert build.get("permissions") == {"contents": "read"}
    assert publish["permissions"] == {"contents": "write"}


def test_workflow_has_manual_dispatch_and_smoke_verify():
    doc = _workflow_doc()
    on_block = _on_block(doc)
    assert "workflow_dispatch" in on_block
    build_text = json.dumps(doc["jobs"]["build"], ensure_ascii=False)
    assert "--verify" in build_text


def test_workflow_publishes_checksum_after_zip_and_removes_stale_checksum():
    doc = _workflow_doc()
    publish_steps = doc["jobs"]["publish"]["steps"]
    run_script = "\n".join(step.get("run", "") for step in publish_steps)
    delete_pos = run_script.find("delete-asset")
    upload_zip = run_script.find('upload "$channel" "$name"')
    upload_sha = run_script.find('upload "$channel" "$name.sha256"')
    assert 0 <= delete_pos < upload_zip < upload_sha


def test_previous_schema_snapshot_is_rejected_before_any_write(tmp_path, dest):
    db, cidr_db = dest
    archive_path = _write_archive(tmp_path / "v1.zip", {KEY_A: [NET_1]}, schema_version=1)

    with pytest.raises(snapshot.SnapshotError):
        snapshot.import_snapshot(db, archive_path, triggered_by="snapshot:test")
    assert db.query(m.CidrDbRefreshLog).count() == 0
    assert _pool(cidr_db, KEY_A) == set()


def test_workflow_updates_notes_on_existing_release():
    doc = _workflow_doc()
    run_script = "\n".join(step.get("run", "") for step in doc["jobs"]["publish"]["steps"])

    assert "release create" in run_script
    assert "release edit" in run_script
    assert run_script.count('--notes "$notes"') == 2
    assert run_script.count("notes=") == 1
    assert "db-ip.com" in run_script
    assert run_script.find("notes=") < run_script.find("release edit")
