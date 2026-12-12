"""A failed provider source must downgrade the provider status.

A provider can list several sources (e.g. RIPE geo data + announced prefixes).
When one source fails and another returns data, the pool silently loses the
failed source's contribution while ``provider_meta.refresh_status`` still said
``ok`` - no partial badge, no Telegram notice, no anomaly reason.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.cidr_database import CidrBase
from app.database import Base
from app.services.cidr.pipeline import cidr_csv_import, db_service, provider_sources
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService

PROVIDER = "akamai-ips.txt"


def _sources(monkeypatch):
    sources = {
        PROVIDER: [
            {
                "name": "announced-prefixes",
                "url": "https://example.test/akamai-announced.txt",
                "format": "cidr_text",
                "timeout": 5,
                "retries": 1,
            },
            {
                "name": "ripe-geo",
                "url": "https://example.test/akamai-ripe.txt",
                "format": "cidr_text",
                "timeout": 5,
                "retries": 1,
            },
        ]
    }
    monkeypatch.setattr(provider_sources, "PROVIDER_SOURCES", sources)
    return sources


@pytest.fixture(autouse=True)
def _isolated_source_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(
        db_service, "_source_disk_cache_dir", lambda: tmp_path / "staging" / "source_cache"
    )
    monkeypatch.setattr(CidrDbUpdaterService, "_source_cache", {})
    monkeypatch.delenv("CIDR_DB_SOURCE_DISK_CACHE_MAX_AGE_SECONDS", raising=False)
    monkeypatch.delenv("CIDR_DB_PROVIDER_FETCH_WORKERS", raising=False)


@pytest.fixture
def service(tmp_path, monkeypatch):
    from app import models as m  # noqa: F401 — populate Base.metadata before create_all

    main_engine = create_engine(f"sqlite:///{tmp_path / 'adminpanel.db'}")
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
        yield svc, main_engine, cidr_engine
    finally:
        svc.close()
        db.close()
        cidr_db.close()


def _meta(main_engine):
    from app import models as m

    with sessionmaker(bind=main_engine)() as session:
        return session.query(m.ProviderMeta).filter_by(provider_key=PROVIDER).one()


def _refresh_with(service, monkeypatch, failing_url):
    svc, main_engine, _cidr_engine = service

    def fake_download(url, timeout=45):
        if failing_url and failing_url in url:
            raise RuntimeError("502 Bad Gateway")
        return "10.70.0.0/24\n10.71.0.0/24\n"

    monkeypatch.setattr(db_service, "_download_text", fake_download)
    return svc.refresh_all_providers(selected_files=[PROVIDER], triggered_by="test"), main_engine


def test_failed_source_downgrades_provider_to_partial(service, monkeypatch):
    _sources(monkeypatch)

    result, _main_engine = _refresh_with(service, monkeypatch, "akamai-ripe")

    per_provider = result["per_provider"][PROVIDER]
    assert per_provider["status"] == "partial"
    assert result["status"] == "partial"
    assert [d["status"] for d in per_provider["source_details"]] == ["ok", "error"]
    assert any(
        reason["source"] == "ripe-geo" for reason in per_provider["partial_reasons_by_source"]
    )


def test_failed_source_is_persisted_as_partial_meta(service, monkeypatch):
    _sources(monkeypatch)

    _result, main_engine = _refresh_with(service, monkeypatch, "akamai-ripe")

    meta = _meta(main_engine)
    assert meta.refresh_status == "partial"
    assert meta.cidr_count == 2


def test_source_error_is_named_in_anomaly_reason(service, monkeypatch):
    _sources(monkeypatch)

    _result, main_engine = _refresh_with(service, monkeypatch, "akamai-ripe")

    assert "Ошибки источников" in (_meta(main_engine).anomaly_reason or "")


def test_all_sources_ok_keeps_provider_ok(service, monkeypatch):
    _sources(monkeypatch)

    result, main_engine = _refresh_with(service, monkeypatch, None)

    assert result["per_provider"][PROVIDER]["status"] == "ok"
    assert result["status"] == "ok"
    assert _meta(main_engine).refresh_status == "ok"
