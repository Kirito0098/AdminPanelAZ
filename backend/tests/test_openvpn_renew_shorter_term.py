"""Renewing an OpenVPN client to a shorter term (Fider #31).

``client.sh`` re-signs the CN without revoking the previous certificate, so the old one
stays ``V`` in ``index.txt``. The panel must show the newest certificate (not the longest
one) and must revoke the superseded ones so the old profile stops working.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from fastapi import HTTPException

from app.services import antizapret
from app.services.antizapret import AntiZapretService
from app.services.node_adapter import RemoteNodeAdapter
from app.services.openvpn_cert import revoke_superseded_client_certs
from app.services.openvpn_pki import (
    cert_expiry_map_by_cn,
    parse_easyrsa_index,
    superseded_valid_serials,
)

OLD_SERIAL = "EB2CE5F8F1999D5D5BC28FCD9AAAAEDB"
NEW_SERIAL = "0279FFD6520491913F0890767211D07F"  # random, smaller than OLD: serials are not monotonic

# Old year-long cert first, the fresh short cert appended after it (openssl appends to index.txt).
INDEX = (
    f"V\t271217000000Z\t\t{OLD_SERIAL}\tunknown\t/CN=alice\n"
    f"V\t261220000000Z\t\t{NEW_SERIAL}\tunknown\t/CN=alice\n"
    "V\t271217000000Z\t\tAD26C03BCC629B63B6EFCD874497F352\tunknown\t/CN=bob\n"
    "R\t261126132640Z\t261120171734Z\t027969D6520491913F0890767211D07F\tunknown\t/CN=carol\n"
)


def test_expiry_map_takes_the_most_recently_issued_cert_not_the_longest():
    expiry = cert_expiry_map_by_cn(parse_easyrsa_index(INDEX))

    assert expiry["alice"] == datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    assert expiry["bob"] == datetime(2027, 12, 17, 0, 0, tzinfo=timezone.utc)
    assert "carol" not in expiry


@pytest.mark.parametrize(
    "line",
    [
        f"V\t261220000000Z\t\t{NEW_SERIAL}\tunknown\t/CN=alice",  # easy-rsa 3.x: empty revocation column
        f"V\t261220000000Z\t{NEW_SERIAL}\tunknown\t/CN=alice",  # fixtures without the empty column
        f"V\t261220000000Z\t\t{NEW_SERIAL}\tunknown\t/C=RU/O=Org/CN=alice",  # DN with extra fields
    ],
)
def test_newest_cert_wins_for_any_index_line_format(line):
    index = f"V\t271217000000Z\t\t{OLD_SERIAL}\tunknown\t/CN=alice\n{line}\n"

    expiry = cert_expiry_map_by_cn(parse_easyrsa_index(index))

    assert expiry["alice"] == datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)


def test_superseded_serials_are_all_valid_certs_except_the_newest():
    entries = parse_easyrsa_index(INDEX)

    assert superseded_valid_serials(entries, "alice") == [OLD_SERIAL]
    assert superseded_valid_serials(entries, "bob") == []
    assert superseded_valid_serials(entries, "carol") == []


def test_superseded_serials_keep_the_cert_the_pki_actually_serves():
    entries = parse_easyrsa_index(INDEX)

    assert superseded_valid_serials(entries, "alice", keep_serial=OLD_SERIAL) == [NEW_SERIAL]
    # A served serial the index does not know as valid: revoking anything would be a guess.
    assert superseded_valid_serials(entries, "alice", keep_serial="FF" * 16) == []


def _cert_pem(common_name: str, serial_hex: str) -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(int(serial_hex, 16))
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


@pytest.fixture()
def pki(tmp_path, monkeypatch):
    pki_dir = tmp_path / "easyrsa3" / "pki"
    (pki_dir / "issued").mkdir(parents=True)
    (pki_dir / "certs_by_serial").mkdir()
    (pki_dir / "index.txt").write_text(INDEX, encoding="utf-8")
    (pki_dir / "crl.pem").write_text("crl", encoding="utf-8")
    (pki_dir / "issued" / "alice.crt").write_text(_cert_pem("alice", NEW_SERIAL), encoding="utf-8")
    (pki_dir / "certs_by_serial" / f"{OLD_SERIAL}.pem").write_text(_cert_pem("alice", OLD_SERIAL), encoding="utf-8")
    monkeypatch.setattr(antizapret, "EASYRSA3_ROOT", tmp_path / "easyrsa3")
    monkeypatch.setattr(antizapret, "EASYRSA_INDEX_PATH", pki_dir / "index.txt")
    return pki_dir


def _service(tmp_path, calls: list[tuple[str, ...]], snapshots: dict[str, str]) -> AntiZapretService:
    service = AntiZapretService(base_path=tmp_path / "antizapret")
    pki_dir = tmp_path / "easyrsa3" / "pki"

    def fake_easyrsa(*args: str) -> str:
        calls.append(args)
        if args[:2] == ("--batch", "revoke"):
            temp = pki_dir / "issued" / f"{args[2]}.crt"
            snapshots[args[2]] = temp.read_text(encoding="utf-8")
        return ""

    service._run_easyrsa = fake_easyrsa  # type: ignore[method-assign]
    return service


def test_service_revokes_old_cert_by_serial_without_touching_the_current_one(tmp_path, pki):
    calls: list[tuple[str, ...]] = []
    snapshots: dict[str, str] = {}
    service = _service(tmp_path, calls, snapshots)
    current = (pki / "issued" / "alice.crt").read_text(encoding="utf-8")

    revoked = service.revoke_superseded_openvpn_certs("alice")

    assert revoked == 1
    revoke_calls = [call for call in calls if call[:2] == ("--batch", "revoke")]
    assert len(revoke_calls) == 1
    assert revoke_calls[0][2] != "alice"  # never the live issued/alice.crt
    (old_pem,) = snapshots.values()
    assert old_pem == (pki / "certs_by_serial" / f"{OLD_SERIAL}.pem").read_text(encoding="utf-8")
    assert calls[-1] == ("gen-crl",)  # the CRL the OpenVPN servers read is refreshed last
    assert (pki / "issued" / "alice.crt").read_text(encoding="utf-8") == current
    assert [path.name for path in (pki / "issued").iterdir()] == ["alice.crt"]


def test_service_does_nothing_when_the_client_has_one_valid_cert(tmp_path, pki):
    calls: list[tuple[str, ...]] = []
    service = _service(tmp_path, calls, {})

    assert service.revoke_superseded_openvpn_certs("bob") == 0
    assert calls == []


def test_service_removes_the_temp_cert_when_easyrsa_fails(tmp_path, pki):
    service = AntiZapretService(base_path=tmp_path / "antizapret")

    def failing(*args: str) -> str:
        raise HTTPException(status_code=500, detail="Ошибка AntiZapret: boom")

    service._run_easyrsa = failing  # type: ignore[method-assign]

    with pytest.raises(HTTPException):
        service.revoke_superseded_openvpn_certs("alice")

    assert [path.name for path in (pki / "issued").iterdir()] == ["alice.crt"]


def test_helper_reports_nothing_after_a_successful_revocation():
    adapter = MagicMock()
    adapter.revoke_superseded_openvpn_certs.return_value = 1

    assert revoke_superseded_client_certs(adapter, "alice") is None
    adapter.revoke_superseded_openvpn_certs.assert_called_once_with("alice")


@pytest.mark.parametrize("answer", [None])
def test_helper_warns_when_an_old_agent_cannot_revoke(answer):
    adapter = MagicMock()
    adapter.revoke_superseded_openvpn_certs.return_value = answer

    warning = revoke_superseded_client_certs(adapter, "alice")

    assert warning is not None and "агент" in warning


def test_helper_warns_instead_of_failing_when_revocation_errors():
    adapter = MagicMock()
    adapter.revoke_superseded_openvpn_certs.side_effect = HTTPException(status_code=502, detail="node down")

    warning = revoke_superseded_client_certs(adapter, "alice")

    assert warning is not None and "alice" in warning


def test_helper_warns_for_adapters_without_the_operation():
    assert revoke_superseded_client_certs(object(), "alice") is not None


@pytest.mark.parametrize("status_code", [404, 405])
def test_remote_adapter_returns_none_for_agents_without_the_endpoint(status_code):
    adapter = RemoteNodeAdapter("10.0.0.2", 9100, "k" * 32, mtls_enabled=False)
    response = httpx.Response(status_code, json={"detail": "Not Found"})
    adapter._get_http_client = MagicMock(
        return_value=httpx.Client(transport=httpx.MockTransport(lambda _request: response))
    )

    assert adapter.revoke_superseded_openvpn_certs("alice") is None


def test_remote_adapter_returns_the_agent_count():
    adapter = RemoteNodeAdapter("10.0.0.2", 9100, "k" * 32, mtls_enabled=False)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"revoked": 2})

    adapter._get_http_client = MagicMock(return_value=httpx.Client(transport=httpx.MockTransport(handler)))

    assert adapter.revoke_superseded_openvpn_certs("alice") == 2
    assert seen[0].method == "POST" and seen[0].url.path == "/openvpn/certs/revoke-superseded"
