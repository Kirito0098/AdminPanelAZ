import fcntl
import functools
import io
import logging
import os
import re
import shutil
import signal
import subprocess
import tarfile
import tempfile
import time
import zlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import HTTPException, status

from app.config import get_settings
from app.models import VpnType
from app.schemas import MonitoringService, OpenVpnClient, WireGuardPeer
from app.services.antizapret_backup import AntizapretBackupService
from app.services.cidr.list_files import write_list_text
from app.services.client_names import CLIENT_NAME_RE
from app.services.file_editor import EDITABLE_FILES, KRESD_CUSTOM_UNITS
from app.services.openvpn_management import openvpn_management_service
from app.services.path_stash import stashed
from app.services.profile_files import ProfileDirIndex, profile_files_batch_key, script_profile_name

settings = get_settings()
logger = logging.getLogger(__name__)
# doall.sh budget: full run downloads ~100 MB of host lists, ``ips`` mode only re-parses CIDR.
APPLY_TIMEOUT_ENV = "ANTIZAPRET_APPLY_TIMEOUT_SECONDS"
DEFAULT_APPLY_TIMEOUT_SECONDS = 300
# The panel must outlive the agent request, otherwise it reports a timeout while the agent still works.
APPLY_AGENT_TIMEOUT_MARGIN_SECONDS = 30
WIREGUARD_SERVER_INTERFACES = frozenset({"antizapret", "vpn"})
WIREGUARD_SERVER_CONFIG_DIR = Path("/etc/wireguard")
WIREGUARD_TEMPLATES_DIR = Path("/etc/wireguard/templates")
# OpenVPN server conf → systemd unit, which setup.sh restarts after changing the file.
OPENVPN_TUNING_UNITS: dict[str, str] = {
    "antizapret-udp.conf": "openvpn-server@antizapret-udp",
    "antizapret-tcp.conf": "openvpn-server@antizapret-tcp",
    "vpn-udp.conf": "openvpn-server@vpn-udp",
    "vpn-tcp.conf": "openvpn-server@vpn-tcp",
}
OPENVPN_PROTOCOL_UNITS: tuple[str, ...] = (
    "openvpn-server@antizapret-udp",
    "openvpn-server@antizapret-tcp",
    "openvpn-server@vpn-udp",
    "openvpn-server@vpn-tcp",
    "wg-quick@antizapret",
    "wg-quick@vpn",
)
WIREGUARD_CLIENT_PROFILE_DIRS = ("wireguard", "amneziawg")
OPENVPN_CLIENT_PROFILE_DIR = "openvpn"
OPENVPN_CCD_DIR = Path("/etc/openvpn/ccd")
PROFILE_FILE_SUFFIXES = frozenset({".ovpn", ".conf"})
EASYRSA3_ROOT = Path("/etc/openvpn/easyrsa3")
EASYRSA_INDEX_PATH = EASYRSA3_ROOT / "pki" / "index.txt"
EASYRSA_BIN = "/usr/share/easy-rsa/easyrsa"

# client.sh правит общие конфиги через ``sed -i``: параллельный запуск возвращает удалённого клиента.
CLIENT_SCRIPT_LOCK = Path(os.environ.get("ANTIZAPRET_CLIENT_LOCK", "/run/antizapret-client.lock"))
CLIENT_SCRIPT_LOCK_WAIT_SECONDS = 120.0
_CLIENT_SCRIPT_READ_COMMANDS = frozenset({"3", "6"})

# EasyRSA refuses to revoke a certificate that is already revoked. Such a client is already dead,
# so deleting it must clean the leftover files instead of failing the whole operation.
_ALREADY_REVOKED_MARKERS = (
    "a conflicting file exists",
    "already revoked",
    "already been revoked",
)

# EasyRSA cannot revoke a CN it has no issued certificate for: the client is already gone.
_NO_CERTIFICATE_MARKERS = (
    "unable to revoke as no certificate was found",
    "no certificate was found",
)

# AntiZapret's WireGuard script answers this when the peer is not in the server config.
_WIREGUARD_CLIENT_MISSING_MARKERS = ("please check if client exists",)


def checked_client_list(names: object) -> list[str]:
    """Never treat an incomplete inventory as an empty one during HA sync."""
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not CLIENT_NAME_RE.fullmatch(name) for name in names
    ):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Узел вернул некорректный список VPN-клиентов. Проверьте конфигурацию VPN на узле.",
        )
    return names


def apply_timeout_seconds() -> int:
    """doall.sh budget from ``ANTIZAPRET_APPLY_TIMEOUT_SECONDS`` (default 300)."""
    try:
        value = int(os.environ.get(APPLY_TIMEOUT_ENV, ""))
    except (TypeError, ValueError):
        return DEFAULT_APPLY_TIMEOUT_SECONDS
    return value if value > 0 else DEFAULT_APPLY_TIMEOUT_SECONDS


def apply_agent_timeout_seconds() -> float:
    """Panel-side HTTP timeout: the agent must time out first, not the panel."""
    return float(apply_timeout_seconds() + APPLY_AGENT_TIMEOUT_MARGIN_SECONDS)

# Agent subprocess budgets mirrored here so panel HTTP timeouts outlive the worst case.
SERVICE_RESTART_TIMEOUT_SECONDS = 60
AWG_QUICK_RESTART_TIMEOUT_SECONDS = 120
OPENVPN_PATCH_BUILD_TIMEOUT_SECONDS = 1800
RECREATE_PROFILES_TIMEOUT_SECONDS = 300
AGENT_BUDGET_MARGIN_SECONDS = 30


def _panel_timeout_for_budget(budget_seconds: int) -> float:
    return float(budget_seconds + AGENT_BUDGET_MARGIN_SECONDS)


def recreate_profiles_agent_timeout_seconds() -> float:
    return _panel_timeout_for_budget(RECREATE_PROFILES_TIMEOUT_SECONDS)


def dns_servers_agent_timeout_seconds() -> float:
    # Up to 2 kresd restarts + rollback restarts + antizapret restart.
    budget = 2 * SERVICE_RESTART_TIMEOUT_SECONDS * 2 + AWG_QUICK_RESTART_TIMEOUT_SECONDS
    return _panel_timeout_for_budget(budget)


def client_subnets_agent_timeout_seconds() -> float:
    # 3 kresd restarts + rollback + 2 awg-quick restarts.
    budget = 3 * SERVICE_RESTART_TIMEOUT_SECONDS * 2 + 2 * AWG_QUICK_RESTART_TIMEOUT_SECONDS
    return _panel_timeout_for_budget(budget)


def openvpn_conf_patch_agent_timeout_seconds(*, units: int) -> float:
    # Every patched/rolled-back unit may take its own restart timeout.
    return _panel_timeout_for_budget(max(0, units) * SERVICE_RESTART_TIMEOUT_SECONDS * 2)


def openvpn_protocols_agent_timeout_seconds() -> float:
    return _panel_timeout_for_budget(len(OPENVPN_PROTOCOL_UNITS) * AWG_QUICK_RESTART_TIMEOUT_SECONDS)


def openvpn_multihome_agent_timeout_seconds() -> float:
    return _panel_timeout_for_budget(len(OPENVPN_TUNING_UNITS) * SERVICE_RESTART_TIMEOUT_SECONDS)


def openvpn_patch_build_agent_timeout_seconds() -> float:
    return _panel_timeout_for_budget(OPENVPN_PATCH_BUILD_TIMEOUT_SECONDS)


@contextmanager
def _client_files_lock() -> Iterator[None]:
    """One client.sh/easyrsa change at a time, across threads and panel processes."""
    try:
        handle = CLIENT_SCRIPT_LOCK.open("a+", encoding="utf-8")
    except OSError:
        logger.warning("cannot open %s, continuing unlocked", CLIENT_SCRIPT_LOCK, exc_info=True)
        yield
        return
    with handle:
        deadline = time.monotonic() + CLIENT_SCRIPT_LOCK_WAIT_SECONDS
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Узел занят другой операцией с клиентами, команда не выполнена — повторите через минуту",
                    ) from None
                time.sleep(0.05)
        yield


def _kill_process_group(proc: subprocess.Popen) -> None:
    """Kill the whole doall.sh tree: update.sh/parse.sh/curl keep writing config/ after a timeout."""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except OSError:
        logger.warning("doall.sh: cannot kill process group of pid %s", proc.pid, exc_info=True)
        try:
            proc.kill()
        except OSError:
            logger.warning("doall.sh: cannot kill pid %s", proc.pid, exc_info=True)


def _install_staged(src: Path, dst: Path) -> None:
    os.rename(src, dst)


def _archive_has_any_file(data: bytes) -> bool:
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            return any(member.isfile() for member in archive.getmembers())
    except (tarfile.TarError, EOFError, zlib.error, OSError):
        return True


def _extract_to_staging(data: bytes, parent: Path, select: Callable[[str], bool], what: str) -> Path:
    """Unpack the selected members next to ``parent``'s live content; any damage aborts before changes."""
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Пустой архив {what}")
    parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".import-", dir=parent))
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            members = [member for member in archive.getmembers() if select(member.name)]
            archive.extractall(path=staging, members=members, filter="data")
    except (tarfile.TarError, EOFError, zlib.error, OSError) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Архив {what} повреждён или не распаковывается ({exc}) — текущие файлы не изменены",
        ) from exc
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return staging


_WG_ADDRESS_RE = re.compile(r"^Address\s*=\s*(\S+)", re.M)


def _openvpn_profile_owner(content: str) -> str | None:
    from app.services.openvpn_cert import cert_common_name, extract_pem_from_ovpn

    pem = extract_pem_from_ovpn(content)
    return cert_common_name(pem) if pem else None


class AntiZapretService:
    def __init__(self, base_path: Path | None = None):
        self.base_path = base_path or settings.antizapret_path
        self.client_script = self.base_path / "client.sh"
        self.client_dir = self.base_path / "client"
        self.config_dir = self.base_path / "config"
        self.knot_resolver_dir = Path("/etc/knot-resolver")
        self.openvpn_logs = Path(settings.openvpn_socket_dir)
        self.openvpn_ccd_dir = OPENVPN_CCD_DIR

    def _run_client_script(self, *args: str, timeout: int = 120) -> str:
        if not self.client_script.exists():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Скрипт AntiZapret не найден: {self.client_script}",
            )
        cmd = [str(self.client_script), *args]
        lock = nullcontext() if args[0] in _CLIENT_SCRIPT_READ_COMMANDS else _client_files_lock()
        try:
            with lock:
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Таймаут выполнения команды AntiZapret",
            ) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Ошибка запуска AntiZapret: {exc}",
            ) from exc

        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode != 0:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Ошибка AntiZapret: {output.strip() or 'неизвестная ошибка'}",
            )
        # client.sh can exit 0 even if ls/grep failed inside a pipeline.
        if args[0] in _CLIENT_SCRIPT_READ_COMMANDS:
            if (result.stderr or "").strip():
                logger.warning("client.sh %s failed to read VPN client inventory", args[0])
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Не удалось прочитать список VPN-клиентов. Проверьте установку AntiZapret на узле.",
                )
            return (result.stdout or "").strip()
        return output.strip()

    def validate_client_name(self, name: str) -> str:
        if not CLIENT_NAME_RE.match(name):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Имя клиента: 1–32 символа (a-z, A-Z, 0-9, _, -)",
            )
        return name

    def add_openvpn_client(self, client_name: str, cert_expire_days: int = 3650) -> str:
        self.validate_client_name(client_name)
        return self._run_client_script("1", client_name, str(cert_expire_days))

    def revoke_superseded_openvpn_certs(self, client_name: str) -> int:
        """Revoke every still-valid certificate of the client except the one now served.

        ``client.sh`` re-signs an existing CN on renewal and leaves the previous certificate valid in
        ``index.txt``. Each old certificate is revoked by serial through a throwaway ``issued/`` copy
        of its archived PEM, so ``easyrsa revoke`` never moves the live certificate, key or request.
        """
        self.validate_client_name(client_name)
        from app.services.openvpn_pki import cert_serial_hex_from_pem, parse_easyrsa_index, superseded_valid_serials

        pki_dir = EASYRSA_INDEX_PATH.parent
        try:
            served = cert_serial_hex_from_pem((pki_dir / "issued" / f"{client_name}.crt").read_text(encoding="utf-8"))
        except OSError:
            served = None
        serials = superseded_valid_serials(
            parse_easyrsa_index(self.read_easyrsa_index()), client_name, keep_serial=served
        )
        revoked = 0
        try:
            for serial in serials:
                archived = pki_dir / "certs_by_serial" / f"{serial}.pem"
                if not archived.is_file():
                    logger.warning("Cannot revoke superseded OpenVPN cert %s of %s: %s is missing", serial, client_name, archived)
                    continue
                base = f"{client_name}.superseded-{serial}"
                temp = pki_dir / "issued" / f"{base}.crt"
                shutil.copyfile(archived, temp)
                try:
                    self._run_easyrsa("--batch", "revoke", base)
                finally:
                    temp.unlink(missing_ok=True)
                revoked += 1
        finally:
            if revoked:
                self._run_easyrsa("gen-crl")
                os.chmod(pki_dir, 0o755)  # nosec B103 -- OpenVPN (nobody) должен читать crl.pem в каталоге PKI
                os.chmod(pki_dir / "crl.pem", 0o644)
        return revoked

    def _run_easyrsa(self, *args: str, timeout: int = 120) -> str:
        env = {**os.environ, "LC_ALL": "C", "EASYRSA_PKI": str(EASYRSA_INDEX_PATH.parent), "EASYRSA_CRL_DAYS": "3650"}
        try:
            with _client_files_lock():
                result = subprocess.run(
                    [EASYRSA_BIN, *args],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                    env=env,
                    cwd=str(EASYRSA3_ROOT),
                )
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Таймаут выполнения easyrsa",
            ) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Ошибка запуска easyrsa: {exc}",
            ) from exc
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode != 0:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Ошибка easyrsa: {output.strip() or 'неизвестная ошибка'}",
            )
        return output.strip()

    def delete_openvpn_client(self, client_name: str) -> str:
        self.validate_client_name(client_name)
        try:
            return self._run_client_script("2", client_name)
        except HTTPException as exc:
            if self._openvpn_client_gone(client_name, exc):
                removed = self._purge_openvpn_client_artifacts(client_name)
                logger.warning(
                    "AntiZapret has no certificate for OpenVPN client %s; removed %d leftover file(s)",
                    client_name,
                    removed,
                )
                return f"Клиент {client_name} уже отсутствует: файлов удалено {removed}"
            if not self._openvpn_client_cert_only_revoked(client_name, exc):
                raise
            removed = self._purge_openvpn_client_artifacts(client_name)
            logger.warning(
                "AntiZapret cannot revoke OpenVPN client %s (certificate already revoked); "
                "removed %d leftover file(s) instead",
                client_name,
                removed,
            )
            return f"Клиент {client_name} удалён: сертификат уже отозван, файлов удалено {removed}"

    def _openvpn_client_gone(self, client_name: str, exc: HTTPException) -> bool:
        """True only when EasyRSA has no certificate and no profile is left for the client.

        Same guard as the «already revoked» path: a client with profiles or a still-valid
        index entry keeps its files and the original error.
        """
        detail = str(exc.detail or "").lower()
        if not any(marker in detail for marker in _NO_CERTIFICATE_MARKERS):
            return False
        try:
            if self.get_profile_files(client_name, VpnType.openvpn):
                return False
            from app.services.openvpn_pki import load_easyrsa_index

            entries = load_easyrsa_index(self)
        except Exception as verify_exc:  # noqa: BLE001 — verification must never mask the delete error
            logger.warning("Cannot verify PKI state of OpenVPN client %s: %s", client_name, verify_exc)
            return False
        return not any(entry.common_name == client_name and entry.status == "V" for entry in entries)

    def _openvpn_client_cert_only_revoked(self, client_name: str, exc: HTTPException) -> bool:
        """True only when the script failed because every profile cert is already revoked/expired.

        Purging files on any other error would delete a client whose certificate is still valid,
        so the PKI state is verified before falling back.
        """
        detail = str(exc.detail or "").lower()
        if not any(marker in detail for marker in _ALREADY_REVOKED_MARKERS):
            return False
        try:
            from app.services.openvpn_pki import validate_client_profiles

            result = validate_client_profiles(self, client_name)
        except Exception as verify_exc:  # noqa: BLE001 — verification must never mask the delete error
            logger.warning("Cannot verify PKI state of OpenVPN client %s: %s", client_name, verify_exc)
            return False
        if result.ready or not result.issues:
            return False
        return all(issue.status in {"revoked", "expired"} for issue in result.issues)

    def _purge_openvpn_client_artifacts(self, client_name: str) -> int:
        """Remove profile files and the ccd entry of a client whose certificate is already dead."""
        removed = self._purge_profile_files(client_name, VpnType.openvpn)
        ccd = self.openvpn_ccd_dir / client_name
        try:
            if ccd.is_file():
                ccd.unlink()
                removed += 1
        except OSError as exc:
            logger.warning("Cannot remove %s: %s", ccd, exc)
        return removed

    def _purge_profile_files(self, client_name: str, vpn_type: VpnType) -> int:
        """Remove profile files of a client that no longer exists on the node."""
        try:
            entries = self.get_profile_files(client_name, vpn_type)
        except Exception as exc:  # noqa: BLE001 — a broken listing must not block the cleanup
            logger.warning("Cannot list %s profiles of %s: %s", vpn_type.value, client_name, exc)
            return 0
        removed = 0
        for entry in entries:
            path = entry.get("path")
            if not path:
                continue
            try:
                profile = Path(path)
                if profile.is_file():
                    profile.unlink()
                    removed += 1
            except OSError as exc:
                logger.warning("Cannot remove %s: %s", path, exc)
        return removed

    def list_openvpn_clients(self) -> list[str]:
        output = self._run_client_script("3")
        clients: list[str] = []
        for line in output.splitlines():
            line = line.strip()
            # The header has spaces; a client may be named OpenVPN-something.
            if line and not (line.startswith("OpenVPN") and " " in line) and line != "client names:":
                clients.append(line)
        return checked_client_list(clients)

    def add_wireguard_client(self, client_name: str) -> str:
        self.validate_client_name(client_name)
        return self._run_client_script("4", client_name)

    def delete_wireguard_client(self, client_name: str) -> str:
        self.validate_client_name(client_name)
        try:
            return self._run_client_script("5", client_name)
        except HTTPException as exc:
            if not self._wireguard_client_missing(client_name, exc):
                raise
            removed = self._purge_profile_files(client_name, VpnType.wireguard)
            logger.warning(
                "AntiZapret has no WireGuard peer %s; removed %d leftover file(s)",
                client_name,
                removed,
            )
            return f"Клиент {client_name} уже отсутствует: файлов удалено {removed}"

    def _wireguard_client_missing(self, client_name: str, exc: HTTPException) -> bool:
        """True only when the script reports a missing peer and the live list agrees."""
        detail = str(exc.detail or "").lower()
        if not any(marker in detail for marker in _WIREGUARD_CLIENT_MISSING_MARKERS):
            return False
        try:
            clients = {name.strip().lower() for name in self.list_wireguard_clients()}
        except Exception as verify_exc:  # noqa: BLE001 — verification must never mask the delete error
            logger.warning("Cannot list WireGuard clients to verify %s: %s", client_name, verify_exc)
            return False
        return client_name.strip().lower() not in clients

    def list_wireguard_clients(self) -> list[str]:
        output = self._run_client_script("6")
        clients: list[str] = []
        for line in output.splitlines():
            line = line.strip()
            # The header has spaces; a client may be named WireGuard-something.
            if line and not (line.startswith("WireGuard") and " " in line) and line != "client names:":
                clients.append(line)
        return checked_client_list(clients)

    def recreate_profiles(self) -> str:
        return self._run_client_script("7", timeout=300)

    def read_easyrsa_index(self) -> str:
        if not EASYRSA_INDEX_PATH.is_file():
            return ""
        return EASYRSA_INDEX_PATH.read_text(encoding="utf-8", errors="replace")

    def get_openvpn_cert_expiry_map(self) -> dict[str, str]:
        """CN → ISO-8601 UTC notAfter for every still-valid OpenVPN client certificate."""
        from app.services.openvpn_pki import cert_expiry_map_by_cn, parse_easyrsa_index

        result: dict[str, str] = {}
        for cn, not_after in cert_expiry_map_by_cn(parse_easyrsa_index(self.read_easyrsa_index())).items():
            result[cn] = not_after.strftime("%Y-%m-%dT%H:%M:%SZ")
        return result

    def _wireguard_server_config_path(self, interface: str) -> Path:
        normalized = (interface or "").strip().lower()
        if normalized not in WIREGUARD_SERVER_INTERFACES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Недопустимый WireGuard interface: {interface}",
            )
        return WIREGUARD_SERVER_CONFIG_DIR / f"{normalized}.conf"

    def read_wireguard_server_config(self, interface: str) -> str:
        path = self._wireguard_server_config_path(interface)
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def write_wireguard_server_config(self, interface: str, content: str) -> None:
        path = self._wireguard_server_config_path(interface)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content or "", encoding="utf-8")

    def apply_wireguard_runtime(self) -> dict:
        from app.services.wg_runtime import sync_all_wireguard_interfaces

        return sync_all_wireguard_interfaces()

    def export_easyrsa3_archive(self) -> bytes:
        if not EASYRSA3_ROOT.is_dir():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Каталог easyrsa3 не найден: {EASYRSA3_ROOT}",
            )
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for item in sorted(EASYRSA3_ROOT.rglob("*")):
                if not item.is_file():
                    continue
                arcname = item.relative_to(EASYRSA3_ROOT.parent).as_posix()
                archive.add(item, arcname=arcname)
        return buffer.getvalue()

    def import_easyrsa3_archive(self, data: bytes) -> None:
        staging = _extract_to_staging(
            data,
            EASYRSA3_ROOT.parent,
            lambda name: name == "easyrsa3" or name.startswith("easyrsa3/"),
            "easyrsa3",
        )
        try:
            extracted = staging / "easyrsa3"
            if not extracted.is_dir():
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Архив easyrsa3 не содержит каталог easyrsa3 — текущий PKI не изменён",
                )
            with stashed([EASYRSA3_ROOT]):
                _install_staged(extracted, EASYRSA3_ROOT)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    def create_antizapret_backup(self) -> dict[str, str]:
        return AntizapretBackupService(install_dir=self.base_path).create_backup()

    def restore_antizapret_backup(self, archive_path: str) -> dict[str, str]:
        return AntizapretBackupService(install_dir=self.base_path).restore_backup(archive_path)

    def restore_antizapret_backup_for_ha_replica(self, archive_path: str) -> dict[str, str]:
        return AntizapretBackupService(install_dir=self.base_path).restore_backup_for_ha_replica(archive_path)

    def list_wireguard_server_config_files(self) -> list[str]:
        if not WIREGUARD_SERVER_CONFIG_DIR.is_dir():
            return []
        return sorted(path.name for path in WIREGUARD_SERVER_CONFIG_DIR.glob("*.conf") if path.is_file())

    def delete_wireguard_server_config_file(self, filename: str) -> None:
        if not filename.endswith(".conf") or "/" in filename or ".." in filename:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Недопустимое имя WireGuard config: {filename}",
            )
        path = WIREGUARD_SERVER_CONFIG_DIR / filename
        if path.is_file():
            path.unlink()

    def get_antizapret_fingerprints(self) -> dict[str, str]:
        return AntizapretBackupService(install_dir=self.base_path).get_fingerprints()

    def get_config_file_fingerprints(self) -> dict[str, str]:
        return AntizapretBackupService(install_dir=self.base_path).get_config_file_fingerprints()

    def get_profile_files(self, client_name: str, vpn_type: VpnType) -> list[dict[str, str]]:
        return self._profile_files(client_name, vpn_type, ProfileDirIndex(), self._wg_clients_by_address)

    def get_profile_files_batch(self, clients: list[tuple[str, VpnType]]) -> dict[str, list[dict[str, str]]]:
        """Same answers as ``get_profile_files``, with each directory and server config read once."""
        index = ProfileDirIndex()
        wg_clients = functools.cache(self._wg_clients_by_address)
        return {
            profile_files_batch_key(name, vpn_type): self._profile_files(name, vpn_type, index, wg_clients)
            for name, vpn_type in clients
        }

    def _profile_files(
        self,
        client_name: str,
        vpn_type: VpnType,
        index: ProfileDirIndex,
        wg_clients: Callable[[str], dict[str, list[str]]],
    ) -> list[dict[str, str]]:
        files: list[dict[str, str]] = []
        if vpn_type == VpnType.openvpn:
            search_dirs = [
                ("openvpn", "antizapret", "antizapret", ".ovpn"),
                ("openvpn", "antizapret-udp", "antizapret-udp", "-udp.ovpn"),
                ("openvpn", "antizapret-tcp", "antizapret-tcp", "-tcp.ovpn"),
                ("openvpn", "vpn", "vpn", ".ovpn"),
                ("openvpn", "vpn-udp", "vpn-udp", "-udp.ovpn"),
                ("openvpn", "vpn-tcp", "vpn-tcp", "-tcp.ovpn"),
            ]
            for proto, variant, label, suffix in search_dirs:
                directory = self.client_dir / proto / variant
                for path in self._client_profile_paths(index, directory, client_name, suffix, _openvpn_profile_owner):
                    files.append({
                        "protocol": "openvpn",
                        "variant": label,
                        "filename": path.name,
                        "path": str(path),
                    })
        else:
            for proto, variant, suffix in [
                ("wireguard", "antizapret", "-wg.conf"),
                ("wireguard", "vpn", "-wg.conf"),
                ("amneziawg", "antizapret", "-am.conf"),
                ("amneziawg", "vpn", "-am.conf"),
            ]:
                directory = self.client_dir / proto / variant
                for path in self._client_profile_paths(
                    index,
                    directory,
                    client_name,
                    suffix,
                    lambda content, iface=variant: self._wg_profile_owner(content, wg_clients(iface)),
                ):
                    files.append({
                        "protocol": proto,
                        "variant": variant,
                        "filename": path.name,
                        "path": str(path),
                    })
        return files

    @staticmethod
    def _client_profile_paths(
        index: ProfileDirIndex,
        directory: Path,
        client_name: str,
        suffix: str,
        owner_of: Callable[[str], str | None],
    ) -> list[Path]:
        """Profiles of one client, including those whose name ``client.sh`` shortened.

        ``antizapret-client`` and ``client`` share one file, so a shortened name is accepted only when
        the profile itself proves whose it is.
        """
        paths = index.paths(directory, client_name, suffix)
        short_name = script_profile_name(client_name)
        if paths or not short_name or short_name == client_name:
            return paths
        owned: list[Path] = []
        for path in index.paths(directory, short_name, suffix):
            try:
                owner = owner_of(path.read_text(encoding="utf-8", errors="replace"))
            except OSError as exc:
                logger.warning("Cannot read profile %s to find its owner: %s", path, exc)
                continue
            if owner is not None and owner.lower() == client_name.lower():
                owned.append(path)
        return owned

    def _wg_clients_by_address(self, interface: str) -> dict[str, list[str]]:
        """Clients of the server config of ``interface`` by tunnel address."""
        from app.services.client_local_ip import parse_wireguard_allowed_ips_by_client

        clients: dict[str, list[str]] = {}
        for name, ips in parse_wireguard_allowed_ips_by_client(self.read_wireguard_server_config(interface)).items():
            for address in set(ips):
                clients.setdefault(address, []).append(name)
        return clients

    @staticmethod
    def _wg_profile_owner(content: str, clients_by_address: dict[str, list[str]]) -> str | None:
        """Client whose tunnel address is the profile's ``Address``; shared addresses prove nothing."""
        from app.services.client_local_ip import normalize_tunnel_ip

        match = _WG_ADDRESS_RE.search(content)
        address = normalize_tunnel_ip(match.group(1)) if match else None
        owners = clients_by_address.get(address, []) if address else []
        return owners[0] if len(owners) == 1 else None

    def read_profile_file(self, path: str) -> str:
        file_path = self._resolve_profile_file_path(path)
        if not file_path.exists():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")
        return file_path.read_text(encoding="utf-8", errors="replace")

    def write_profile_file(self, path: str, content: str) -> None:
        file_path = self._resolve_profile_file_path(path)
        if file_path.suffix not in PROFILE_FILE_SUFFIXES:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Доступ к файлу запрещён")
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content or "", encoding="utf-8")

    def _resolve_profile_file_path(self, path: str) -> Path:
        file_path = Path(path).resolve()
        client_root = self.client_dir.resolve()
        if not file_path.is_relative_to(client_root):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Доступ к файлу запрещён")
        return file_path

    def export_wireguard_client_profiles_archive(self) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for subdir in WIREGUARD_CLIENT_PROFILE_DIRS:
                root = self.client_dir / subdir
                if not root.is_dir():
                    continue
                for item in sorted(root.rglob("*")):
                    if not item.is_file():
                        continue
                    arcname = ("client/" + item.relative_to(self.client_dir).as_posix())
                    archive.add(item, arcname=arcname)
        return buffer.getvalue()

    def import_wireguard_client_profiles_archive(self, data: bytes) -> None:
        self._replace_client_profile_dirs(
            data,
            WIREGUARD_CLIENT_PROFILE_DIRS,
            what="профилей WireGuard",
            missing_detail="Архив профилей WireGuard не содержит файлов client/wireguard или client/amneziawg",
        )

    def export_openvpn_client_profiles_archive(self) -> bytes:
        buffer = io.BytesIO()
        root = self.client_dir / OPENVPN_CLIENT_PROFILE_DIR
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            if root.is_dir():
                for item in sorted(root.rglob("*")):
                    if not item.is_file():
                        continue
                    arcname = "client/" + item.relative_to(self.client_dir).as_posix()
                    archive.add(item, arcname=arcname)
        return buffer.getvalue()

    def import_openvpn_client_profiles_archive(self, data: bytes) -> None:
        self._replace_client_profile_dirs(
            data,
            (OPENVPN_CLIENT_PROFILE_DIR,),
            what="профилей OpenVPN",
            missing_detail="Архив профилей OpenVPN не содержит файлов client/openvpn",
        )

    def _replace_client_profile_dirs(
        self, data: bytes, subdirs: tuple[str, ...], *, what: str, missing_detail: str
    ) -> None:
        prefixes = tuple(f"client/{sub}" for sub in subdirs)
        staging = _extract_to_staging(
            data,
            self.client_dir,
            lambda name: name in prefixes or name.startswith(tuple(f"{prefix}/" for prefix in prefixes)),
            what,
        )
        try:
            extracted = staging / "client"
            has_profile_files = any(
                path.is_file() for sub in subdirs for path in (extracted / sub).rglob("*")
            )
            # An archive with no file members at all is the valid "zero profiles" export
            # (last client deleted): clear the target dirs. An archive carrying only
            # unrelated members is still rejected so a wrong upload cannot wipe profiles.
            if not has_profile_files and _archive_has_any_file(data):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=missing_detail)
            with stashed([self.client_dir / sub for sub in subdirs]):
                for sub in subdirs:
                    if (extracted / sub).is_dir():
                        _install_staged(extracted / sub, self.client_dir / sub)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    _CONFIG_FILES = (frozenset(EDITABLE_FILES.values()) - frozenset(KRESD_CUSTOM_UNITS)) | {"banned_clients"}

    def _config_file_path(self, filename: str) -> Path | None:
        if filename in KRESD_CUSTOM_UNITS:
            return self.knot_resolver_dir / filename
        if filename in self._CONFIG_FILES:
            return self.config_dir / filename
        return None

    def read_config_file(self, filename: str) -> str:
        path = self._config_file_path(filename)
        if path is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимый конфигурационный файл")
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def write_config_file(self, filename: str, content: str) -> None:
        path = self._config_file_path(filename)
        if path is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Файл недоступен для записи")
        if filename in KRESD_CUSTOM_UNITS:
            self._write_kresd_custom(path, content)
            return
        # Resolved: replacing a symlink would leave its target stale.
        write_list_text(path.resolve(), content)

    def _write_kresd_custom(self, path: Path, content: str) -> None:
        """Write custom.lua / custom2.lua / custom3.lua and restart its kresd; restore the old file if kresd fails."""
        previous = path.read_text(encoding="utf-8", errors="replace") if path.exists() else None
        if previous == content:
            return
        unit = KRESD_CUSTOM_UNITS[path.name]
        path.write_text(content, encoding="utf-8")
        error = self._restart_kresd(unit)
        if error is None:
            return
        # kresd.conf dofile()s this path unconditionally: an empty file keeps kresd bootable.
        path.write_text(previous or "", encoding="utf-8")
        rollback_error = self._restart_kresd(unit)
        detail = f"{unit} не запустился с новым {path.name}, прежний файл восстановлен. Ошибка: {error}"
        if rollback_error:
            detail += f". После отката {unit} тоже не запустился: {rollback_error}"
        if unit == "kresd@3":
            detail += ". Proxy DNS (третий резолвер kresd@3) есть только в AntiZapret-VPN с 19.10.2026 — обновите AntiZapret на узле"
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)

    @staticmethod
    def _restart_kresd(unit: str) -> str | None:
        """Restart a kresd instance; return an error text when it did not come back up."""
        try:
            result = subprocess.run(
                ["systemctl", "restart", unit],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return str(exc)
        if result.returncode == 0:
            return None
        error = ((result.stdout or "") + (result.stderr or "")).strip() or f"exit {result.returncode}"
        try:
            journal = subprocess.run(
                ["journalctl", "-u", unit, "-n", "5", "--no-pager", "-o", "cat"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return error
        tail = (journal.stdout or "").strip()
        return f"{error}\n{tail}" if tail else error

    def _kresd_conf_path(self) -> Path:
        return self.knot_resolver_dir / "kresd.conf"

    def get_dns_servers(self) -> dict[str, Any]:
        """Выбор DNS-резолверов: kresd.conf — что применено, setup — что выбрано в установщике."""
        from app.services.antizapret_settings import read_setup_env_value
        from app.services.kresd_dns_choice import (
            VPN_DNS_OPTIONS,
            allowed_antizapret_dns,
            allowed_dns_hint,
            antizapret_dns_options,
            custom_dns_state,
            dns_revision,
            read_dns_choice,
            vpn_option_for_choice,
            with_dns_choice,
        )

        conf_path = self._kresd_conf_path()
        content = conf_path.read_text(encoding="utf-8", errors="replace") if conf_path.is_file() else ""
        applied = read_dns_choice(content)
        options = antizapret_dns_options(content)
        allowed = allowed_antizapret_dns(content)
        warnings: list[str] = []
        if applied is not None:
            antizapret, vpn = applied[0], vpn_option_for_choice(applied[0], applied[1])
        else:
            antizapret, vpn = 1, 2

        setup_path = self.base_path / "setup"
        raw_antizapret = read_setup_env_value(setup_path, "ANTIZAPRET_DNS", "")
        raw_vpn = read_setup_env_value(setup_path, "VPN_DNS", "")
        if raw_antizapret.isdigit() and raw_vpn.isdigit() and int(raw_vpn) in (1, 2):
            if int(raw_antizapret) in allowed:
                antizapret, vpn = int(raw_antizapret), int(raw_vpn)
                if applied is not None and with_dns_choice(content, antizapret=antizapret, vpn=vpn) != content:
                    warnings.append(
                        "В setup выбрано другое значение, чем применяет резолвер — нажмите «Применить», чтобы совпало"
                    )
            elif applied is not None:
                warnings.append(
                    f"В setup ANTIZAPRET_DNS={raw_antizapret}, но установленный AntiZapret-VPN "
                    f"поддерживает {allowed_dns_hint(allowed)} — выберите DNS заново"
                )

        extra = custom_dns_state(content)
        inherited = extra.pop("inherited")
        custom = extra["custom"]
        setup = setup_path.read_text(encoding="utf-8") if setup_path.is_file() else ""
        setup_date = read_setup_env_value(setup_path, "SETUP_DATE", "")
        # Older bases may omit SETUP_DATE. Do not treat edits to setup or kresd.conf alone
        # as a reinstall: only a replaced installation script is a second independent signal.
        client = self.base_path / "client.sh"
        if not setup_date and client.is_file():
            info = client.stat()
            setup_date = f"client:{info.st_ino}:{info.st_mtime_ns}"
        return {
            **extra,
            "setup_date": setup_date,
            "dns_revision": dns_revision(content, setup),
            "stock_dns": "-- AdminPanelAZ:" not in content and extra["custom_supported"],
            "supported": applied is not None,
            "antizapret": "custom" if "antizapret" in custom else str(antizapret),
            "vpn": "custom" if "vpn" in custom else "1" if inherited else str(vpn),
            "applied_antizapret": "custom" if "antizapret" in custom else None if applied is None else str(applied[0]),
            "applied_vpn_dns": (
                "custom" if "vpn" in custom or inherited else None if applied is None else str(applied[1])
            ),
            "antizapret_options": [{"value": value, "label": label} for value, label in options],
            "vpn_options": [{"value": value, "label": label} for value, label in VPN_DNS_OPTIONS],
            "warnings": warnings,
        }

    def apply_dns_servers(
        self, *, antizapret: int | str, vpn: int | str, custom: dict[str, list[str]] | None = None,
        expected_revision: str | None = None,
    ) -> dict[str, Any]:
        """Пропатчить kresd.conf, перезапустить резолверы и записать выбор в setup."""
        from app.services.antizapret_settings import setup_file_lock

        with setup_file_lock(self.base_path / "setup"):
            return self._apply_dns_locked(antizapret, vpn, custom, expected_revision)

    def _apply_dns_locked(self, antizapret, vpn, custom, expected_revision) -> dict[str, Any]:
        from app.services.antizapret_settings import read_setup_env_value
        from app.services.atomic_file import atomic_write_text
        from app.services.kresd_dns_choice import (
            KresdDnsChoiceError,
            ResolverChoice,
            custom_dns_state,
            dns_revision,
            probe_resolver,
            read_dns_choice,
            replace_kresd,
            with_custom_dns,
            with_dns_choice,
            with_setup_dns_keys,
        )

        conf_path = self._kresd_conf_path()
        if not conf_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="На узле нет /etc/knot-resolver/kresd.conf — Knot Resolver не установлен",
            )
        previous = conf_path.read_text(encoding="utf-8")
        setup_path = self.base_path / "setup"
        setup = setup_path.read_text(encoding="utf-8") if setup_path.is_file() else ""
        if expected_revision and dns_revision(previous, setup) != expected_revision:
            raise HTTPException(status_code=409, detail="После проверки файлы DNS изменились. Обновите страницу.")
        try:
            choice = ResolverChoice(antizapret=antizapret, vpn=vpn, custom=custom)
            # setup.sh only understands numeric presets. VPN_DNS=1 keeps DNS directed to kresd@2.
            antizapret = 2 if choice.antizapret == "custom" else choice.antizapret
            vpn = 1 if choice.vpn == "custom" else choice.vpn
            updated = with_dns_choice(previous, antizapret=antizapret, vpn=vpn)
            updated = with_custom_dns(updated, choice.custom, vpn)
        except KresdDnsChoiceError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        before, after = read_dns_choice(previous), read_dns_choice(updated)
        restarted: list[str] = []
        warnings: list[str] = []
        units: list[str] = []

        def rollback(reason: str) -> None:
            replace_kresd(conf_path, previous)
            failed = [unit for unit in units if self._restart_kresd(unit)]
            detail = f"Прежний kresd.conf восстановлен. Ошибка: {reason}"
            if failed:
                detail += f". Не запустились после отката: {', '.join(failed)}"
            raise HTTPException(status_code=400, detail=detail)

        if updated != previous:
            units = ["kresd@1"]
            old_custom, new_custom = custom_dns_state(previous), custom_dns_state(updated)
            if (before is None or after is None or after[1] != before[1]
                    or old_custom["custom"].get("vpn") != new_custom["custom"].get("vpn")
                    or old_custom["inherited"] or new_custom["inherited"]):
                units.append("kresd@2")
            replace_kresd(conf_path, updated)
            error: str | None = None
            for unit in units:
                error = self._restart_kresd(unit)
                if error is None and choice.custom:
                    error = probe_resolver(unit)
                if error is not None:
                    rollback(f"{unit}: {error}")
                restarted.append(unit)

        vpn_option_before = read_setup_env_value(setup_path, "VPN_DNS", "")
        try:
            updated_setup = with_setup_dns_keys(setup_path.read_text(encoding="utf-8"), antizapret=antizapret, vpn=vpn)
            if updated_setup != setup:
                atomic_write_text(setup_path, updated_setup)
        except OSError as exc:
            if choice.custom:
                rollback(f"setup: {exc}")
            warnings.append(f"setup не обновлён ({exc}): следующий setup.sh спросит DNS заново")

        # up.sh строит DNAT/DoT-правила по VPN_DNS — их применяет перезапуск antizapret.
        if vpn_option_before != str(vpn):
            error = self._restart_antizapret()
            if error is None:
                restarted.append("antizapret")
            elif choice.custom:
                atomic_write_text(setup_path, setup)
                retry_error = self._restart_antizapret()
                rollback(f"antizapret: {error}" + (f"; откат: {retry_error}" if retry_error else ""))
            else:
                warnings.append(f"antizapret не перезапустился, правила DNAT/DoT могли остаться прежними: {error}")

        result = self.get_dns_servers()
        result["restarted"] = restarted
        result["warnings"] = [*result["warnings"], *warnings]
        return result

    def apply_client_subnets(
        self, *, alternative_client_ip: bool, alternative_fake_ip: bool
    ) -> dict[str, Any]:
        """Подсети клиентов в kresd.conf, fake-пул в proxy.py и services.env AZ-AWG2.

        Одна запись в setup их не меняет: kresd.conf пишет setup.sh, а fake-cidr живёт
        в default у proxy.py. При неудачном рестарте резолвера файл возвращается как был.
        """
        from app.services.kresd_subnets import (
            with_awg_services_env,
            with_client_subnets,
            with_fake_cidr,
        )

        warnings: list[str] = []
        restarted: list[str] = []
        changed = False
        units = ("kresd@1", "kresd@2", "kresd@3")
        conf_path = self.knot_resolver_dir / "kresd.conf"
        if conf_path.is_file():
            previous = conf_path.read_text(encoding="utf-8")
            updated = with_client_subnets(previous, alternative=alternative_client_ip)
            if updated != previous:
                changed = True
                conf_path.write_text(updated, encoding="utf-8")
                failed: str | None = None
                for unit in units:
                    failed = self._restart_kresd(unit)
                    if failed is not None:
                        lower = failed.lower()
                        if unit == "kresd@3" and any(
                            marker in lower
                            for marker in ("not found", "not loaded", "could not be found")
                        ):
                            warnings.append(
                                "kresd@3 отсутствует (Proxy DNS есть только в AntiZapret-VPN с 19.10.2026) — пропущен"
                            )
                            failed = None
                            continue
                        break
                    restarted.append(unit)
                if failed is not None:
                    conf_path.write_text(previous, encoding="utf-8")
                    for unit in units:
                        self._restart_kresd(unit)
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"kresd не запустился с новыми подсетями, прежний kresd.conf восстановлен. "
                            f"Ошибка: {failed}"
                        ),
                    )

        proxy_path = self.base_path / "proxy.py"
        if proxy_path.is_file():
            before = proxy_path.read_text(encoding="utf-8")
            after = with_fake_cidr(before, alternative=alternative_fake_ip)
            if after != before:
                changed = True
                proxy_path.write_text(after, encoding="utf-8")
                warnings.append(
                    "proxy.py: --fake-cidr обновлён под новый fake-пул. Обновление AntiZapret "
                    "скачивает proxy.py заново — после него сохраните настройки ещё раз "
                    "(или это повторит custom-up.sh)"
                )

        awg_env = Path("/etc/amnezia/amneziawg/services.env")
        if awg_env.is_file():
            before = awg_env.read_text(encoding="utf-8")
            after = with_awg_services_env(before, alternative=alternative_client_ip)
            if after != before:
                changed = True
                awg_env.write_text(after, encoding="utf-8")
                for iface in ("antizapret-awg", "vpn-awg"):
                    error = self._systemctl_restart(f"awg-quick@{iface}")
                    if error is None:
                        restarted.append(f"awg-quick@{iface}")
                    else:
                        warnings.append(f"awg-quick@{iface} не перезапустился: {error}")

        warnings.append(
            "Пересоберите профили клиентов («Пересоздать профили» / client.sh 7): в старых "
            ".ovpn и .conf остались прежние адреса, без пересборки они не подключатся"
        )
        warnings.append(
            "Если в /root/antizapret/custom-up.sh есть правила для 172.29/198.18 — поправьте их под новый режим"
        )
        warnings.append("В AZ-WARP после смены подсетей нажмите «Запустить resync»")
        return {"warnings": warnings, "restarted": restarted, "changed": changed}

    @staticmethod
    def _systemctl_restart(unit: str) -> str | None:
        try:
            result = subprocess.run(
                ["systemctl", "restart", unit],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return str(exc)
        if result.returncode == 0:
            return None
        return ((result.stdout or "") + (result.stderr or "")).strip() or f"exit {result.returncode}"

    @staticmethod
    def _restart_antizapret() -> str | None:
        """Restart the AntiZapret unit (re-applies up.sh rules); return an error text on failure."""
        try:
            result = subprocess.run(
                ["systemctl", "restart", "antizapret"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            return str(exc)
        if result.returncode == 0:
            return None
        return ((result.stdout or "") + (result.stderr or "")).strip() or f"exit {result.returncode}"

    def restart_service(self, service_name: str) -> str:
        allowed = {
            "antizapret",
            "openvpn-server@antizapret-udp",
            "openvpn-server@antizapret-tcp",
            "openvpn-server@vpn-udp",
            "openvpn-server@vpn-tcp",
            "wg-quick@antizapret",
            "wg-quick@vpn",
        }
        if service_name not in allowed:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Недопустимое имя службы")
        try:
            result = subprocess.run(
                ["systemctl", "restart", service_name],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="Таймаут перезапуска службы") from exc
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode != 0:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=output.strip() or "Ошибка перезапуска")
        return output.strip() or "ok"

    def reboot(self) -> str:
        try:
            result = subprocess.run(
                ["systemctl", "reboot", "--no-wall"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Таймаут команды reboot",
            ) from exc
        output = ((result.stdout or "") + (result.stderr or "")).strip()
        if result.returncode != 0:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=output or "Ошибка reboot",
            )
        return output or "reboot issued"

    def list_openvpn_server_confs(self) -> list[str]:
        from app.services.openvpn_multihome import OPENVPN_SERVER_CONF_NAMES

        server_dir = Path("/etc/openvpn/server")
        if not server_dir.is_dir():
            return []
        return [name for name in OPENVPN_SERVER_CONF_NAMES if (server_dir / name).is_file()]

    def _openvpn_server_conf_path(self, filename: str) -> Path:
        from app.services.openvpn_multihome import OPENVPN_SERVER_CONF_NAMES

        name = (filename or "").strip()
        if name not in OPENVPN_SERVER_CONF_NAMES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Недопустимый OpenVPN server conf: {filename}",
            )
        return Path("/etc/openvpn/server") / name

    def read_openvpn_server_conf(self, filename: str) -> str:
        path = self._openvpn_server_conf_path(filename)
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def write_openvpn_server_conf(self, filename: str, content: str) -> None:
        path = self._openvpn_server_conf_path(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content or "", encoding="utf-8")

    def get_openvpn_multihome_status(self) -> dict:
        from app.services.openvpn_multihome import conf_has_bare_multihome

        confs = self.list_openvpn_server_confs()
        present: list[str] = []
        missing: list[str] = []
        for name in confs:
            content = self.read_openvpn_server_conf(name)
            if conf_has_bare_multihome(content):
                present.append(name)
            else:
                missing.append(name)
        on_disk = bool(confs) and not missing
        return {
            "on_disk": on_disk,
            "confs": confs,
            "present": present,
            "missing": missing,
        }

    @staticmethod
    def _unit_enabled(unit: str) -> bool | None:
        try:
            result = subprocess.run(
                ["systemctl", "is-enabled", unit],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            return None
        state = (result.stdout or "").strip()
        return state == "enabled" if state else None

    @staticmethod
    def _toggle_state(values: dict[str, bool | None]) -> str:
        known = {value for value in values.values() if value is not None}
        if not known:
            return "unknown"
        if len(known) > 1:
            return "mixed"
        return "on" if known.pop() else "off"

    @staticmethod
    def _int_state(values: dict[str, int | None]) -> int | str | None:
        known = {value for value in values.values() if value is not None}
        if not known:
            return None
        if len(known) > 1:
            return "mixed"
        return known.pop()

    @staticmethod
    def _openvpn_binary_state() -> dict[str, Any]:
        """Патч антицензуры ставится в /usr/local: показываем, что реально запускает служба."""
        unit_exec: str | None = None
        try:
            show = subprocess.run(
                ["systemctl", "show", "-p", "ExecStart", "openvpn-server@antizapret-udp"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            show = None
        if show is not None and show.returncode == 0:
            match = re.search(r"path=(\S+?)\s*;", show.stdout or "")
            unit_exec = match.group(1) if match else None
        return {
            "custom_binary": Path("/usr/local/sbin/openvpn").is_file(),
            "unit_exec": unit_exec,
            "in_use": bool(unit_exec and unit_exec.startswith("/usr/local/")),
        }

    def get_openvpn_tuning(self) -> dict[str, Any]:
        """Состояние того, что setup.sh настраивает в server conf: duplicate-cn, логи, MTU, DCO, патч."""
        from app.services.openvpn_install import read_install
        from app.services.openvpn_tuning import (
            dco_mode,
            duplicate_cn_enabled,
            logs_enabled,
            tun_mtu,
            wireguard_mtu,
        )

        confs = {name: self.read_openvpn_server_conf(name) for name in self.list_openvpn_server_confs()}
        dco_values = {name: dco_mode(text) for name, text in confs.items()}
        dco_set = set(dco_values.values())
        if dco_set == {"on"}:
            dco_state = "on"
        elif dco_set == {"off"}:
            dco_state = "off"
        elif not dco_set:
            dco_state = "unknown"
        else:
            dco_state = "mixed"

        wg_mtus: dict[str, int | None] = {}
        for path in self._wireguard_mtu_paths():
            if path.is_file():
                wg_mtus[path.name] = wireguard_mtu(path.read_text(encoding="utf-8", errors="replace"))

        patch = self._openvpn_binary_state()
        duplicate_state = self._toggle_state({name: duplicate_cn_enabled(text) for name, text in confs.items()})
        logs_state = self._toggle_state({name: logs_enabled(text) for name, text in confs.items()})

        warnings: list[str] = []
        if duplicate_state == "mixed":
            warnings.append("duplicate-cn включён не во всех конфигах — нажмите «Применить», чтобы выровнять")
        if logs_state == "mixed":
            warnings.append("подробные логи включены не во всех конфигах — нажмите «Применить», чтобы выровнять")
        if patch["custom_binary"] and not patch["in_use"]:
            warnings.append(
                "Патч OpenVPN собран в /usr/local/sbin/openvpn, но служба запускает "
                f"{patch['unit_exec'] or 'системный бинарник'} — патч не действует"
            )

        return {
            "openvpn_install": read_install(),
            "duplicate_cn": duplicate_state,
            "logs": logs_state,
            "mtu_openvpn": self._int_state({name: tun_mtu(text) for name, text in confs.items()}),
            "mtu_wireguard": self._int_state(wg_mtus),
            "dco": dco_state,
            "patch": patch,
            "protocols": [{"unit": unit, "enabled": self._unit_enabled(unit)} for unit in OPENVPN_PROTOCOL_UNITS],
            "update_timer": self._unit_enabled("antizapret-update.timer"),
            "confs": sorted(confs),
            "warnings": warnings,
        }

    def _apply_conf_patch(
        self,
        *,
        patches: dict[str, tuple[str, str]],
        wg_patches: dict[Path, tuple[str, str]],
        units: list[str],
    ) -> list[str]:
        """Записать конфиги, перезапустить юниты; при провале вернуть файлы и рестартовать обратно."""
        for name, (_old, new) in patches.items():
            self.write_openvpn_server_conf(name, new)
        for path, (_old, new) in wg_patches.items():
            path.write_text(new, encoding="utf-8")
        restarted: list[str] = []
        try:
            for unit in units:
                self.restart_service(unit)
                restarted.append(unit)
        except HTTPException as exc:
            for name, (old, _new) in patches.items():
                self.write_openvpn_server_conf(name, old)
            for path, (old, _new) in wg_patches.items():
                path.write_text(old, encoding="utf-8")
            rollback_errors: list[str] = []
            # Упавшая служба тоже: с прежним конфигом она должна подняться.
            for unit in units[: len(restarted) + 1]:
                try:
                    self.restart_service(unit)
                except HTTPException as rollback_exc:
                    logger.error(
                        "openvpn tuning: rollback restart failed for %s: %s", unit, rollback_exc.detail
                    )
                    rollback_errors.append(f"{unit}: {rollback_exc.detail}")
            failed = units[len(restarted)] if len(restarted) < len(units) else "openvpn"
            detail = f"{failed} не перезапустился, прежние конфиги восстановлены. Ошибка: {exc.detail}"
            if rollback_errors:
                detail += ". После отката службы не поднялись: " + "; ".join(rollback_errors)
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail) from exc
        return restarted

    def _restart_units_for(self, conf_names: list[str]) -> list[str]:
        """Юниты, которые нужно перезапустить после правки этих server conf (только включённые)."""
        return [
            OPENVPN_TUNING_UNITS[name]
            for name in conf_names
            if self._unit_enabled(OPENVPN_TUNING_UNITS[name]) is True
        ]

    def apply_openvpn_tuning(self, *, duplicate: bool, logs: bool) -> dict[str, Any]:
        """Патч duplicate-cn и логов в server conf + рестарт включённых юнитов, с откатом."""
        from app.services.openvpn_tuning import OpenVpnTuningError, with_duplicate_cn, with_logs

        patches: dict[str, tuple[str, str]] = {}
        try:
            for name in self.list_openvpn_server_confs():
                content = self.read_openvpn_server_conf(name)
                new_content = with_logs(with_duplicate_cn(content, duplicate), logs)
                if new_content != content:
                    patches[name] = (content, new_content)
        except OpenVpnTuningError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        if not patches:
            return self.get_openvpn_tuning()

        restarted = self._apply_conf_patch(
            patches=patches, wg_patches={}, units=self._restart_units_for(list(patches))
        )
        result = self.get_openvpn_tuning()
        result["restarted"] = restarted
        return result

    def apply_mtu(self, *, openvpn_mtu: int | None = None, wireguard_mtu: int | None = None) -> dict[str, Any]:
        """MTU отдельно для OpenVPN (`tun-mtu`) и WireGuard (шаблоны + живые server conf)."""
        from app.services.openvpn_tuning import OpenVpnTuningError, validate_mtu, with_tun_mtu, with_wireguard_mtu
        from app.services.openvpn_tuning import wireguard_mtu as read_wireguard_mtu

        if openvpn_mtu is None and wireguard_mtu is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Укажите MTU OpenVPN и/или MTU WireGuard",
            )
        try:
            ovpn_value = validate_mtu(openvpn_mtu) if openvpn_mtu is not None else None
            wg_value = validate_mtu(wireguard_mtu) if wireguard_mtu is not None else None
        except OpenVpnTuningError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        patches: dict[str, tuple[str, str]] = {}
        wg_patches: dict[Path, tuple[str, str]] = {}
        try:
            if ovpn_value is not None:
                for name in self.list_openvpn_server_confs():
                    content = self.read_openvpn_server_conf(name)
                    new_content = with_tun_mtu(content, ovpn_value)
                    if new_content != content:
                        patches[name] = (content, new_content)
            if wg_value is not None:
                for path in self._wireguard_mtu_paths():
                    if not path.is_file():
                        continue
                    content = path.read_text(encoding="utf-8", errors="replace")
                    if read_wireguard_mtu(content) is None:
                        continue  # клиентские шаблоны MTU не содержат
                    new_content = with_wireguard_mtu(content, wg_value)
                    if new_content != content:
                        wg_patches[path] = (content, new_content)
        except OpenVpnTuningError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

        if not patches and not wg_patches:
            return self.get_openvpn_tuning()

        units = self._restart_units_for(list(patches))
        if wg_patches:
            units.extend(unit for unit in ("wg-quick@antizapret", "wg-quick@vpn") if self._unit_enabled(unit) is True)
        restarted = self._apply_conf_patch(patches=patches, wg_patches=wg_patches, units=units)
        result = self.get_openvpn_tuning()
        result["restarted"] = restarted
        return result

    @staticmethod
    def _wireguard_mtu_paths() -> list[Path]:
        """Живые server conf и шаблоны: client.sh рендерит живые из шаблонов, править нужно оба."""
        paths = [WIREGUARD_SERVER_CONFIG_DIR / name for name in ("antizapret.conf", "vpn.conf")]
        if WIREGUARD_TEMPLATES_DIR.is_dir():
            paths += sorted(WIREGUARD_TEMPLATES_DIR.glob("*.conf"))
        return paths

    def apply_dco(self, enabled: bool) -> dict[str, Any]:
        """Включить/выключить DCO так же, как openvpn-dco.sh: data-ciphers + disable-dco."""
        from app.services.openvpn_tuning import with_dco

        patches: dict[str, tuple[str, str]] = {}
        for name in self.list_openvpn_server_confs():
            content = self.read_openvpn_server_conf(name)
            new_content = with_dco(content, enabled)
            if new_content != content:
                patches[name] = (content, new_content)
        if not patches:
            return self.get_openvpn_tuning()

        restarted = self._apply_conf_patch(
            patches=patches, wg_patches={}, units=self._restart_units_for(list(patches))
        )
        result = self.get_openvpn_tuning()
        result["restarted"] = restarted
        return result

    def apply_protocols(self, targets: dict[str, bool]) -> dict[str, Any]:
        """Включить/выключить протоколы узла (systemctl enable/disable --now)."""
        applied: list[dict[str, Any]] = []
        warnings: list[str] = []
        for unit, enable in targets.items():
            if unit not in OPENVPN_PROTOCOL_UNITS:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Недопустимая служба: {unit}")
            args = ["systemctl", "enable", "--now", unit] if enable else ["systemctl", "disable", "--now", unit]
            try:
                completed = subprocess.run(args, capture_output=True, text=True, timeout=120, check=False)
            except (subprocess.TimeoutExpired, OSError) as exc:
                applied.append({"unit": unit, "enabled": enable, "ok": False, "error": str(exc)})
                warnings.append(f"{unit}: {exc}")
                continue
            output = ((completed.stdout or "") + (completed.stderr or "")).strip()
            ok = completed.returncode == 0
            error = None if ok else (output or f"exit {completed.returncode}")
            applied.append({"unit": unit, "enabled": enable, "ok": ok, "error": error})
            if error:
                warnings.append(f"{unit}: {error}")

        state = self.get_openvpn_tuning()
        state["applied"] = applied
        state["warnings"] = [*(state.get("warnings") or []), *warnings]

        # Мониторинг и авто-перезапуск читают протоколы из setup, а не из systemd:
        # выключенный протокол иначе считался бы упавшим, включённый — отсутствующим.
        from app.services.antizapret_settings import write_protocol_enable_flags

        groups = {
            "OPENVPN_UDP_ENABLE": ("openvpn-server@antizapret-udp", "openvpn-server@vpn-udp"),
            "OPENVPN_TCP_ENABLE": ("openvpn-server@antizapret-tcp", "openvpn-server@vpn-tcp"),
            "WIREGUARD_ENABLE": ("wg-quick@antizapret", "wg-quick@vpn"),
        }
        flags: dict[str, str] = {}
        for env_name, units in groups.items():
            states = [self._unit_enabled(unit) for unit in units]
            if any(value is True for value in states):
                flags[env_name] = "y"
            elif all(value is False for value in states):
                flags[env_name] = "n"
        try:
            write_protocol_enable_flags(self.base_path / "setup", flags)
        except OSError as exc:
            state["warnings"].append(f"setup: не удалось сохранить флаги протоколов: {exc}")
        return state

    def apply_openvpn_patch(self, algorithm: int) -> dict[str, Any]:
        """Патч антицензуры OpenVPN: /root/antizapret/patch-openvpn.sh 1|2|3|4 (сборка из исходников)."""
        if algorithm not in (1, 2, 3, 4):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Вариант патча: 1 — не устанавливать, 2 — Random, 3 — Strong, 4 — Error-Free",
            )
        script = self.base_path / "patch-openvpn.sh"
        if not script.is_file():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="patch-openvpn.sh не найден на узле — обновите AntiZapret-VPN",
            )
        try:
            completed = subprocess.run(
                ["bash", str(script), str(algorithm)],
                capture_output=True,
                text=True,
                timeout=1800,
                check=False,
                cwd=str(self.base_path),
            )
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="Патч OpenVPN не завершился за 30 минут — проверьте журнал на узле",
            ) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Не удалось запустить patch-openvpn.sh: {exc}",
            ) from exc

        output = ((completed.stdout or "") + (completed.stderr or "")).strip()
        if completed.returncode != 0:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=output[-2000:] or f"patch-openvpn.sh: exit {completed.returncode}",
            )
        state = self.get_openvpn_tuning()
        state["patch_output"] = output[-2000:]
        return state

    def ensure_openvpn_multihome(self, enabled: bool, *, restart_if_unchanged: bool = True) -> dict:
        """Patch OpenVPN server confs, then restart setup-enabled active units.

        ``restart_if_unchanged=False`` skips the restart when no conf was patched:
        after a plain doall the confs are untouched and a restart would only drop
        every connected OpenVPN client.
        """
        from app.services.antizapret_settings import read_protocol_enable_flags
        from app.services.node_sync.openvpn_restart import restart_all_openvpn_servers
        from app.services.openvpn_multihome import apply_multihome_to_conf

        enabled = bool(enabled)
        confs = self.list_openvpn_server_confs()
        patched: list[str] = []
        unchanged: list[str] = []
        for name in confs:
            raw = self.read_openvpn_server_conf(name)
            new = apply_multihome_to_conf(raw, enabled)
            if new != raw:
                self.write_openvpn_server_conf(name, new)
                patched.append(name)
            else:
                unchanged.append(name)

        restart_result: dict | None = None
        if patched or restart_if_unchanged:
            protocol_flags = read_protocol_enable_flags(self.base_path / "setup")

            # LocalAdapter duck-types restart_service / get_service_status /
            # get_antizapret_settings for restart_all_openvpn_servers.
            class _RestartProxy:
                def __init__(self, service: "AntiZapretService"):
                    self._service = service

                def get_service_status(self):
                    return self._service.get_service_status()

                def restart_service(self, service_name: str) -> str:
                    return self._service.restart_service(service_name)

                def get_antizapret_settings(self) -> dict[str, str]:
                    return dict(protocol_flags)

            restart_result = restart_all_openvpn_servers(
                _RestartProxy(self),
                protocol_flags=protocol_flags,
            )
        status = self.get_openvpn_multihome_status()
        return {
            "success": bool((restart_result or {}).get("success", True)),
            "enabled": enabled,
            "patched": patched,
            "unchanged": unchanged,
            "restart": restart_result,
            "on_disk": status.get("on_disk"),
            "confs": status.get("confs") or confs,
            "present": status.get("present") or [],
            "missing": status.get("missing") or [],
        }

    def apply_config_changes(self, *, ips_only: bool = False) -> str:
        """Run doall.sh; ``ips_only`` skips the hosts download that CIDR-only routes never read."""
        doall = self.base_path / "doall.sh"
        if not doall.exists():
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="doall.sh не найден")
        args = [str(doall), "ips"] if ips_only else [str(doall)]
        timeout = apply_timeout_seconds()
        # Own session: on timeout the whole tree (update.sh, parse.sh, curl, ipset) must die,
        # otherwise it keeps rewriting config/ and result/ after the panel reported 504.
        proc = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.base_path),
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            _kill_process_group(proc)
            try:
                proc.communicate(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                logger.warning("doall.sh: outputs were not closed after SIGKILL (pid %s)", proc.pid)
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail=(
                    f"Таймаут обновления списков ({timeout} с): операция прервана, "
                    "процессы doall.sh остановлены"
                ),
            ) from exc
        output = (stdout or "") + (stderr or "")
        if proc.returncode != 0:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=output.strip())
        return output.strip()

    def get_server_ip(self) -> str | None:
        try:
            result = subprocess.run(
                ["bash", "-c", "ip route get 1.2.3.4 2>/dev/null | grep -oP 'src \\K\\S+'"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            ip = result.stdout.strip()
            return ip or None
        except (subprocess.TimeoutExpired, OSError):
            return None

    def get_antizapret_version(self) -> str | None:
        version_file = self.base_path / "VERSION"
        if version_file.is_file():
            version = version_file.read_text(encoding="utf-8", errors="replace").strip()
            if version:
                return version
        try:
            result = subprocess.run(
                ["git", "-C", str(self.base_path), "describe", "--tags", "--always"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if result.returncode == 0:
                version = result.stdout.strip()
                if version:
                    return version
        except (subprocess.TimeoutExpired, OSError):
            pass
        return None

    def get_service_status(self) -> list[MonitoringService]:
        from app.services.antizapret_settings import (
            is_vpn_monitor_service_expected,
            read_protocol_enable_flags,
        )

        services = [
            "openvpn-server@antizapret-udp",
            "openvpn-server@antizapret-tcp",
            "openvpn-server@vpn-udp",
            "openvpn-server@vpn-tcp",
            "wg-quick@antizapret",
            "wg-quick@vpn",
        ]
        # Skip units disabled in setup (e.g. OPENVPN_TCP_ENABLE=n) so NOC
        # incidents / health score do not treat intentional stop as failure.
        enable_flags = read_protocol_enable_flags(self.base_path / "setup")
        expected = [svc for svc in services if is_vpn_monitor_service_expected(svc, enable_flags)]
        if not expected:
            return []

        states: list[str]
        try:
            result = subprocess.run(
                ["systemctl", "is-active", *expected],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            states = [line.strip() or "unknown" for line in result.stdout.splitlines()]
        except (subprocess.TimeoutExpired, OSError):
            states = ["unknown"] * len(expected)

        # Pad / trim so a partial systemctl response cannot desync names vs states.
        if len(states) < len(expected):
            states.extend(["unknown"] * (len(expected) - len(states)))
        elif len(states) > len(expected):
            states = states[: len(expected)]

        return [
            MonitoringService(
                name=svc,
                status=state,
                active=state == "active",
                description="Служба VPN" if "openvpn" in svc or "wg" in svc else None,
            )
            for svc, state in zip(expected, states)
        ]

    def parse_openvpn_status(self) -> tuple[list[OpenVpnClient], str]:
        clients, data_source = openvpn_management_service.collect_clients(self.openvpn_logs)
        return clients, data_source


    def parse_wireguard_status(self) -> list[WireGuardPeer]:
        peers: list[WireGuardPeer] = []
        try:
            result = subprocess.run(["wg", "show", "all", "dump"], capture_output=True, text=True, timeout=10, check=False)
        except (subprocess.TimeoutExpired, OSError):
            return peers
        if result.returncode != 0:
            return peers

        wg_clients = self._load_wg_client_map()
        for line in result.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) < 9:
                continue
            interface, public_key, _psk, endpoint, allowed_ips, latest_handshake, rx, tx = parts[:8]
            client_name = wg_clients.get(public_key)
            handshake = None
            if latest_handshake and latest_handshake != "0":
                try:
                    handshake = datetime.utcfromtimestamp(int(latest_handshake)).isoformat()
                except ValueError:
                    handshake = latest_handshake
            peers.append(
                WireGuardPeer(
                    interface=interface,
                    public_key=public_key,
                    endpoint=endpoint or None,
                    allowed_ips=allowed_ips or None,
                    latest_handshake=handshake,
                    transfer_rx=int(rx or 0),
                    transfer_tx=int(tx or 0),
                    client_name=client_name,
                )
            )
        return peers

    def _load_wg_client_map(self) -> dict[str, str]:
        conf_paths = [Path("/etc/wireguard/antizapret.conf"), Path("/etc/wireguard/vpn.conf")]
        signature = tuple(
            (str(conf), conf.stat().st_mtime_ns if conf.exists() else None)
            for conf in conf_paths
        )
        cached = getattr(self, "_wg_client_map_cache", None)
        if cached and cached.get("signature") == signature:
            return dict(cached.get("mapping") or {})

        mapping: dict[str, str] = {}
        for conf in conf_paths:
            if not conf.exists():
                continue
            current_client: str | None = None
            for line in conf.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("# Client ="):
                    current_client = line.split("=", 1)[1].strip()
                elif line.strip().startswith("PublicKey =") and current_client:
                    pub = line.split("=", 1)[1].strip()
                    mapping[pub] = current_client
        self._wg_client_map_cache = {"signature": signature, "mapping": mapping}
        return mapping


