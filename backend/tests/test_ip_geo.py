from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import ip_geo


class _Response:
    def __init__(self, items: list[dict]):
        self._items = items

    def raise_for_status(self) -> None:
        return None

    def json(self) -> list[dict]:
        return self._items


class _FakeClient:
    calls: list[tuple[str, list[dict]]] = []

    def __init__(self, timeout: float | None = None) -> None:
        self.timeout = timeout

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def post(self, url: str, json: list[dict]) -> _Response:
        type(self).calls.append((url, json))
        return _Response(
            [
                {
                    "query": item["query"],
                    "status": "success",
                    "city": "Москва",
                    "country": "RU",
                    "isp": "Net",
                }
                for item in json
            ]
        )


@pytest.fixture(autouse=True)
def _fake_http(monkeypatch):
    _FakeClient.calls = []
    monkeypatch.setattr(ip_geo, "httpx", SimpleNamespace(Client=_FakeClient))
    monkeypatch.setattr(ip_geo, "is_local_geoip_loaded", lambda: False)
    with ip_geo._geo_cache_lock:
        ip_geo._geo_cache.clear()
    yield
    with ip_geo._geo_cache_lock:
        ip_geo._geo_cache.clear()


def _ips(count: int) -> list[str]:
    return [f"9.9.{index // 256}.{index % 256}" for index in range(count)]


@pytest.mark.parametrize(
    ("count", "chunk_sizes"),
    [(150, [100, 50]), (250, [100, 100, 50])],
)
def test_lookup_ips_geo_chunks_by_100(count, chunk_sizes):
    ips = _ips(count)
    results = ip_geo.lookup_ips_geo(ips)

    assert all(results[ip]["country"] == "RU" and results[ip]["city"] == "Москва" for ip in ips)
    assert [len(payload) for _url, payload in _FakeClient.calls] == chunk_sizes


def test_lookup_ips_geo_uses_cache_on_second_run():
    ips = _ips(150)
    ip_geo.lookup_ips_geo(ips)
    assert len(_FakeClient.calls) == 2

    ip_geo.lookup_ips_geo(ips)
    assert len(_FakeClient.calls) == 2


def _mini_mmdb(edition, timestamp):
    """Minimal MMDB with one empty IPv4 node, opened by the real reader."""
    def string(value):
        return bytes([64 + len(value)]) + value.encode()

    fields = {
        "binary_format_major_version": b"\xa1\x02",
        "binary_format_minor_version": b"\xa0",
        "build_epoch": b"\x04\x02" + timestamp.to_bytes(4, "big"),
        "database_type": string(edition),
        "description": b"\xe1" + string("en") + string("test"),
        "ip_version": b"\xa1\x04",
        "languages": b"\x01\x04" + string("en"),
        "node_count": b"\xc1\x01",
        "record_size": b"\xa1\x18",
    }
    return (
        b"\0\0\x01" * 2 + bytes(16) + b"\xab\xcd\xefMaxMind.com" + bytes([224 + len(fields)])
        + b"".join(string(k) + v for k, v in fields.items())
    )


def test_local_geoip_schedule_validates_pair_before_replacement(tmp_path, monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base
    from app.services import geoip_updates as updates
    from app.services.retention import storage_report
    from app.services.admin_action_context import AdminActor

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(updates, "SessionLocal", session)
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    city, asn = (tmp_path / (name + ".mmdb") for name in updates._EDITIONS)
    monkeypatch.setattr(updates, "_paths", lambda: (city, asn, incoming))
    clock = SimpleNamespace(time=lambda: 1750000000)
    monkeypatch.setattr(updates, "time", clock)
    actor = AdminActor(None, "admin", "panel")
    with session() as db:
        state = updates.change_schedule(db, actor, 7)
        assert state["next_check"] == clock.time() + 7 * 86400
        for path, name in zip([city, asn], updates._EDITIONS):
            path.write_bytes(_mini_mmdb(name, 1700000000))
            (incoming / path.name).write_bytes(_mini_mmdb(name, 1720000000))
        assert updates.check(db, actor, False)["available"]
        updates._tick()
        assert updates._version(city, "GeoLite2-City") == 1700000000
        clock.time = lambda: state["next_check"]
        (incoming / asn.name).write_bytes(b"bad")
        updates._tick()
        assert updates.schedule(db)["failed"]
        assert updates.check(db, actor, False)["failed"]
        assert [row["action"] for row in storage_report(db)["history"][:2]] == [
            "geoip_check_failed", "geoip_update_failed",
        ]
        assert updates._version(city, "GeoLite2-City") == 1700000000
        (incoming / asn.name).write_bytes(_mini_mmdb("GeoLite2-ASN", 1720000000))
        due = updates.schedule(db)["next_check"]
        clock.time = lambda: due
        updates._tick()
        assert not updates.schedule(db)["failed"]
        for path, name in zip([city, asn], updates._EDITIONS):
            assert updates._version(path, name) == 1720000000
        assert updates.change_schedule(db, actor, 0)["next_check"] is None


def test_geoip_install_restores_first_file_if_second_replace_fails(tmp_path, monkeypatch):
    from app.services import geoip_updates as updates

    incoming = tmp_path / "incoming"
    incoming.mkdir()
    paths = tuple(tmp_path / (name + ".mmdb") for name in updates._EDITIONS)
    for path, name in zip(paths, updates._EDITIONS, strict=True):
        path.write_bytes(_mini_mmdb(name, 1700000000))
        (incoming / path.name).write_bytes(_mini_mmdb(name, 1720000000))
    move = updates.atomic_move_into_place

    def fail_second(source, target):
        if target == paths[1]:
            raise OSError("test failure")
        move(source, target)

    monkeypatch.setattr(updates, "atomic_move_into_place", fail_second)
    with pytest.raises(OSError):
        updates._install(paths, incoming, True)
    for path, name in zip(paths, updates._EDITIONS, strict=True):
        assert updates._version(path, name) == 1700000000


def test_geoip_hot_reload_clears_old_ip_cache(tmp_path, monkeypatch):
    from app.services import geoip_local

    city = tmp_path / "City.mmdb"
    asn = tmp_path / "ASN.mmdb"
    settings = SimpleNamespace(geoip_city_mmdb_path=city, geoip_asn_mmdb_path=asn)
    monkeypatch.setattr(ip_geo, "get_settings", lambda: settings)
    monkeypatch.setattr(ip_geo, "_geo_signature", None)
    monkeypatch.setattr(ip_geo, "_local_geo_initialized", False)
    for attr in ("_city_reader", "_asn_reader", "_loaded_city_path", "_loaded_asn_path"):
        monkeypatch.setattr(geoip_local, attr, None)
    ip_geo._ensure_local_geo_loaded()
    ip_geo._write_geo_cache("1.1.1.1", {"city": "old"})
    city.write_bytes(_mini_mmdb("GeoLite2-City", 1700000000))
    ip_geo._ensure_local_geo_loaded()
    assert geoip_local.is_geoip_db_loaded()
    assert ip_geo._read_geo_cache("1.1.1.1") is None
    geoip_local._close_readers()
