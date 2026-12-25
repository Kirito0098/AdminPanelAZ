"""EasyRSA PKI helpers: parse index.txt and validate OpenVPN profile certificates."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic
from typing import Literal

from cryptography import x509
from fastapi import HTTPException, status

from app.models import VpnType
from app.services.openvpn_cert import (
    cert_not_after_utc,
    extract_pem_from_ovpn,
    parse_easyrsa_expiry,
    parse_iso_expiry,
)
from app.services.profile_files import profile_files_batch_key
from app.services.runtime_peer_batch import CLIENTS_PER_REQUEST

logger = logging.getLogger(__name__)

EASYRSA_INDEX_PATH = Path("/etc/openvpn/easyrsa3/pki/index.txt")
# The agent stops walking profiles at this budget; the panel HTTP timeout outlives it.
PROFILE_CERT_STATUS_TIMEOUT_SECONDS = 300.0
PROFILE_CERT_STATUS_AGENT_MARGIN_SECONDS = 30.0

_CN_RE = re.compile(r"/CN=([^/\t]+)")


def profile_cert_status_agent_timeout_seconds() -> float:
    """Panel-side HTTP timeout for /openvpn/certs/status: above the agent deadline."""
    return float(PROFILE_CERT_STATUS_TIMEOUT_SECONDS + PROFILE_CERT_STATUS_AGENT_MARGIN_SECONDS)


@dataclass(frozen=True)
class EasyRsaIndexEntry:
    status: Literal["V", "R", "E"]
    expiry: str
    serial_hex: str
    common_name: str
    revocation_date: str | None = None


@dataclass(frozen=True)
class ProfileCertIssue:
    client_name: str
    path: str
    filename: str
    serial_hex: str | None
    status: str  # revoked | expired | unknown_serial | missing_cert | not_in_index


@dataclass(frozen=True)
class ProfileValidationResult:
    ready: bool
    issues: tuple[ProfileCertIssue, ...]


@dataclass(frozen=True)
class ProfileCertStatus:
    """Certificate facts of one on-disk profile; extracted on the node, not over the link."""

    client_name: str
    path: str
    filename: str
    serial_hex: str | None
    not_after: datetime | None
    has_cert: bool
    error: str | None = None


def _normalize_serial_hex(raw: str) -> str | None:
    value = (raw or "").strip().upper().replace("0X", "")
    if not value:
        return None
    try:
        if all(c in "0123456789ABCDEF" for c in value):
            if len(value) % 2 == 0 and len(value) <= 32:
                return value
        decimal = int(value, 10)
        hex_value = format(decimal, "X")
        if len(hex_value) % 2:
            hex_value = "0" + hex_value
        return hex_value.upper()
    except ValueError:
        return None


def parse_easyrsa_index(index_txt: str) -> list[EasyRsaIndexEntry]:
    entries: list[EasyRsaIndexEntry] = []
    for line in (index_txt or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        status = parts[0].strip().upper()
        if status not in {"V", "R", "E"}:
            continue
        cn_match = _CN_RE.search(parts[-1])
        if not cn_match:
            continue
        common_name = cn_match.group(1).strip()
        if status == "R":
            if len(parts) < 5:
                continue
            expiry = parts[1].strip()
            revocation_date = parts[2].strip() or None
            serial_hex = _normalize_serial_hex(parts[3])
        else:
            # EasyRSA keeps an empty revocation column for V/E:
            #   V\texpiry\t\tserial\tunknown\t/CN=...
            # Some fixtures omit that empty field:
            #   V\texpiry\tserial\tunknown\t/CN=...
            expiry = parts[1].strip()
            revocation_date = None
            if parts[2].strip() == "" and len(parts) >= 4:
                serial_hex = _normalize_serial_hex(parts[3])
            else:
                serial_hex = _normalize_serial_hex(parts[2])
        if not serial_hex:
            continue
        entries.append(
            EasyRsaIndexEntry(
                status=status,  # type: ignore[arg-type]
                expiry=expiry,
                serial_hex=serial_hex,
                common_name=common_name,
                revocation_date=revocation_date,
            )
        )
    return entries


def cert_serial_hex_from_pem(pem: str) -> str | None:
    if not pem:
        return None
    try:
        cert = x509.load_pem_x509_certificate(pem.encode())
        serial_hex = format(cert.serial_number, "X")
        if len(serial_hex) % 2:
            serial_hex = "0" + serial_hex
        return _normalize_serial_hex(serial_hex)
    except Exception as exc:
        logger.debug("cert serial parse failed: %s", exc)
        return None


def serial_status(serial_hex: str, entries: list[EasyRsaIndexEntry]) -> str | None:
    normalized = _normalize_serial_hex(serial_hex)
    if not normalized:
        return None
    for entry in entries:
        if entry.serial_hex == normalized:
            return entry.status
    return None


def load_easyrsa_index(adapter) -> list[EasyRsaIndexEntry]:
    """Always read through the adapter — never the panel-local disk for remote nodes."""
    if not hasattr(adapter, "read_easyrsa_index"):
        raise AttributeError("adapter does not support read_easyrsa_index")
    return parse_easyrsa_index(adapter.read_easyrsa_index())


def cert_expiry_map_by_cn(entries: list[EasyRsaIndexEntry]) -> dict[str, datetime]:
    """CN → expiry of its most recently issued still-valid certificate.

    ``index.txt`` is append-only, so the last ``V`` entry of a CN is the newest certificate. Neither
    the expiry (a shorter renewal ends sooner than the superseded cert) nor the serial (easy-rsa 3.1
    serials are random) orders certificates by issue time.
    """
    result: dict[str, datetime] = {}
    for entry in entries:
        if entry.status != "V":
            continue
        expiry = parse_easyrsa_expiry(entry.expiry)
        if expiry is None:
            continue
        result[entry.common_name] = expiry
    return result


def superseded_valid_serials(
    entries: list[EasyRsaIndexEntry],
    common_name: str,
    *,
    keep_serial: str | None = None,
) -> list[str]:
    """Serials of still-valid certificates of ``common_name`` that a newer one replaced.

    ``keep_serial`` is the certificate the PKI serves now (``issued/<CN>.crt``); without it the
    newest ``V`` entry is kept. A ``keep_serial`` the index does not know as valid yields nothing:
    revoking anything then would be a guess.
    """
    valid = [entry.serial_hex for entry in entries if entry.common_name == common_name and entry.status == "V"]
    if keep_serial is not None:
        keep = _normalize_serial_hex(keep_serial)
        if keep not in valid:
            return []
    elif valid:
        keep = valid[-1]
    else:
        return []
    return [serial for serial in valid if serial != keep]


def load_cert_expiry_map(adapter) -> dict[str, datetime]:
    """Read expiry for every OpenVPN client via the node adapter (local or remote)."""
    if hasattr(adapter, "get_openvpn_cert_expiry_map"):
        return adapter.get_openvpn_cert_expiry_map()
    return cert_expiry_map_by_cn(load_easyrsa_index(adapter))


def _issue_for_profile(
    *,
    client_name: str,
    path: str,
    filename: str,
    content: str,
    entries: list[EasyRsaIndexEntry],
    now: datetime,
) -> ProfileCertIssue | None:
    pem = extract_pem_from_ovpn(content)
    return _issue_for_cert(
        client_name=client_name,
        path=path,
        filename=filename,
        has_cert=pem is not None,
        serial_hex=cert_serial_hex_from_pem(pem) if pem else None,
        not_after=cert_not_after_utc(pem) if pem else None,
        entries=entries,
        now=now,
    )


def _issue_for_cert(
    *,
    client_name: str,
    path: str,
    filename: str,
    has_cert: bool,
    serial_hex: str | None,
    not_after: datetime | None,
    entries: list[EasyRsaIndexEntry],
    now: datetime,
) -> ProfileCertIssue | None:
    def issue(status: str, serial: str | None) -> ProfileCertIssue:
        return ProfileCertIssue(
            client_name=client_name,
            path=path,
            filename=filename,
            serial_hex=serial,
            status=status,
        )

    if not has_cert:
        return issue("missing_cert", None)
    if not serial_hex:
        return issue("unknown_serial", None)
    status = serial_status(serial_hex, entries)
    if status == "R":
        return issue("revoked", serial_hex)
    if status == "E":
        return issue("expired", serial_hex)
    if status is None:
        return issue("not_in_index", serial_hex)
    if not_after is not None and not_after <= now:
        return issue("expired", serial_hex)
    return None


def _cert_status_timeout(client_name: str, path: str = "", filename: str = "") -> ProfileCertStatus:
    return ProfileCertStatus(
        client_name=client_name,
        path=path,
        filename=filename,
        serial_hex=None,
        not_after=None,
        has_cert=False,
        error="Превышен лимит времени проверки сертификатов",
    )


def collect_profile_cert_statuses(
    adapter,
    client_names: list[str] | None = None,
    *,
    deadline: float | None = None,
) -> list[ProfileCertStatus]:
    """Read each profile once and extract its certificate — runs where the profiles live.

    The node agent calls this so the panel needs one request instead of one per client and
    file; the local adapter calls it for the same reason. The walk is bounded by
    ``deadline`` so a huge profile set cannot outlive the panel HTTP timeout.
    """
    if deadline is None:
        deadline = monotonic() + PROFILE_CERT_STATUS_TIMEOUT_SECONDS
    names = list(client_names) if client_names is not None else adapter.list_openvpn_clients()
    statuses: list[ProfileCertStatus] = []
    # One pass over the profile directories; a failure falls back to one listing per client.
    listed = batched_profile_files(adapter, [(name, VpnType.openvpn) for name in names]) or {}
    for index, client_name in enumerate(names):
        if monotonic() >= deadline:
            statuses.extend(_cert_status_timeout(name) for name in names[index:])
            return statuses
        try:
            files = listed.get(profile_files_batch_key(client_name, VpnType.openvpn))
            if files is None:
                files = adapter.get_profile_files(client_name, VpnType.openvpn)
        except Exception as exc:  # noqa: BLE001 - report the failed client instead of hiding it
            logger.warning("pki check: cannot list profiles for %s: %s", client_name, exc)
            statuses.append(
                ProfileCertStatus(
                    client_name=client_name,
                    path="",
                    filename="",
                    serial_hex=None,
                    not_after=None,
                    has_cert=False,
                    error=f"Не удалось получить список профилей: {exc}",
                )
            )
            continue
        for entry in files:
            path = entry.get("path") or ""
            if not path:
                continue
            filename = entry.get("filename") or Path(path).name
            if monotonic() >= deadline:
                statuses.append(_cert_status_timeout(client_name, path, filename))
                statuses.extend(_cert_status_timeout(name) for name in names[index + 1 :])
                return statuses
            try:
                content = adapter.read_profile_file(path)
            except Exception as exc:  # noqa: BLE001 - report the unreadable profile instead of hiding it
                logger.warning("pki check: cannot read profile %s for %s: %s", path, client_name, exc)
                statuses.append(
                    ProfileCertStatus(
                        client_name=client_name,
                        path=path,
                        filename=filename,
                        serial_hex=None,
                        not_after=None,
                        has_cert=False,
                        error=f"Не удалось прочитать профиль: {exc}",
                    )
                )
                continue
            pem = extract_pem_from_ovpn(content)
            statuses.append(
                ProfileCertStatus(
                    client_name=client_name,
                    path=path,
                    filename=filename,
                    serial_hex=cert_serial_hex_from_pem(pem) if pem else None,
                    not_after=cert_not_after_utc(pem) if pem else None,
                    has_cert=pem is not None,
                )
            )
    return statuses


def profile_cert_status_payload(statuses: list[ProfileCertStatus]) -> list[dict[str, object]]:
    payload: list[dict[str, object]] = []
    for cert_status in statuses:
        item: dict[str, object] = {
            "client_name": cert_status.client_name,
            "path": cert_status.path,
            "filename": cert_status.filename,
            "serial_hex": cert_status.serial_hex,
            "not_after": cert_status.not_after.isoformat() if cert_status.not_after else None,
            "has_cert": cert_status.has_cert,
        }
        if cert_status.error:
            item["error"] = cert_status.error
        payload.append(item)
    return payload


def profile_cert_statuses_from_payload(payload: list[dict[str, object]] | None) -> list[ProfileCertStatus]:
    statuses: list[ProfileCertStatus] = []
    for item in payload or []:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "")
        raw_error = item.get("error")
        error = str(raw_error) if raw_error else None
        if not path and not error:
            continue
        raw_serial = item.get("serial_hex")
        raw_not_after = item.get("not_after")
        statuses.append(
            ProfileCertStatus(
                client_name=str(item.get("client_name") or ""),
                path=path,
                filename=str(item.get("filename") or Path(path).name) if path else "",
                serial_hex=_normalize_serial_hex(str(raw_serial)) if raw_serial else None,
                not_after=parse_iso_expiry(str(raw_not_after)) if raw_not_after else None,
                has_cert=bool(item.get("has_cert", raw_serial is not None)),
                error=error,
            )
        )
    return statuses


def batched_profile_files(
    adapter,
    clients: list[tuple[str, VpnType]],
) -> dict[str, list[dict[str, str]]] | None:
    """One listing per CLIENTS_PER_REQUEST chunk; ``None`` when the agent cannot batch."""
    getter = getattr(adapter, "get_profile_files_batch", None)
    if getter is None:
        return None
    listed: dict[str, list[dict[str, str]]] = {}
    for start in range(0, len(clients), CLIENTS_PER_REQUEST):
        chunk = clients[start : start + CLIENTS_PER_REQUEST]
        try:
            part = getter(chunk)
        except Exception as exc:  # noqa: BLE001 - old agents answer 404; callers fall back to per-client
            logger.warning("pki check: batched profile listing unavailable: %s", exc)
            return None
        listed.update(part or {})
    return listed


def _profile_cert_statuses(adapter, client_names: list[str]) -> list[ProfileCertStatus] | None:
    """Batch cert facts from the node agent; ``None`` when this agent cannot produce them."""
    getter = getattr(adapter, "get_profile_cert_statuses", None)
    if getter is None:
        return None
    try:
        payload = getter(client_names)
    except HTTPException as exc:
        if exc.status_code in (status.HTTP_404_NOT_FOUND, status.HTTP_405_METHOD_NOT_ALLOWED):
            return None
        raise
    if payload is None:
        return None
    return profile_cert_statuses_from_payload(payload)


def validate_client_profiles(
    adapter,
    client_name: str,
    *,
    index_entries: list[EasyRsaIndexEntry] | None = None,
    now: datetime | None = None,
    files: list[dict[str, str]] | None = None,
) -> ProfileValidationResult:
    entries = index_entries if index_entries is not None else load_easyrsa_index(adapter)
    current = now or datetime.now(timezone.utc)
    issues: list[ProfileCertIssue] = []
    profile_files = files if files is not None else adapter.get_profile_files(client_name, VpnType.openvpn)
    for entry in profile_files:
        path = entry.get("path") or ""
        filename = entry.get("filename") or Path(path).name
        if not path:
            continue
        try:
            content = adapter.read_profile_file(path)
        except Exception as exc:  # noqa: BLE001 - unreadable profile is a validation issue, not a skip
            logger.warning("pki check: cannot read profile %s for %s: %s", path, client_name, exc)
            issues.append(
                ProfileCertIssue(
                    client_name=client_name,
                    path=path,
                    filename=filename,
                    serial_hex=None,
                    status="unreadable",
                )
            )
            continue
        issue = _issue_for_profile(
            client_name=client_name,
            path=path,
            filename=filename,
            content=content,
            entries=entries,
            now=current,
        )
        if issue is not None:
            issues.append(issue)
    return ProfileValidationResult(ready=not issues, issues=tuple(issues))


def validate_all_openvpn_profiles(
    adapter,
    client_names: list[str] | None = None,
    *,
    now: datetime | None = None,
) -> ProfileValidationResult:
    entries = load_easyrsa_index(adapter)
    if client_names is None:
        client_names = adapter.list_openvpn_clients()
    names = list(client_names)
    current = now or datetime.now(timezone.utc)
    statuses = _profile_cert_statuses(adapter, names)
    if statuses is not None:
        issues: list[ProfileCertIssue] = []
        seen_clients: set[str] = set()
        for cert_status in statuses:
            seen_clients.add(cert_status.client_name)
            if cert_status.error:
                issues.append(
                    ProfileCertIssue(
                        client_name=cert_status.client_name,
                        path=cert_status.path,
                        filename=cert_status.filename,
                        serial_hex=None,
                        status="unreadable",
                    )
                )
                continue
            issue = _issue_for_cert(
                client_name=cert_status.client_name,
                path=cert_status.path,
                filename=cert_status.filename,
                has_cert=cert_status.has_cert,
                serial_hex=cert_status.serial_hex,
                not_after=cert_status.not_after,
                entries=entries,
                now=current,
            )
            if issue is not None:
                issues.append(issue)
        for name in names:
            if name not in seen_clients:
                issues.append(
                    ProfileCertIssue(
                        client_name=name,
                        path="",
                        filename="",
                        serial_hex=None,
                        status="unknown",
                    )
                )
        return ProfileValidationResult(ready=not issues, issues=tuple(issues))

    listed = batched_profile_files(adapter, [(name, VpnType.openvpn) for name in names])
    all_issues: list[ProfileCertIssue] = []
    for name in names:
        files = None
        if listed is not None:
            # A client the agent left out of the batch is listed on its own, never skipped silently.
            files = listed.get(profile_files_batch_key(name, VpnType.openvpn))
        result = validate_client_profiles(adapter, name, index_entries=entries, now=current, files=files)
        all_issues.extend(result.issues)
    return ProfileValidationResult(ready=not all_issues, issues=tuple(all_issues))


def profile_issues_payload(result: ProfileValidationResult) -> list[dict[str, str | None]]:
    return [
        {
            "client_name": issue.client_name,
            "path": issue.path,
            "filename": issue.filename,
            "serial_hex": issue.serial_hex,
            "status": issue.status,
        }
        for issue in result.issues
    ]
