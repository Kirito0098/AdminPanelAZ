"""Geo scopes must work for providers that have no region/country metadata.

The ingest writes CIDR rows through a staging CSV. Rows without geo data used
to land in ``provider_cidr`` as empty strings, and the compile path treats a
non-NULL value as "has geo", so every such row was dropped from region-scoped
builds (``empty_after_geo_filter``). These tests drive the real CSV path, a real
throwaway SQLite file and the real compile implementation.
"""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.cidr_database import CidrBase
from app.database import Base
from app.services.cidr.pipeline import cidr_csv_import, db_pipeline

PROVIDER = "hetzner-ips.txt"

NO_GEO = "5.9.0.0/16"
EU_REGION = "5.75.0.0/16"
DE_COUNTRY = "88.198.0.0/16"

ITEMS = [
    {"cidr": EU_REGION, "region": "eu-west", "countries": None},
    {"cidr": DE_COUNTRY, "region": None, "countries": ["DE"]},
    {"cidr": NO_GEO, "region": None, "countries": None},
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    from app import models as m  # noqa: F401 — populate Base.metadata before create_all

    db_path = tmp_path / "adminpanel.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    CidrBase.metadata.create_all(engine)

    list_dir = tmp_path / "list"
    list_dir.mkdir()
    monkeypatch.setattr(cidr_csv_import, "get_staging_dir", lambda: tmp_path / "staging")
    monkeypatch.setattr(db_pipeline.constants, "LIST_DIR", str(list_dir))
    monkeypatch.setattr(db_pipeline, "_make_runtime_backup", lambda files: ("", []))
    monkeypatch.setattr(db_pipeline, "_get_openvpn_route_total_cidr_limit", lambda: 100000)

    csv_path, rows = cidr_csv_import.write_provider_cidr_csv(PROVIDER, ITEMS)
    cidr_csv_import.import_provider_cidr_csv(db_path, PROVIDER, csv_path, total_rows=rows)

    session = sessionmaker(bind=engine)()
    session.add(
        m.ProviderMeta(
            provider_key=PROVIDER,
            cidr_count=len(ITEMS),
            refresh_status="ok",
            source_used="test",
        )
    )
    session.commit()

    yield session, list_dir, db_path

    session.close()


def _rows(db_path):
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.connect() as conn:
            return {
                row.cidr: (row.region_scope, row.country_codes)
                for row in conn.execute(
                    text("SELECT cidr, region_scope, country_codes FROM provider_cidr")
                )
            }
    finally:
        engine.dispose()


def _route_lines(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def test_empty_geo_fields_are_null_after_csv_import(env):
    _session, _list_dir, db_path = env

    rows = _rows(db_path)

    assert rows[NO_GEO] == (None, None)
    assert rows[DE_COUNTRY] == (None, "DE")
    assert rows[EU_REGION] == ("eu-west", None)


def test_europe_scope_keeps_region_and_country_rows(env):
    session, list_dir, _db_path = env

    result = db_pipeline._update_cidr_files_from_db_impl(
        db=session,
        cidr_db=session,
        selected_files=[PROVIDER],
        region_scopes=["europe"],
    )

    written = _route_lines(list_dir / PROVIDER)
    assert EU_REGION in written
    assert DE_COUNTRY in written
    assert NO_GEO not in written
    assert result["success"] is True
    assert {item["file"] for item in result["updated"]} == {PROVIDER}


def test_non_geo_rows_survive_with_fallback(env):
    session, list_dir, _db_path = env

    db_pipeline._update_cidr_files_from_db_impl(
        db=session,
        cidr_db=session,
        selected_files=[PROVIDER],
        region_scopes=["europe"],
        include_non_geo_fallback=True,
    )

    assert NO_GEO in _route_lines(list_dir / PROVIDER)


def test_all_scope_keeps_every_row(env):
    session, list_dir, _db_path = env

    db_pipeline._update_cidr_files_from_db_impl(
        db=session,
        cidr_db=session,
        selected_files=[PROVIDER],
        region_scopes=["all"],
    )

    assert set(_route_lines(list_dir / PROVIDER)) == {NO_GEO, EU_REGION, DE_COUNTRY}


def test_preview_estimate_matches_written_file_for_region_scope(env):
    session, list_dir, _db_path = env

    estimate = db_pipeline._estimate_cidr_matches_from_db_impl(
        db=session,
        cidr_db=session,
        selected_files=[PROVIDER],
        region_scopes=["europe"],
    )
    db_pipeline._update_cidr_files_from_db_impl(
        db=session,
        cidr_db=session,
        selected_files=[PROVIDER],
        region_scopes=["europe"],
    )
    written = _route_lines(list_dir / PROVIDER)

    estimated_counts = {item["file"]: item["cidr_count"] for item in estimate["estimated"]}
    assert estimated_counts[PROVIDER] == len(written) == 2
    assert estimate["success"] is True


def test_backfill_normalizes_legacy_empty_geo_fields(tmp_path, monkeypatch):
    """Rows written by older panels keep '' — the startup migration fixes them."""
    from app import cidr_database
    from app import models as m

    main_engine = create_engine(f"sqlite:///{tmp_path / 'main.db'}")
    Base.metadata.create_all(main_engine)
    cidr_engine = create_engine(f"sqlite:///{tmp_path / 'cidr.db'}")
    CidrBase.metadata.create_all(cidr_engine)

    with sessionmaker(bind=cidr_engine)() as session:
        session.add(m.ProviderCidr(provider_key=PROVIDER, cidr=NO_GEO, region_scope="", country_codes=""))
        session.add(m.ProviderCidr(provider_key=PROVIDER, cidr=DE_COUNTRY, region_scope="", country_codes="DE"))
        session.commit()

    monkeypatch.setattr(cidr_database, "cidr_engine", cidr_engine)
    monkeypatch.setattr(cidr_database, "ensure_cidr_data_dirs", lambda: None)
    monkeypatch.setattr(cidr_database, "resolve_cidr_db_path", lambda: tmp_path / "cidr.db")
    monkeypatch.setattr("app.database.engine", main_engine)

    cidr_database.run_cidr_db_migrations()
    cidr_database.run_cidr_db_migrations()

    with cidr_engine.connect() as conn:
        rows = {
            row.cidr: (row.region_scope, row.country_codes)
            for row in conn.execute(text("SELECT cidr, region_scope, country_codes FROM provider_cidr"))
        }

    assert rows[NO_GEO] == (None, None)
    assert rows[DE_COUNTRY] == (None, "DE")
