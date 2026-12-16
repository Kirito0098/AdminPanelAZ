"""Снимок CIDR-БД: сборка в CI и загрузка в панели.

Экспорт и импорт идут на отдельных SQLite-файлах в tmp_path, сеть не используется.
"""

import hashlib
import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models as m
from app.cidr_database import CidrBase
from app.database import Base
from app.services.cidr import snapshot
from app.services.cidr.pipeline import cidr_csv_import
from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY, PROVIDER_SOURCES

KEY_A, KEY_B = [key for key in PROVIDER_SOURCES if key != CUSTOM_PROVIDER_KEY][:2]
NET_1 = "8.8.8.0/24"
NET_2 = "1.1.1.0/24"
NET_3 = "9.9.9.0/24"


def _open(root):
    root.mkdir()
    main_engine = create_engine(f"sqlite:///{root / 'adminpanel.db'}")
    Base.metadata.create_all(main_engine)
    cidr_path = root / "cidr.db"
    cidr_engine = create_engine(f"sqlite:///{cidr_path}")
    CidrBase.metadata.create_all(cidr_engine)
    return sessionmaker(bind=main_engine)(), sessionmaker(bind=cidr_engine)(), cidr_path


def _seed(db, cidr_db, key, cidrs, *, status="ok", region=None):
    db.add(
        m.ProviderMeta(
            provider_key=key,
            cidr_count=len(cidrs),
            refresh_status=status,
            source_used="ripe-stat",
            expected_asn_min=1,
            asn_count=1,
            active_asn_count=1,
            anomaly_level="none",
        )
    )
    db.add(m.ProviderAsn(provider_key=key, asn=64500, active=True, status="ok", prefix_count=len(cidrs)))
    for cidr in cidrs:
        cidr_db.add(
            m.ProviderCidr(
                provider_key=key,
                cidr=cidr,
                region_scope=region,
                country_codes="DE,FR" if region else None,
            )
        )
    db.commit()
    cidr_db.commit()


def _pool(cidr_db, key):
    cidr_db.expire_all()
    return {row.cidr for row in cidr_db.query(m.ProviderCidr).filter_by(provider_key=key)}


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


def test_download_checks_sha256(tmp_path, monkeypatch):
    payload = b"zip-bytes"
    good = hashlib.sha256(payload).hexdigest()

    def fake_get(url, *, limit, deadline=None):
        return f"{good}  {snapshot.SNAPSHOT_ASSET}\n".encode()

    def fake_download(url, dest_path, *, limit, deadline=None):
        Path(dest_path).write_bytes(payload)
        return good

    monkeypatch.setattr(snapshot, "_http_get", fake_get)
    monkeypatch.setattr(snapshot, "_http_download", fake_download)
    path = snapshot.download_snapshot(tmp_path)
    assert path.read_bytes() == payload

    monkeypatch.setattr(
        snapshot,
        "_http_get",
        lambda url, *, limit, deadline=None: b"0" * 64,
    )
    with pytest.raises(snapshot.SnapshotError):
        snapshot.download_snapshot(tmp_path)
