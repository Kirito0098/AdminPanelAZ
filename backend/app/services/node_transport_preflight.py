"""Preflight checks before changing a remote node's transport."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Node
from app.schemas import NodeTransportUpdate
from app.services.crypto import encrypt_secret
from app.services.feature_guards import module_disabled_message
from app.services.feature_toggles import is_node_ssh_transport_enabled
from app.services.node_adapter import RemoteNodeAdapter
from app.services.node_manager import get_api_key_plain, validate_node_host
from app.services.node_mtls_certs import agent_cert_path_for_node
from app.services.node_transport import TRANSPORT_HTTP, TRANSPORT_MTLS, TRANSPORT_SSH, resolve_transport_id
from app.services.proxy_node_adapter import ProxyNodeAdapter
from app.services.ssh_tunnel_pool import (
    SshTunnelError,
    discover_ssh_host_key_text,
    get_ssh_tunnel_pool,
    normalize_ssh_host_key_fingerprint,
    ssh_host_key_fingerprint,
    stored_ssh_host_key_text,
)

NODE_KIND_PROXY = "proxy"


@dataclass(frozen=True)
class TransportPreflightResult:
    ok: bool
    current: str
    wanted: str
    message: str
    hint: str | None = None
    probe_status: str | None = None
    probe_error: str | None = None
    http_status: int = 400
    ssh_host_key_fingerprint: str | None = None
    requires_host_key_confirmation: bool = False
    requires_http_confirmation: bool = False
    # The agent already works the wanted way: only the panel record is out of date.
    agent_already_switched: bool = False


@dataclass(frozen=True)
class SshConnectionFields:
    """SSH settings resolved from the request with the same rules preflight and apply use."""

    ssh_host: str
    ssh_port: int
    ssh_username: str
    ssh_remote_agent_host: str
    ssh_remote_agent_port: int
    private_key_plain: str | None
    passphrase_plain: str | None


_URL_SCHEMES = ("http://", "https://", "ftp://", "file://")


def resolve_ssh_connection_fields(node: Node, body: NodeTransportUpdate) -> SshConnectionFields:
    """Single source of truth for SSH field validation — preflight promises what PATCH will do.

    No ssh_host -> node.host fallback: the agent address is not the SSH address, and apply
    has always required an explicit ssh_host.
    """
    updates = body.model_dump(exclude_unset=True)

    ssh_host = _normalize(body.ssh_host if "ssh_host" in updates else node.ssh_host)
    if not ssh_host:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ssh_host обязателен для SSH transport",
        )
    ssh_host = validate_node_host(ssh_host)

    ssh_username = _normalize(body.ssh_username if "ssh_username" in updates else node.ssh_username)
    if not ssh_username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ssh_username обязателен для SSH transport",
        )

    ssh_port = (body.ssh_port if "ssh_port" in updates else node.ssh_port) or 22

    remote_host = _normalize(
        body.ssh_remote_agent_host
        if "ssh_remote_agent_host" in updates
        else node.ssh_remote_agent_host
    ) or "127.0.0.1"
    if remote_host.lower().startswith(_URL_SCHEMES):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ssh_remote_agent_host укажите без схемы URL",
        )
    remote_port = (
        body.ssh_remote_agent_port
        if "ssh_remote_agent_port" in updates
        else node.ssh_remote_agent_port
    ) or node.port
    if remote_port <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ssh_remote_agent_port обязателен для SSH transport",
        )

    private_key_plain: str | None = None
    if "ssh_private_key" in updates:
        private_key_plain = _normalize(body.ssh_private_key)
        if not private_key_plain:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Для SSH transport нужен приватный ключ",
            )
    elif not _normalize(node.ssh_private_key_encrypted):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Для SSH transport сначала задайте приватный ключ",
        )

    passphrase_plain: str | None = None
    if "ssh_passphrase" in updates:
        passphrase_plain = _normalize(body.ssh_passphrase) or None

    return SshConnectionFields(
        ssh_host=ssh_host,
        ssh_port=ssh_port,
        ssh_username=ssh_username,
        ssh_remote_agent_host=remote_host,
        ssh_remote_agent_port=remote_port,
        private_key_plain=private_key_plain,
        passphrase_plain=passphrase_plain,
    )


def _node_kind(node: Node) -> str:
    return (node.node_kind or "vpn").strip().lower()


def _normalize(value: str | None) -> str:
    return (value or "").strip()


def _probe_direct(
    node: Node,
    *,
    api_key: str,
    mtls: bool,
) -> tuple[bool, str | None, str | None]:
    """Probe agent on public node.host:node.port (not via SSH)."""
    host = node.host.strip()
    port = node.port
    if not host or port <= 0:
        return False, "offline", "У узла не задан host/port"
    try:
        if _node_kind(node) == NODE_KIND_PROXY:
            adapter = ProxyNodeAdapter(
                host=host,
                port=port,
                api_key=api_key,
                mtls_enabled=mtls,
                node_id=getattr(node, "id", None),
            )
            try:
                adapter.health()
            finally:
                adapter.close()
        else:
            adapter = RemoteNodeAdapter(
                host=host,
                port=port,
                api_key=api_key,
                mtls_enabled=mtls,
                node_id=getattr(node, "id", None),
            )
            try:
                adapter.health_check()
            finally:
                adapter.close()
        return True, "online", None
    except HTTPException as exc:
        detail = exc.detail
        if isinstance(detail, dict):
            message = str(detail.get("message") or detail.get("detail") or detail)
        else:
            message = str(detail)
        return False, "offline", message
    except Exception as exc:  # noqa: BLE001 — probe must never raise to callers
        return False, "offline", str(exc)


def _build_ssh_probe_node(
    node: Node,
    body: NodeTransportUpdate,
    *,
    ssh_host_key_text: str | None = None,
) -> Any:
    settings = get_settings()
    fields = resolve_ssh_connection_fields(node, body)
    pin = stored_ssh_host_key_text(node) if ssh_host_key_text is None else ssh_host_key_text

    key_enc = (
        encrypt_secret(fields.private_key_plain, settings.secret_key)
        if fields.private_key_plain is not None
        else node.ssh_private_key_encrypted.strip()
    )
    phrase_enc = (
        encrypt_secret(fields.passphrase_plain, settings.secret_key)
        if fields.passphrase_plain is not None
        else node.ssh_passphrase_encrypted
    )

    # Negative id keeps preflight tunnels out of the live node session map.
    return SimpleNamespace(
        id=-abs(node.id),
        port=node.port,
        ssh_host=fields.ssh_host,
        ssh_port=fields.ssh_port,
        ssh_username=fields.ssh_username,
        ssh_private_key_encrypted=key_enc,
        ssh_passphrase_encrypted=phrase_enc,
        ssh_remote_agent_host=fields.ssh_remote_agent_host,
        ssh_remote_agent_port=fields.ssh_remote_agent_port,
        ssh_host_key=pin,
        node_metadata="{}",
    )


def _probe_via_ssh(
    node: Node,
    body: NodeTransportUpdate,
    *,
    api_key: str,
    probe_node: Any | None = None,
) -> tuple[bool, str | None, str | None]:
    pool = get_ssh_tunnel_pool()
    if probe_node is None:
        probe_node = _build_ssh_probe_node(node, body)
    try:
        ensured = pool.ensure(probe_node)
        local_port = ensured.local_port if hasattr(ensured, "local_port") else int(ensured)
        try:
            if _node_kind(node) == NODE_KIND_PROXY:
                adapter = ProxyNodeAdapter(
                    host="127.0.0.1",
                    port=local_port,
                    api_key=api_key,
                    mtls_enabled=False,
                )
                try:
                    adapter.health()
                finally:
                    adapter.close()
            else:
                adapter = RemoteNodeAdapter(
                    host="127.0.0.1",
                    port=local_port,
                    api_key=api_key,
                    mtls_enabled=False,
                )
                try:
                    adapter.health_check()
                finally:
                    adapter.close()
            return True, "online", None
        except HTTPException as exc:
            detail = exc.detail
            if isinstance(detail, dict):
                message = str(detail.get("message") or detail.get("detail") or detail)
            else:
                message = str(detail)
            return False, "offline", message
        except Exception as exc:  # noqa: BLE001
            return False, "offline", str(exc)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return False, "offline", str(exc)
    finally:
        try:
            pool.drop(int(probe_node.id))
        except Exception:  # noqa: BLE001 - probe cleanup must not mask the transport check result
            pass


def preflight_transport_switch(
    db: Session,
    node: Node,
    body: NodeTransportUpdate,
) -> TransportPreflightResult:
    if node.is_local:
        return TransportPreflightResult(
            ok=False,
            current=TRANSPORT_HTTP,
            wanted=_normalize(body.transport).lower(),
            message="Способ связи не применим к локальному узлу",
        )

    wanted = _normalize(body.transport).lower()
    if wanted not in (TRANSPORT_HTTP, TRANSPORT_MTLS, TRANSPORT_SSH):
        return TransportPreflightResult(
            ok=False,
            current=resolve_transport_id(node),
            wanted=wanted or "?",
            message=f"Неизвестный transport: {body.transport}",
        )

    current = resolve_transport_id(node)
    if current == wanted and wanted != TRANSPORT_SSH:
        return TransportPreflightResult(
            ok=True,
            current=current,
            wanted=wanted,
            message="Узел уже на этом способе связи",
        )

    if wanted == TRANSPORT_SSH and not is_node_ssh_transport_enabled(db):
        return TransportPreflightResult(
            ok=False,
            current=current,
            wanted=wanted,
            message=module_disabled_message("node_ssh_transport"),
            hint="Включите модуль «Связь с узлами по SSH» в Настройки → Разделы панели.",
            http_status=status.HTTP_403_FORBIDDEN,
        )

    if current == TRANSPORT_SSH and wanted == TRANSPORT_MTLS:
        return TransportPreflightResult(
            ok=False,
            current=current,
            wanted=wanted,
            message="Нельзя включить mTLS напрямую с SSH",
            hint="Сначала переключите на HTTP (публичный host:port), затем на HTTPS + mTLS.",
        )

    fields: SshConnectionFields | None = None
    if wanted == TRANSPORT_SSH:
        try:
            fields = resolve_ssh_connection_fields(node, body)
        except HTTPException as exc:
            return TransportPreflightResult(
                ok=False,
                current=current,
                wanted=wanted,
                message=str(exc.detail),
            )

    api_key = get_api_key_plain(node)
    if not api_key:
        return TransportPreflightResult(
            ok=False,
            current=current,
            wanted=wanted,
            message="API-ключ узла недоступен",
            hint="Задайте API-ключ узла и повторите проверку.",
        )

    # Proxy mTLS is flag-only — no live provision probe.
    if wanted == TRANSPORT_MTLS and _node_kind(node) == NODE_KIND_PROXY:
        return TransportPreflightResult(
            ok=True,
            current=current,
            wanted=wanted,
            message="Можно отметить mTLS для proxy_agent (сертификаты настраиваются вручную)",
        )

    if wanted == TRANSPORT_HTTP and current == TRANSPORT_MTLS:
        if _node_kind(node) == NODE_KIND_PROXY:
            return TransportPreflightResult(
                ok=True,
                current=current,
                wanted=wanted,
                message="Можно снять отметку mTLS с proxy_agent (сертификаты настраиваются вручную)",
            )
        ok, probe_status, probe_error = _probe_direct(node, api_key=api_key, mtls=True)
        if ok:
            return TransportPreflightResult(
                ok=True,
                current=current,
                wanted=wanted,
                message="Агент отвечает по HTTPS + mTLS — можно отключить mTLS и вернуть HTTP",
                probe_status=probe_status,
            )
        if not body.confirm_plain_http:
            # Even the probe sends the API key, so nothing goes over HTTP before the admin agrees.
            return TransportPreflightResult(
                ok=False,
                current=current,
                wanted=wanted,
                message="Агент не отвечает по HTTPS + mTLS",
                hint=(
                    "Если узел переустановлен или mTLS на нём выключен, можно вернуться на HTTP. "
                    "API-ключ узла уйдёт по сети без шифрования"
                ),
                probe_status=probe_status,
                probe_error=probe_error,
                requires_http_confirmation=True,
            )
        http_ok, http_status, http_error = _probe_direct(node, api_key=api_key, mtls=False)
        if http_ok:
            return TransportPreflightResult(
                ok=True,
                current=current,
                wanted=wanted,
                message="Агент уже отвечает по HTTP — в панели сменится только способ связи",
                probe_status=http_status,
                agent_already_switched=True,
            )
        return TransportPreflightResult(
            ok=False,
            current=current,
            wanted=wanted,
            message="Агент не отвечает ни по HTTPS + mTLS, ни по HTTP",
            hint=(
                "Проверьте, что служба adminpanelaz-node на узле запущена, порт открыт и API-ключ в карточке верный. "
                "Чтобы выключить mTLS на самом узле, поставьте NODE_AGENT_MTLS_ENABLED=false в backend/node_agent.env "
                "и перезапустите службу"
            ),
            probe_status=http_status,
            probe_error=http_error,
        )

    if wanted == TRANSPORT_HTTP:
        ok, probe_status, probe_error = _probe_direct(node, api_key=api_key, mtls=False)
        if ok:
            return TransportPreflightResult(
                ok=True,
                current=current,
                wanted=wanted,
                message="Агент отвечает по HTTP на публичном host:port — переключение возможно",
                probe_status=probe_status,
            )
        return TransportPreflightResult(
            ok=False,
            current=current,
            wanted=wanted,
            message="Агент не отвечает по HTTP на публичном host:port",
            hint=(
                "Убедитесь, что node agent слушает не только 127.0.0.1 и что firewall пропускает порт. "
                "Если агент ещё на mTLS — сначала переведите его на обычный HTTP."
            ),
            probe_status=probe_status,
            probe_error=probe_error,
        )

    if wanted == TRANSPORT_MTLS:
        ok, probe_status, probe_error = _probe_direct(node, api_key=api_key, mtls=False)
        if ok:
            return TransportPreflightResult(
                ok=True,
                current=current,
                wanted=wanted,
                message="Агент доступен по HTTP — можно выдавать mTLS-сертификаты",
                probe_status=probe_status,
            )
        if agent_cert_path_for_node(node.id).is_file() and _probe_direct(node, api_key=api_key, mtls=True)[0]:
            return TransportPreflightResult(
                ok=True,
                current=current,
                wanted=wanted,
                message="Агент уже отвечает по HTTPS + mTLS — в панели сменится только способ связи",
                probe_status="online",
                agent_already_switched=True,
            )
        return TransportPreflightResult(
            ok=False,
            current=current,
            wanted=wanted,
            message="Для включения mTLS агент должен быть доступен по HTTP",
            hint="Проверьте host:port и API-ключ. Provision идёт напрямую, не через SSH.",
            probe_status=probe_status,
            probe_error=probe_error,
        )

    assert fields is not None
    previous_host = _normalize(node.ssh_host)
    endpoint_changed = bool(previous_host) and (
        (previous_host, node.ssh_port) != (fields.ssh_host, fields.ssh_port)
    )
    stored_pin = stored_ssh_host_key_text(node)
    pin_usable = bool(stored_pin) and not endpoint_changed
    requested_fp = normalize_ssh_host_key_fingerprint(body.ssh_host_key_fingerprint)
    discovered_fp: str | None = None
    if pin_usable and not requested_fp:
        pin_text = stored_pin
    else:
        try:
            discovered_text = discover_ssh_host_key_text(fields.ssh_host, fields.ssh_port)
        except SshTunnelError as exc:
            return TransportPreflightResult(
                ok=False,
                current=current,
                wanted=wanted,
                message="Не удалось получить отпечаток SSH-сервера",
                hint="Проверьте ssh_host, ssh_port и доступность SSH на сервере.",
                probe_status="offline",
                probe_error=str(exc),
            )
        discovered_fp = ssh_host_key_fingerprint(discovered_text)
        if not discovered_fp:
            return TransportPreflightResult(
                ok=False,
                current=current,
                wanted=wanted,
                message="Не удалось вычислить отпечаток SSH-сервера",
                probe_status="offline",
            )
        if not requested_fp:
            return TransportPreflightResult(
                ok=False,
                current=current,
                wanted=wanted,
                message="Отпечаток SSH-сервера не подтверждён",
                hint=(
                    "Сверьте отпечаток с сервером (ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub) "
                    "и подтвердите его."
                ),
                probe_status="offline",
                ssh_host_key_fingerprint=discovered_fp,
                requires_host_key_confirmation=True,
            )
        if requested_fp != discovered_fp:
            return TransportPreflightResult(
                ok=False,
                current=current,
                wanted=wanted,
                message="Отпечаток SSH-сервера не совпадает",
                hint=(
                    "Проверьте отпечаток на сервере; если ключ сервера изменён, "
                    "подтвердите новый отпечаток."
                ),
                probe_status="offline",
                ssh_host_key_fingerprint=discovered_fp,
                requires_host_key_confirmation=True,
            )
        pin_text = discovered_text

    probe_node = _build_ssh_probe_node(node, body, ssh_host_key_text=pin_text)
    try:
        ok, probe_status, probe_error = _probe_via_ssh(
            node,
            body,
            api_key=api_key,
            probe_node=probe_node,
        )
    except HTTPException as exc:
        detail = str(exc.detail)
        return TransportPreflightResult(
            ok=False,
            current=current,
            wanted=wanted,
            message=detail,
            hint="Проверьте SSH-хост, пользователя и приватный ключ.",
        )
    if ok:
        return TransportPreflightResult(
            ok=True,
            current=current,
            wanted=wanted,
            message="SSH-туннель и HTTP к агенту на 127.0.0.1 работают — переключение возможно",
            probe_status=probe_status,
            ssh_host_key_fingerprint=discovered_fp or ssh_host_key_fingerprint(pin_text),
        )
    return TransportPreflightResult(
        ok=False,
        current=current,
        wanted=wanted,
        message="Не удалось достучаться до агента через SSH-туннель",
        hint=(
            "Проверьте SSH-доступ и что агент слушает HTTP на 127.0.0.1 (порт узла). "
            "Если агент на mTLS — сначала переведите его на обычный HTTP."
        ),
        probe_status=probe_status,
        probe_error=probe_error,
        ssh_host_key_fingerprint=discovered_fp or ssh_host_key_fingerprint(pin_text),
    )
