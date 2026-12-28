"""Antifilter refresh must never replace a good pool with nothing.

``refresh_antifilter`` deleted the previous pool and committed before it knew
whether the download parsed into any CIDR at all: an HTML placeholder from the
upstream left the table empty with ``refresh_status="ok"`` and every
antifilter-filtered build failed until the next successful refresh. A crash
between batch commits left a half-replaced pool under the same ``ok``.
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.services.cidr.pipeline import constants as pipeline_constants
from app.services.cidr.pipeline import db_service
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService

OLD_CIDRS = ("5.8.0.0/16", "5.9.0.0/16", "5.10.0.0/16")
HTML_PLACEHOLDER = "<html><body>maintenance</body></html>"


@pytest.fixture
def service(tmp_path, monkeypatch):
    from app import models as m

    main_engine = create_engine(f"sqlite:///{tmp_path / 'adminpanel.db'}")
    Base.metadata.create_all(main_engine)

    db = sessionmaker(bind=main_engine)()
    db.add_all([m.AntifilterCidr(cidr=cidr) for cidr in OLD_CIDRS])
    db.add(m.AntifilterMeta(cidr_count=len(OLD_CIDRS), refresh_status="ok"))
    db.commit()

    svc = CidrDbUpdaterService(db=db)
    cache_snapshot = dict(pipeline_constants._ANTIFILTER_INDEX_CACHE)
    try:
        yield svc, main_engine
    finally:
        svc.close()
        db.close()
        pipeline_constants._ANTIFILTER_INDEX_CACHE.clear()
        pipeline_constants._ANTIFILTER_INDEX_CACHE.update(cache_snapshot)


def _pool(main_engine):
    from app import models as m

    with sessionmaker(bind=main_engine)() as session:
        return sorted(row.cidr for row in session.query(m.AntifilterCidr).all())


def _meta(main_engine):
    from app import models as m

    with sessionmaker(bind=main_engine)() as session:
        return session.query(m.AntifilterMeta).one()


def test_unparsable_source_keeps_previous_pool(service, monkeypatch):
    svc, main_engine = service
    monkeypatch.setattr(db_service, "_download_text", lambda url, timeout=45: HTML_PLACEHOLDER)

    result = svc.refresh_antifilter(triggered_by="test")

    assert result["success"] is False
    assert result["cidr_count"] == 0
    assert _pool(main_engine) == sorted(OLD_CIDRS)
    meta = _meta(main_engine)
    assert meta.refresh_status == "error"
    assert meta.cidr_count == len(OLD_CIDRS)


def test_unparsable_source_keeps_antifilter_index_cache(service, monkeypatch):
    svc, _main_engine = service
    monkeypatch.setattr(db_service, "_download_text", lambda url, timeout=45: HTML_PLACEHOLDER)
    pipeline_constants._ANTIFILTER_INDEX_CACHE["index"] = ("cached", [], [])
    pipeline_constants._ANTIFILTER_INDEX_CACHE["expires_at"] = 9e12

    svc.refresh_antifilter(triggered_by="test")

    assert pipeline_constants._ANTIFILTER_INDEX_CACHE["index"] == ("cached", [], [])
    assert pipeline_constants._ANTIFILTER_INDEX_CACHE["expires_at"] == 9e12


def test_download_error_keeps_previous_pool(service, monkeypatch):
    svc, main_engine = service

    def failing_download(url, timeout=45):
        raise RuntimeError("timed out")

    monkeypatch.setattr(db_service, "_download_text", failing_download)

    result = svc.refresh_antifilter(triggered_by="test")

    assert result["success"] is False
    assert _pool(main_engine) == sorted(OLD_CIDRS)
    assert _meta(main_engine).refresh_status == "error"


def test_failure_mid_insert_rolls_back_pool(service, monkeypatch):
    svc, main_engine = service
    cidrs = [f"10.{index // 256}.{index % 256}.0/24" for index in range(1500)]
    monkeypatch.setattr(
        db_service, "_download_text", lambda url, timeout=45: "\n".join(cidrs)
    )

    real_bulk_insert = svc.db.bulk_insert_mappings
    calls = {"count": 0}

    def flaky_bulk_insert(model, rows, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise RuntimeError("database is locked")
        return real_bulk_insert(model, rows, *args, **kwargs)

    monkeypatch.setattr(svc.db, "bulk_insert_mappings", flaky_bulk_insert)

    result = svc.refresh_antifilter(triggered_by="test")

    assert result["success"] is False
    assert _pool(main_engine) == sorted(OLD_CIDRS)
    assert _meta(main_engine).refresh_status == "error"


def test_progress_callback_does_not_write_inside_replacement_transaction(service, monkeypatch):
    import sqlite3

    svc, main_engine = service
    cidrs = [f"10.{index // 256}.{index % 256}.0/24" for index in range(1500)]
    monkeypatch.setattr(
        db_service, "_download_text", lambda url, timeout=45: "\n".join(cidrs)
    )
    db_path = main_engine.url.database
    with sqlite3.connect(db_path) as seed:
        seed.execute("CREATE TABLE progress_probe (value INTEGER)")
    errors: list[str] = []
    events: list[int] = []

    def progress_callback(percent, stage):
        events.append(percent)
        conn = sqlite3.connect(db_path, timeout=0.05)
        try:
            conn.execute("INSERT INTO progress_probe (value) VALUES (?)", (percent,))
            conn.commit()
        except sqlite3.OperationalError as exc:
            errors.append(str(exc))
        finally:
            conn.close()

    result = svc.refresh_antifilter(triggered_by="test", progress_callback=progress_callback)

    assert result["success"] is True
    assert errors == []
    assert 95 in events
    assert 100 in events


def test_successful_refresh_replaces_pool_and_resets_cache(service, monkeypatch):
    svc, main_engine = service
    new_cidrs = ["10.80.0.0/16", "10.81.0.0/16"]
    monkeypatch.setattr(
        db_service, "_download_text", lambda url, timeout=45: "\n".join(new_cidrs)
    )
    pipeline_constants._ANTIFILTER_INDEX_CACHE["index"] = ("stale", [], [])
    pipeline_constants._ANTIFILTER_INDEX_CACHE["expires_at"] = 9e12

    result = svc.refresh_antifilter(triggered_by="test")

    assert result["success"] is True
    assert result["cidr_count"] == len(new_cidrs)
    assert _pool(main_engine) == sorted(new_cidrs)
    meta = _meta(main_engine)
    assert meta.refresh_status == "ok"
    assert meta.cidr_count == len(new_cidrs)
    assert pipeline_constants._ANTIFILTER_INDEX_CACHE["index"] is None
    assert pipeline_constants._ANTIFILTER_INDEX_CACHE["expires_at"] == 0.0


def test_truncated_answer_is_accepted_only_when_it_repeats(service, monkeypatch):
    svc, main_engine = service
    monkeypatch.setattr(db_service, "_download_text", lambda *_a, **_k: "5.0.0.0/24\n5.0.0.0/24\n5.0.1")
    assert svc.refresh_antifilter()["success"] is False
    assert _pool(main_engine) == sorted(OLD_CIDRS)
    assert svc.refresh_antifilter()["success"] is True
    assert _pool(main_engine) == ["5.0.0.0/24"]
