"""DB-IP Country Lite fallback for CIDR provider items.

Data source: DB-IP Country Lite (https://db-ip.com), licensed CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Mirror: sapics/ip-location-db
GitHub releases (https://github.com/sapics/ip-location-db):
https://github.com/sapics/ip-location-db/releases/download/latest/dbip-country-ipv4-num.csv
with SHA-256 checksum from
https://github.com/sapics/ip-location-db/releases/download/checksum/dbip-country-ipv4-num.csv.sha256

Adapted mapping: DB-IP numeric inclusive start/end rows are validated and held
in compact arrays; each input IPv4 CIDR without existing countries is clipped
to country ranges and split into minimal IPv4 CIDRs at country boundaries,
preserving the exact IPv4 union, existing region and existing geo data.
"""

from __future__ import annotations

import bisect
import hashlib
import ipaddress
import tempfile
import threading
import time
from array import array
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib import request
from urllib.parse import urlparse

DBIP_DATA_URL = "https://db-ip.com"
DBIP_LICENSE = "CC BY 4.0"
DBIP_LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
DBIP_MIRROR_REPO = "sapics/ip-location-db"
DBIP_MIRROR_URL = "https://github.com/sapics/ip-location-db"
DBIP_CSV_FILENAME = "dbip-country-ipv4-num.csv"
DBIP_CSV_URL = (
    "https://github.com/sapics/ip-location-db/releases/download/latest/"
    "dbip-country-ipv4-num.csv"
)
DBIP_CHECKSUM_URL = (
    "https://github.com/sapics/ip-location-db/releases/download/checksum/"
    "dbip-country-ipv4-num.csv.sha256"
)
DBIP_ATTRIBUTION = (
    "IP Geolocation by DB-IP (https://db-ip.com), "
    "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)"
)

PSEUDO_COUNTRY_CODES = frozenset({"ZZ", "XX", "EU", "AP", "A1", "A2", "O1"})
HTTP_TIMEOUT_SECONDS = 45
DOWNLOAD_DEADLINE_SECONDS = 180
MAX_CSV_BYTES = 32 * 1024 * 1024
MAX_CHECKSUM_BYTES = 4096
MAX_CSV_LINE_BYTES = 128
MAX_ROWS = 500_000
MAX_ASSET_AGE_DAYS = 45
_CSV_SPOOL_MEMORY_BYTES = 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024
_IPV4_MAX = (1 << 32) - 1


def is_dbip_version(value) -> bool:
    if not isinstance(value, str) or len(value) != 10:
        return False
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def dbip_marker_version(source) -> str | None:
    """Version from a provider source label ``[snapshot:]dbip:YYYY-MM-DD; ...``."""
    if not isinstance(source, str):
        return None
    text = source.strip()
    while text.startswith("snapshot:"):
        text = text[len("snapshot:"):]
    if not text.startswith("dbip:"):
        return None
    version = text[len("dbip:"):].split(";", 1)[0].strip()
    return version if is_dbip_version(version) else None


class DbipGeo:
    """Lazy, per-instance DB-IP country lookup for CIDR enrichment."""

    def __init__(self):
        self.version: str | None = None
        self._lock = threading.Lock()
        self._loaded = False
        self._failure: str | None = None
        self._starts = array("I")
        self._ends = array("I")
        self._codes = array("H")

    @property
    def failed(self) -> bool:
        return self._loaded and self._failure is not None

    def enrich(self, items):
        parsed = self._validate_items(items)
        self._ensure_loaded()
        return self._enrich_validated(parsed)

    @staticmethod
    def _validate_items(items):
        if items is None or isinstance(items, (str, bytes, dict)):
            raise ValueError("Список элементов CIDR пуст или некорректен")
        try:
            source_items = list(items)
        except TypeError as exc:
            raise ValueError("Список элементов CIDR некорректен") from exc
        if not source_items:
            raise ValueError("Список элементов CIDR пуст")

        parsed = []
        for item in source_items:
            if not isinstance(item, dict):
                raise ValueError("Элемент CIDR должен быть объектом")
            raw_cidr = item.get("cidr")
            if not isinstance(raw_cidr, str) or not raw_cidr.strip():
                raise ValueError("Некорректный CIDR")
            try:
                network = ipaddress.ip_network(raw_cidr.strip(), strict=False)
            except ValueError as exc:
                raise ValueError(f"Некорректный CIDR: {raw_cidr!r}") from exc
            if network.version != 4 or network.prefixlen == 0:
                raise ValueError(f"Некорректный IPv4 CIDR: {raw_cidr!r}")

            region = item.get("region") or None
            raw_countries = item.get("countries")
            countries = None
            if raw_countries:
                if isinstance(raw_countries, str):
                    countries = [raw_countries]
                elif isinstance(raw_countries, (list, tuple)):
                    countries = list(raw_countries)
                elif isinstance(raw_countries, set):
                    countries = sorted(raw_countries)
                else:
                    raise ValueError("Некорректные существующие страны CIDR")
                if any(
                    not isinstance(code, str) or not code.strip()
                    for code in countries
                ):
                    raise ValueError("Некорректные существующие страны CIDR")
            parsed.append((network, region, countries))
        return parsed

    def _ensure_loaded(self):
        with self._lock:
            if not self._loaded:
                try:
                    starts, ends, codes, version = self._load()
                except Exception as exc:  # noqa: BLE001 - contract reports any load failure as ValueError
                    self._failure = str(exc) or exc.__class__.__name__
                    self.version = None
                    self._loaded = True
                    raise ValueError(self._failure) from exc
                self._starts = starts
                self._ends = ends
                self._codes = codes
                self.version = version
                self._failure = None
                self._loaded = True
                return
            if self._failure is not None:
                raise ValueError(self._failure)

    @staticmethod
    def _load():
        deadline = time.monotonic() + DOWNLOAD_DEADLINE_SECONDS
        expected_sha256 = _fetch_checksum(deadline)
        with tempfile.SpooledTemporaryFile(max_size=_CSV_SPOOL_MEMORY_BYTES) as spool:
            response = _open_url(DBIP_CSV_URL)
            try:
                content_length = _content_length(response)
                if content_length is not None and content_length > MAX_CSV_BYTES:
                    raise ValueError("DB-IP CSV превышает допустимый размер")
                version = _asset_version(_response_header(response, "Last-Modified"))
                digest = hashlib.sha256()
                total = 0
                while True:
                    _check_deadline(deadline)
                    chunk = response.read(_READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    if not isinstance(chunk, (bytes, bytearray)):
                        raise ValueError("Некорректный поток DB-IP CSV")
                    total += len(chunk)
                    if total > MAX_CSV_BYTES:
                        raise ValueError("DB-IP CSV превышает допустимый размер")
                    digest.update(chunk)
                    spool.write(chunk)
                if content_length is not None and total != content_length:
                    raise ValueError("Неполный ответ DB-IP CSV")
            finally:
                _close_response(response)
            if digest.hexdigest() != expected_sha256:
                raise ValueError("Несовпадение SHA-256 для DB-IP CSV")
            spool.seek(0)
            starts = array("I")
            ends = array("I")
            codes = array("H")
            _parse_dataset(spool, starts, ends, codes, deadline)
        return starts, ends, codes, version

    @staticmethod
    def _decode_code(value):
        return chr((value >> 8) & 0xFF) + chr(value & 0xFF)

    def _segments(self, start, end):
        starts = self._starts
        ends = self._ends
        codes = self._codes
        count = len(starts)
        idx = bisect.bisect_right(starts, start) - 1
        if idx < 0:
            idx = 0
        pos = start
        segments = []
        while pos <= end:
            while idx < count and ends[idx] < pos:
                idx += 1
            if idx >= count or starts[idx] > pos:
                raise ValueError("DB-IP не покрывает диапазон IPv4")
            seg_end = min(end, ends[idx])
            code = self._decode_code(codes[idx])
            if code in PSEUDO_COUNTRY_CODES:
                raise ValueError("DB-IP вернул псевдокод страны")
            if segments and segments[-1][2] == code and segments[-1][1] + 1 == pos:
                segments[-1] = (segments[-1][0], seg_end, code)
            else:
                segments.append((pos, seg_end, code))
            pos = seg_end + 1
            if seg_end == ends[idx]:
                idx += 1
        return segments

    def _enrich_validated(self, parsed):
        result = []
        for network, region, existing_countries in parsed:
            if existing_countries:
                result.append({
                    "cidr": str(network),
                    "region": region,
                    "countries": existing_countries,
                })
                continue
            start = int(network.network_address)
            end = int(network.broadcast_address)
            for seg_start, seg_end, code in self._segments(start, end):
                for prefix in ipaddress.summarize_address_range(
                    ipaddress.IPv4Address(seg_start),
                    ipaddress.IPv4Address(seg_end),
                ):
                    result.append({
                        "cidr": str(prefix),
                        "region": region,
                        "countries": [code],
                    })
        return result


def _open_url(url):
    parsed = urlparse(str(url or ""))
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("URL источника DB-IP должен использовать HTTPS")
    response = request.urlopen(str(url), timeout=HTTP_TIMEOUT_SECONDS)
    geturl = getattr(response, "geturl", None)
    if callable(geturl):
        final = urlparse(str(geturl() or ""))
        if final.scheme != "https" or not final.netloc:
            _close_response(response)
            raise ValueError("Итоговый URL источника DB-IP должен использовать HTTPS")
    return response


def _check_deadline(deadline):
    if time.monotonic() > deadline:
        raise ValueError("Превышен общий лимит времени загрузки DB-IP")


def _close_response(response):
    close = getattr(response, "close", None)
    if callable(close):
        close()


def _response_header(response, name):
    headers = getattr(response, "headers", None)
    if headers is None and hasattr(response, "info"):
        try:
            headers = response.info()
        except Exception:  # noqa: BLE001 - missing optional headers are reported by caller
            headers = None
    if headers is None and hasattr(response, "getheader"):
        try:
            return response.getheader(name)
        except Exception:  # noqa: BLE001 - missing optional headers are reported by caller
            return None
    if headers is None:
        return None
    value = headers.get(name) if hasattr(headers, "get") else None
    if value is None and hasattr(headers, "get"):
        value = headers.get(name.lower())
    if value is None and hasattr(headers, "items"):
        lowered = name.lower()
        for key, item in headers.items():
            if str(key).lower() == lowered:
                return item
    return value


def _content_length(response):
    raw = _response_header(response, "Content-Length")
    if raw is None or not str(raw).strip():
        return None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректный Content-Length DB-IP") from exc
    if value < 0:
        raise ValueError("Некорректный Content-Length DB-IP")
    return value


def _read_limited(response, limit, deadline):
    data = bytearray()
    while True:
        _check_deadline(deadline)
        chunk = response.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        if not isinstance(chunk, (bytes, bytearray)):
            raise ValueError("Некорректный поток DB-IP")
        if len(data) + len(chunk) > limit:
            raise ValueError("Ответ DB-IP превышает допустимый размер")
        data.extend(chunk)
    return bytes(data)


def _fetch_checksum(deadline):
    response = _open_url(DBIP_CHECKSUM_URL)
    try:
        content_length = _content_length(response)
        if content_length is not None and content_length > MAX_CHECKSUM_BYTES:
            raise ValueError("Файл SHA-256 DB-IP превышает допустимый размер")
        data = _read_limited(response, MAX_CHECKSUM_BYTES, deadline)
        if content_length is not None and len(data) != content_length:
            raise ValueError("Неполный ответ SHA-256 DB-IP")
    finally:
        _close_response(response)
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("Некорректный файл SHA-256 DB-IP") from exc
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        raise ValueError("Некорректный файл SHA-256 DB-IP")
    parts = lines[0].split()
    if len(parts) not in (1, 2):
        raise ValueError("Некорректный файл SHA-256 DB-IP")
    expected = parts[0].lower()
    if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
        raise ValueError("Некорректный SHA-256 DB-IP")
    if len(parts) == 2 and Path(parts[1]).name != DBIP_CSV_FILENAME:
        raise ValueError("SHA-256 DB-IP относится к другому файлу")
    return expected


def _asset_version(raw_value):
    if not raw_value:
        raise ValueError("DB-IP mirror не вернул дату ассета")
    try:
        parsed = parsedate_to_datetime(str(raw_value))
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректная дата ассета DB-IP") from exc
    if parsed is None:
        raise ValueError("Некорректная дата ассета DB-IP")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    asset_date = parsed.astimezone(timezone.utc).date()
    today = datetime.now(timezone.utc).date()
    if asset_date > today:
        raise ValueError("Дата ассета DB-IP находится в будущем")
    if (today - asset_date).days > MAX_ASSET_AGE_DAYS:
        raise ValueError("Ассет DB-IP устарел")
    return asset_date.isoformat()


def _parse_dataset(stream, starts, ends, codes, deadline):
    prev_end = -1
    rows = 0
    for raw_line in stream:
        _check_deadline(deadline)
        rows += 1
        if rows > MAX_ROWS:
            raise ValueError("DB-IP CSV содержит слишком много строк")
        if len(raw_line) > MAX_CSV_LINE_BYTES:
            raise ValueError("Строка DB-IP CSV слишком длинная")
        line = raw_line.strip()
        if not line:
            raise ValueError("Пустая строка в DB-IP CSV")
        parts = line.split(b",")
        if len(parts) != 3:
            raise ValueError("Некорректная строка DB-IP CSV")
        start_raw, end_raw, code_raw = (part.strip() for part in parts)
        if not start_raw.isdigit() or not end_raw.isdigit():
            raise ValueError("Некорректный диапазон IPv4 в DB-IP CSV")
        start = int(start_raw)
        end = int(end_raw)
        if start > end or end > _IPV4_MAX:
            raise ValueError("Некорректный диапазон IPv4 в DB-IP CSV")
        try:
            code = code_raw.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError("Некорректный код страны DB-IP") from exc
        if (
            len(code) != 2
            or not code.isalpha()
            or not code.isupper()
            or code in PSEUDO_COUNTRY_CODES
        ):
            raise ValueError(f"Некорректный код страны DB-IP: {code!r}")
        if start <= prev_end:
            raise ValueError("Диапазоны DB-IP должны быть отсортированы без пересечений")
        prev_end = end
        starts.append(start)
        ends.append(end)
        codes.append((ord(code[0]) << 8) | ord(code[1]))
    if not rows:
        raise ValueError("Пустой DB-IP CSV")
