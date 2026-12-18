"""Provider pool replacement is one transaction, and the pool is marked running.

The CSV import used to ``DELETE`` the previous pool and commit every
``CIDR_DB_CSV_IMPORT_CHUNK_ROWS`` rows. A crash in the middle (OOM killer,
panel restart) left a partial pool that the next compile happily pushed to
nodes, while ``provider_meta`` still said ``ok`` with the old count.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.cidr_database import CidrBase
from app.database import Base
from app.services.cidr.pipeline import cidr_csv_import, db_pipeline
from app.services.cidr.pipeline.db_service import CidrDbUpdaterService

PROVIDER = "amazon-ips.txt"
OLD_CIDRS = ("10.10.0.0/16", "10.11.0.0/16", "10.12.0.0/16")
NEW_CIDRS = [f"10.20.{index}.0/24" for index in range(5)]


@pytest.fixture
def cidr_db(tmp_path, monkeypatch):
    from app import models as m  # noqa: F401 — populate Base.metadata before create_all

    db_path = tmp_path / "cidr.db"
    engine = create_engine(f"sqlite:///{db_path}")
    CidrBase.metadata.create_all(engine)
    monkeypatch.setattr(cidr_csv_import, "get_staging_dir", lambda: tmp_path / "staging")

    with sessionmaker(bind=engine)() as session:
        session.add_all([m.ProviderCidr(provider_key=PROVIDER, cidr=cidr) for cidr in OLD_CIDRS])
        session.commit()

    return db_path, engine


def _pool(engine):
    from app import models as m

    with sessionmaker(bind=engine)() as session:
        return {row.cidr for row in session.query(m.ProviderCidr).filter_by(provider_key=PROVIDER)}


def _write_csv(tmp_path):
    path, _rows = cidr_csv_import.write_provider_cidr_csv(
        PROVIDER,
        [{"cidr": cidr, "region": None, "countries": None} for cidr in NEW_CIDRS],
    )
    return path


def test_crash_mid_import_keeps_previous_pool(tmp_path, monkeypatch, cidr_db):
    db_path, engine = cidr_db
    csv_path = _write_csv(tmp_path)
    monkeypatch.setattr(
        cidr_csv_import,
        "get_settings",
        lambda: SimpleNamespace(
            cidr_db_csv_import_batch=1,
            cidr_db_csv_import_chunk_rows=1,
            cidr_db_keep_staging_csv=True,
        ),
    )

    real_reader = cidr_csv_import.csv.reader

    def crashing_reader(handle, *args, **kwargs):
        for index, row in enumerate(real_reader(handle, *args, **kwargs)):
            if index == 3:
                raise RuntimeError("simulated crash inside the import")
            yield row

    monkeypatch.setattr(cidr_csv_import.csv, "reader", crashing_reader)

    with pytest.raises(RuntimeError):
        cidr_csv_import.import_provider_cidr_csv(db_path, PROVIDER, csv_path, total_rows=len(NEW_CIDRS))

    assert _pool(engine) == set(OLD_CIDRS)


def test_import_replaces_pool_in_one_transaction(tmp_path, cidr_db):
    db_path, engine = cidr_db
    csv_path = _write_csv(tmp_path)

    imported = cidr_csv_import.import_provider_cidr_csv(
        db_path, PROVIDER, csv_path, total_rows=len(NEW_CIDRS)
    )

    assert imported == len(NEW_CIDRS)
    assert _pool(engine) == set(NEW_CIDRS)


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
    db.add(m.ProviderMeta(provider_key=PROVIDER, cidr_count=len(OLD_CIDRS), refresh_status="ok"))
    db.commit()

    svc = CidrDbUpdaterService(db=db, cidr_db=cidr_db)
    try:
        yield svc, main_engine
    finally:
        svc.close()
        db.close()
        cidr_db.close()


def test_pool_is_marked_running_before_import(service, monkeypatch):
    svc, main_engine = service
    from app import models as m

    seen_status = {}
    real_upsert = svc._upsert_provider_cidrs

    def upsert_after_status_probe(*args, **kwargs):
        with sessionmaker(bind=main_engine)() as probe:
            seen_status["value"] = (
                probe.query(m.ProviderMeta).filter_by(provider_key=PROVIDER).one().refresh_status
            )
        return real_upsert(*args, **kwargs)

    monkeypatch.setattr(svc, "_upsert_provider_cidrs", upsert_after_status_probe)
    monkeypatch.setattr(
        svc,
        "_process_provider_refresh_context",
        lambda **kwargs: {
            "status": "ok",
            "cidr_count": len(NEW_CIDRS),
            "discovered_asns": [],
            "asn_fetch_meta": {},
            "merged_items": [{"cidr": cidr, "region": None, "countries": []} for cidr in NEW_CIDRS],
            "source": "stub",
            "asn_errors": [],
            "expected_asn_min": 0,
            "asn_count": 0,
            "active_asn_count": 0,
            "anomaly_level": "none",
            "anomaly_reason": None,
            "fallback_applied": False,
        },
    )

    result = svc.refresh_all_providers(selected_files=[PROVIDER], triggered_by="test")

    assert seen_status["value"] == "running"
    assert result["providers_updated"] == 1
    with sessionmaker(bind=main_engine)() as session:
        meta = session.query(m.ProviderMeta).filter_by(provider_key=PROVIDER).one()
        assert meta.refresh_status == "ok"
        assert meta.cidr_count == len(NEW_CIDRS)


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def with_entities(self, *args, **kwargs):
        return self

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, meta_rows):
        self._meta_rows = meta_rows

    def query(self, model):
        return _FakeQuery(self._meta_rows)


def test_running_provider_is_not_compiled(tmp_path, monkeypatch):
    monkeypatch.setattr(db_pipeline.constants, "LIST_DIR", str(tmp_path))
    monkeypatch.setattr(db_pipeline, "_make_runtime_backup", lambda files: ("", []))
    session = _FakeSession(
        [SimpleNamespace(provider_key=PROVIDER, refresh_status="running", cidr_count=3, source_used="test")]
    )

    result = db_pipeline._update_cidr_files_from_db_impl(
        db=session, cidr_db=session, selected_files=[PROVIDER]
    )

    assert result["skipped"] == [{"file": PROVIDER, "reason": "db_status:running"}]
    assert result["updated"] == []
    assert not (tmp_path / PROVIDER).exists()
