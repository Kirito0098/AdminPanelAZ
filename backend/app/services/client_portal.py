"""Permanent client portal links on a dedicated portal_domain host."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, NamedTuple
from urllib.parse import quote, urlencode, urlsplit

import httpx
from fastapi import HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AmneziaWg2AccessPolicy,
    AppSetting,
    ClientPortalToken,
    Node,
    NodeStatus,
    OpenVpnAccessPolicy,
    User,
    UserPortalToken,
    UserRole,
    UserTrafficSample,
    UserTrafficStatProtocol,
    VpnConfig,
    WgAccessPolicy,
)
from app.services.config_access import is_config_owner
from app.services.node_adapter import node_request_timeout_cap
from app.services.node_manager import get_active_node, get_adapter_for_node
from app.services.node_sync.groups import find_sync_group_containing_node
from app.services.openvpn_group import OPENVPN_PROTOCOL_ALL, WIREGUARD_PROTOCOL
from app.services.profile_delivery import load_node_remote_hosts, read_profile_files_for_delivery
from app.services.profile_download_name import build_profile_download_filename, enrich_profile_files, openvpn_transport
from app.services.profile_files import profile_files_batch_key
from app.services.portal_link_settings import get_portal_link_ttl_days, portal_link_expires_at
from app.services.ssh_tunnel_pool import SshTunnelError
from app.services.traffic.ha_aggregate import resolve_traffic_scope
from app.services.traffic.sample_query import created_at_not_indexed
from app.services.traffic_limit import (
    AMNEZIAWG2_PROTOCOL,
    TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED,
    get_traffic_limit_period_bounds,
    human_bytes,
    resolve_traffic_limit_state,
)
from app.services.vpn_profile_visibility import (
    feature_flags_from_service,
    get_default_visible_vpn_profiles,
    intersect_policy_with_features,
    profile_file_allowed,
    resolve_effective_visible_vpn_profiles,
)

logger = logging.getLogger(__name__)

# Один текст и код на все причины отказа: по ответу нельзя узнать, была ли такая ссылка.
PORTAL_LINK_NOT_FOUND = "Ссылка устарела или отозвана. Попросите у администратора новую."

# Same as the node health check: a hung node must not hold the portal for HTTP_TIMEOUT.
PORTAL_NODE_TIMEOUT_SECONDS = 10.0

_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*$"
)

PORTAL_RESTORE_HINT = (
    "Данные портала и ключи продления восстановлены из БД. "
    "Nginx/TLS портала не входят в архив — откройте Подписка и нажмите "
    "«Настроить под текущую публикацию»."
)
CLIENT_PORTAL_TOKEN_PREFIX = "c_"
USER_PORTAL_TOKEN_PREFIX = "u_"

# One answer for every unusable link: a holder must not learn whether a token
# exists, was revoked, expired or belongs to a disabled user.
PORTAL_LINK_INVALID_DETAIL = "Ссылка недействительна"


@dataclass(frozen=True)
class PortalTokenResolution:
    kind: Literal["client", "user"]
    client_row: ClientPortalToken | None = None
    user_row: UserPortalToken | None = None


def read_portal_domain_from_sqlite(db_path: Path | str) -> str:
    """Read ``portal_domain`` from a restored SQLite file (no SQLAlchemy session)."""
    path = Path(db_path)
    if not path.is_file():
        return ""
    try:
        conn = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
        try:
            row = conn.execute(
                "SELECT value FROM app_settings WHERE key = ? LIMIT 1",
                ("portal_domain",),
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return ""
    return (row[0] or "").strip() if row else ""


def sync_portal_domain_after_restore(*, db_path: Path | str, env_path: Path | str) -> dict:
    """Align ``PORTAL_DOMAIN`` in ``.env`` with restored DB; do not run nginx/certbot."""
    from app.services.env_file import EnvFileService

    raw_host = read_portal_domain_from_sqlite(db_path)
    try:
        host = normalize_portal_domain(raw_host) if raw_host else ""
    except ValueError:
        logger.warning("Restored portal_domain is invalid; clearing PORTAL_DOMAIN")
        host = ""
    env = EnvFileService(env_path)
    if not host:
        env.remove_env_key("PORTAL_DOMAIN")
        return {
            "portal_domain": None,
            "portal_reprovision_needed": False,
        }
    env.set_env_value("PORTAL_DOMAIN", host)
    return {
        "portal_domain": host,
        "portal_reprovision_needed": True,
        "portal_hint": PORTAL_RESTORE_HINT,
    }


def suggest_portal_domain(panel_domain: str | None) -> str:
    """Suggest a short portal host: portal.<apex> when panel is panel./admin./… subdomain."""
    host = (panel_domain or "").strip().lower()
    host = re.sub(r"^https?://", "", host)
    host = host.split("/")[0].split(":")[0].strip()
    if not host or not _HOSTNAME_RE.match(host):
        return ""
    if host.startswith("portal."):
        # panel host already uses portal. — use clients.<rest>
        rest = host[len("portal.") :]
        return f"clients.{rest}" if rest else ""
    labels = host.split(".")
    # panel.example.com → portal.example.com (sibling suggestion; nested portal.panel.* also valid)
    if len(labels) >= 3 and labels[0] in {"panel", "admin", "app", "ui", "cp", "manage"}:
        return "portal." + ".".join(labels[1:])
    return f"portal.{host}"


def assert_portal_domain_not_panel(portal_host: str, panel_domain: str | None) -> None:
    portal = (portal_host or "").strip().lower().split(":")[0]
    panel = (panel_domain or "").strip().lower().split(":")[0]
    if portal and panel and portal == panel:
        raise ValueError(
            "Хост портала не должен совпадать с доменом панели. "
            f"Укажите поддомен, например {suggest_portal_domain(panel) or 'portal.example.com'}."
        )


def normalize_portal_domain(raw: str | None) -> str:
    value = (raw or "").strip().lower()
    if not value:
        return ""
    value = re.sub(r"^https?://", "", value)
    value = value.split("/")[0].strip()
    # strip port for storage; public_https_origin_url re-appends HTTPS_PUBLIC_PORT
    value = value.split(":")[0].strip()
    if not value or not _HOSTNAME_RE.match(value):
        raise ValueError("Некорректный хост портала (ожидается поддомен, например sub.example.com)")
    return value


def set_portal_domain(db: Session, raw: str | None, *, panel_domain: str | None = None) -> str:
    host = normalize_portal_domain(raw) if raw is not None else ""
    if host:
        if panel_domain is None:
            from app.config import get_settings

            panel_domain = (get_settings().domain or "").strip()
        assert_portal_domain_not_panel(host, panel_domain)
        from app.services.antizapret_settings import format_az_panel_domain_conflict_message

        az_conflict = format_az_panel_domain_conflict_message(host)
        if az_conflict:
            raise ValueError(az_conflict)
    row = db.query(AppSetting).filter(AppSetting.key == "portal_domain").first()
    if row:
        row.value = host
    else:
        db.add(AppSetting(key="portal_domain", value=host))
    from app.services.portal_host_gate import invalidate_portal_domain_cache

    invalidate_portal_domain_cache()
    return host


def get_portal_domain(db: Session) -> str:
    row = db.query(AppSetting).filter(AppSetting.key == "portal_domain").first()
    return (row.value or "").strip() if row else ""


def resolve_portal_base_url(db: Session) -> str | None:
    """Origin for permanent portal / QR / TG delivery links.

    Returns a URL only when the portal host is configured **and** publish status
    is ready (nginx vhost+cert). Unsupported modes (uvicorn / http_direct) never
    qualify. Until ready, callers should fall back to the panel public URL.

    Runs on every public portal view, so it must not shell out: readiness is
    checked against the vhost and the certificate file on disk (``live_check=False``),
    while ``nginx -t`` stays on the admin publish-status page.

    Always the portal host root — never panel ACCESS_PATH.
    """
    host = get_portal_domain(db)
    if not host:
        return None

    from pathlib import Path

    from app.services.env_file import EnvFileService
    from app.services.panel_publish_info import (
        build_portal_publish_status,
        resolve_active_publish_mode_key,
        resolve_panel_publish_mode,
    )

    settings = get_settings()
    env = EnvFileService(Path(__file__).resolve().parents[2] / ".env")
    panel_domain = env.get_env_value("DOMAIN", "") or (settings.domain or "")
    ssl_cert = env.get_env_value("SSL_CERT", "")
    behind = (env.get_env_value("BEHIND_NGINX", "") or "").lower() in {"1", "true", "yes"}
    use_https = (env.get_env_value("USE_HTTPS", "") or "").lower() in {"1", "true", "yes"}
    backend_host = env.get_env_value("BACKEND_HOST", "127.0.0.1") or "127.0.0.1"
    https_port_raw = env.get_env_value("HTTPS_PUBLIC_PORT", "") or str(settings.https_public_port)
    try:
        https_public_port = int(https_port_raw)
    except ValueError:
        https_public_port = 443

    mode_key = resolve_panel_publish_mode(
        behind_nginx=behind,
        backend_host=backend_host,
        use_https=use_https,
    )
    active = resolve_active_publish_mode_key(
        mode_key=mode_key,
        ssl_cert=ssl_cert,
        publish_mode=env.get_env_value("PUBLISH_MODE", ""),
        domain=panel_domain,
    )
    status = build_portal_publish_status(
        portal_domain=host,
        panel_domain=panel_domain,
        publish_mode=active,
        ssl_cert=ssl_cert,
        https_public_port=https_public_port,
        live_check=False,
    )
    if not status.get("portal_ready"):
        return None
    access = (
        status.get("portal_access_url") or status.get("access_url") or ""
    ).strip().rstrip("/")
    return access or None


def portal_page_url(db: Session, token: str) -> str:
    base = resolve_portal_base_url(db)
    if not base:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Клиентский портал ещё не готов. Задайте поддомен и нажмите "
                "«Настроить под текущую публикацию» в разделе Подписка."
            ),
        )
    return f"{base}/p/{token}"


def openvpn_import_url(https_download_url: str) -> str:
    return f"openvpn://import-profile/{https_download_url}"


def _request_host(request_host: str | None) -> str:
    host = (request_host or "").split(",")[0].strip().lower()
    return host.split(":")[0].strip()


def assert_portal_host(db: Session, request_host: str | None) -> None:
    """Require Host to match configured portal_domain.

    Deployment note: this check is only as strong as the reverse proxy's
    virtual-host pinning. Terminate TLS and reject unmatched Host at the edge
    so public portal write paths (including redeem) cannot be reached by
    spoofing Host against a direct upstream bind.
    """
    expected = get_portal_domain(db)
    if not expected:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
    got = _request_host(request_host)
    if got != expected.lower():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)


def _origin_host(origin: str) -> str:
    """Host of an ``Origin`` header, lowercase; empty for opaque/unknown origins."""
    try:
        parts = urlsplit(origin)
    except ValueError:
        return ""
    if parts.scheme not in {"http", "https"}:
        return ""
    return (parts.netloc or "").strip().lower()


def assert_portal_action_origin(request: Request) -> None:
    """Reject cross-site browser writes on the public portal (CSRF guard).

    Browsers attach ``Sec-Fetch-Site``/``Origin`` and pages cannot forge them,
    so a cross-site form post is refused while the portal page itself passes.
    Requests without fetch metadata (curl, older clients) are let through:
    CSRF is a browser attack, and a direct client must know the token anyway.

    Call it after :func:`assert_portal_host` — the expected origin is the Host
    that check has already pinned to ``portal_domain``.
    """
    fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site in {"cross-site", "same-site"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Запрос отклонён")

    origin = (request.headers.get("origin") or "").strip()
    if not origin:
        return

    expected = _request_host(request.headers.get("host"))
    got = _origin_host(origin)
    if not expected or not got or got.split(":")[0] != expected:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Запрос отклонён")


def _portal_node_id(db: Session) -> int:
    active = get_active_node(db)
    group, _role = find_sync_group_containing_node(db, active.id)
    if group:
        return group.primary_node_id
    return active.id


def _active_token(db: Session, *, node_id: int, client_name: str) -> ClientPortalToken | None:
    return (
        db.query(ClientPortalToken)
        .filter(
            ClientPortalToken.node_id == node_id,
            ClientPortalToken.client_name == client_name,
            ClientPortalToken.revoked_at.is_(None),
        )
        .order_by(ClientPortalToken.id.desc())
        .first()
    )


def _active_user_token(db: Session, *, user_id: int) -> UserPortalToken | None:
    return (
        db.query(UserPortalToken)
        .filter(
            UserPortalToken.user_id == user_id,
            UserPortalToken.revoked_at.is_(None),
        )
        .order_by(UserPortalToken.id.desc())
        .first()
    )


def _token_exists(db: Session, token: str) -> bool:
    return bool(
        db.query(ClientPortalToken.id).filter(ClientPortalToken.token == token).first()
        or db.query(UserPortalToken.id).filter(UserPortalToken.token == token).first()
    )


def _new_token_value(db: Session, *, prefix: str) -> str:
    for _ in range(16):
        candidate = f"{prefix}{secrets.token_urlsafe(18)}"
        if not _token_exists(db, candidate):
            return candidate
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Не удалось создать ссылку портала — повторите попытку",
    )


def ensure_client_configs(db: Session, client_name: str) -> list[VpnConfig]:
    name = (client_name or "").strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Не указан клиент")
    node_id = _portal_node_id(db)
    configs = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == node_id,
            VpnConfig.client_name == name,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .all()
    )
    if not configs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Клиент не найден")
    return configs


def ensure_portal_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Пользователь не найден")
    return user


def _owned_portal_targets(db: Session, *, user_id: int) -> list[tuple[int, str]]:
    rows = (
        db.query(VpnConfig.node_id, VpnConfig.client_name)
        .filter(
            VpnConfig.owner_id == user_id,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .order_by(VpnConfig.node_id.asc(), VpnConfig.client_name.asc())
        .all()
    )
    seen: set[tuple[int, str]] = set()
    targets: list[tuple[int, str]] = []
    for node_id, client_name in rows:
        target = (int(node_id), str(client_name))
        if target in seen:
            continue
        seen.add(target)
        targets.append(target)
    return targets


def _portal_token_expired(db: Session, row: ClientPortalToken) -> bool:
    if row.created_at is None:
        return False
    expires_at = portal_link_expires_at(row.created_at, get_portal_link_ttl_days(db))
    if expires_at is None:
        return False
    return datetime.now(timezone.utc).replace(tzinfo=None) >= expires_at


def get_or_create_portal_token(
    db: Session,
    *,
    client_name: str,
    creator: User | None = None,
) -> ClientPortalToken:
    from sqlalchemy.exc import IntegrityError

    configs = ensure_client_configs(db, client_name)
    node_id = configs[0].node_id
    name = configs[0].client_name
    existing = _active_token(db, node_id=node_id, client_name=name)
    if existing:
        if _portal_token_expired(db, existing):
            return rotate_portal_token(db, client_name=name, creator=creator)
        return existing
    row = ClientPortalToken(
        token=_new_token_value(db, prefix=CLIENT_PORTAL_TOKEN_PREFIX),
        node_id=node_id,
        client_name=name,
        created_by_user_id=creator.id if creator else None,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raced = _active_token(db, node_id=node_id, client_name=name)
        if raced:
            return raced
        raise
    db.refresh(row)
    return row


def rotate_portal_token(
    db: Session,
    *,
    client_name: str,
    creator: User | None = None,
) -> ClientPortalToken:
    from sqlalchemy.exc import IntegrityError

    configs = ensure_client_configs(db, client_name)
    node_id = configs[0].node_id
    name = configs[0].client_name
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for row in (
        db.query(ClientPortalToken)
        .filter(
            ClientPortalToken.node_id == node_id,
            ClientPortalToken.client_name == name,
            ClientPortalToken.revoked_at.is_(None),
        )
        .all()
    ):
        row.revoked_at = now
    new_row = ClientPortalToken(
        token=_new_token_value(db, prefix=CLIENT_PORTAL_TOKEN_PREFIX),
        node_id=node_id,
        client_name=name,
        created_by_user_id=creator.id if creator else None,
    )
    db.add(new_row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Не удалось сменить ссылку портала — повторите попытку",
        ) from None
    db.refresh(new_row)
    return new_row


def revoke_portal_token(db: Session, *, client_name: str) -> None:
    configs = ensure_client_configs(db, client_name)
    node_id = configs[0].node_id
    name = configs[0].client_name
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = (
        db.query(ClientPortalToken)
        .filter(
            ClientPortalToken.node_id == node_id,
            ClientPortalToken.client_name == name,
            ClientPortalToken.revoked_at.is_(None),
        )
        .all()
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ссылка портала не найдена")
    for row in rows:
        row.revoked_at = now
    db.commit()


def cleanup_deleted_client_records(db: Session, config: VpnConfig) -> None:
    """Run after the VpnConfig row is deleted, before commit; the caller commits."""
    from app.services.access_policy import delete_client_access_policies

    _revoke_orphaned_client_portal_links(db, config)
    delete_client_access_policies(db, config)


def _revoke_orphaned_client_portal_links(db: Session, config: VpnConfig) -> None:
    node_id = config.node_id
    client_name = config.client_name
    config_id = config.id
    db.flush()
    remaining = (
        db.query(VpnConfig.id)
        .filter(
            VpnConfig.node_id == node_id,
            VpnConfig.client_name == client_name,
            VpnConfig.owner_id == config.owner_id,
            VpnConfig.ha_primary_config_id.is_(None),
            VpnConfig.id != config_id,
        )
        .first()
    )
    if remaining is not None:
        return
    revoke_client_portal_links(db, node_id=node_id, client_name=client_name)


def revoke_creator_portal_links(db: Session, creator_id: int, *, keep_accessible: bool = True) -> int:
    """Revoke active client links the user created and may no longer manage; the caller commits."""
    rows = (
        db.query(ClientPortalToken)
        .filter(
            ClientPortalToken.created_by_user_id == creator_id,
            ClientPortalToken.revoked_at.is_(None),
        )
        .all()
    )
    creator = db.get(User, creator_id) if keep_accessible else None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    revoked = 0
    for row in rows:
        if creator is not None and _creator_still_manages(db, creator, row):
            continue
        row.revoked_at = now
        revoked += 1
    return revoked


def _creator_still_manages(db: Session, creator: User, row: ClientPortalToken) -> bool:
    configs = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == row.node_id,
            VpnConfig.client_name == row.client_name,
            VpnConfig.ha_primary_config_id.is_(None),
        )
        .all()
    )
    # The link serves every protocol of the name, so all of them must belong to its creator.
    return bool(configs) and all(is_config_owner(creator, config) for config in configs)


def revoke_client_portal_links(db: Session, *, node_id: int, client_name: str) -> int:
    """Revoke every active link of the client, whoever created it; the caller commits."""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    return (
        db.query(ClientPortalToken)
        .filter(
            ClientPortalToken.node_id == node_id,
            ClientPortalToken.client_name == client_name,
            ClientPortalToken.revoked_at.is_(None),
        )
        .update({ClientPortalToken.revoked_at: now}, synchronize_session=False)
    )


def get_or_create_user_portal_token(
    db: Session,
    *,
    user_id: int,
    creator: User | None = None,
) -> UserPortalToken:
    from sqlalchemy.exc import IntegrityError

    ensure_portal_user(db, user_id)
    existing = _active_user_token(db, user_id=user_id)
    if existing:
        return existing
    row = UserPortalToken(
        token=_new_token_value(db, prefix=USER_PORTAL_TOKEN_PREFIX),
        user_id=user_id,
        created_by_user_id=creator.id if creator else None,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raced = _active_user_token(db, user_id=user_id)
        if raced:
            return raced
        raise
    db.refresh(row)
    return row


def rotate_user_portal_token(
    db: Session,
    *,
    user_id: int,
    creator: User | None = None,
) -> UserPortalToken:
    from sqlalchemy.exc import IntegrityError

    ensure_portal_user(db, user_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for row in (
        db.query(UserPortalToken)
        .filter(
            UserPortalToken.user_id == user_id,
            UserPortalToken.revoked_at.is_(None),
        )
        .all()
    ):
        row.revoked_at = now
    new_row = UserPortalToken(
        token=_new_token_value(db, prefix=USER_PORTAL_TOKEN_PREFIX),
        user_id=user_id,
        created_by_user_id=creator.id if creator else None,
    )
    db.add(new_row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Не удалось сменить ссылку портала — повторите попытку",
        ) from None
    db.refresh(new_row)
    return new_row


def revoke_user_portal_token(db: Session, *, user_id: int) -> None:
    ensure_portal_user(db, user_id)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = (
        db.query(UserPortalToken)
        .filter(
            UserPortalToken.user_id == user_id,
            UserPortalToken.revoked_at.is_(None),
        )
        .all()
    )
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ссылка портала не найдена")
    for row in rows:
        row.revoked_at = now
    db.commit()


def _invalid_portal_link() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_INVALID_DETAIL)


def get_valid_portal_token(db: Session, token: str) -> PortalTokenResolution:
    client_row = db.query(ClientPortalToken).filter(ClientPortalToken.token == token).first()
    user_row = db.query(UserPortalToken).filter(UserPortalToken.token == token).first()
    candidates = []
    if client_row is not None:
        candidates.append(("client", client_row))
    if user_row is not None:
        candidates.append(("user", user_row))
    if not candidates:
        raise _invalid_portal_link()

    active = [(kind, row) for kind, row in candidates if row.revoked_at is None]
    if len(active) > 1:
        raise _invalid_portal_link()
    if active:
        kind, row = active[0]
    else:
        kind, row = candidates[0]

    if row.revoked_at is not None:
        raise _invalid_portal_link()

    # A subscriber's link has no term: it is where an expired subscription is renewed.
    if kind == "client":
        if _portal_token_expired(db, row):
            raise _invalid_portal_link()
        creator = db.get(User, row.created_by_user_id) if row.created_by_user_id else None
        if creator is not None and creator.role != UserRole.admin and not _creator_still_manages(db, creator, row):
            raise _invalid_portal_link()
        return PortalTokenResolution(kind="client", client_row=row)
    owner = db.get(User, row.user_id)
    if owner is None or not owner.is_active:
        raise _invalid_portal_link()
    return PortalTokenResolution(kind="user", user_row=row)


def _portal_protocol_for_file(file_item: dict, config: VpnConfig) -> str:
    """Prefer on-disk profile protocol (WG vs AWG) over DB vpn_type.

    AmneziaWG clients are stored as VpnType.wireguard but expose both
    ``wireguard`` and ``amneziawg`` profile files — same split as dashboard tabs.
    """
    proto = (file_item.get("protocol") or "").strip().lower()
    if proto in {"openvpn", "wireguard", "amneziawg", "amneziawg2"}:
        return proto
    return config.vpn_type.value


def _protocol_feature_key(protocol: str) -> str | None:
    if protocol == "openvpn":
        return "openvpn"
    if protocol == "wireguard":
        return "wireguard"
    if protocol == "amneziawg":
        return "amneziawg"
    if protocol == "amneziawg2":
        return "awg2"
    return None


def _protocol_feature_enabled(protocol: str) -> bool:
    key = _protocol_feature_key(protocol)
    if not key:
        return True
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled(key)


def _adapter_for_node_id(db: Session, node_id: int):
    node = db.query(Node).filter(Node.id == node_id).first()
    if not node:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Узел не найден")
    return get_adapter_for_node(node)


def _portal_visibility_policy(db: Session, owner: User | None) -> dict:
    if owner is not None:
        return resolve_effective_visible_vpn_profiles(db, owner)
    flags = feature_flags_from_service()
    return intersect_policy_with_features(
        get_default_visible_vpn_profiles(db),
        openvpn_enabled=flags.get("openvpn", True),
        wireguard_enabled=flags.get("wireguard", True),
        amneziawg_enabled=flags.get("amneziawg", True),
        amneziawg2_enabled=flags.get("awg2", True),
    )


def _owner_for_config(db: Session, config: VpnConfig) -> User | None:
    return db.get(User, config.owner_id)


def _list_files_for_configs(db: Session, configs: list[VpnConfig], *, strict: bool = False) -> list[dict]:
    """``strict`` raises 503 when the node does not answer instead of returning no files."""
    if not configs:
        return []
    adapter = _adapter_for_node_id(db, configs[0].node_id)
    out: list[dict] = []
    policy_cache: dict[int | None, dict] = {}
    files_by_key: dict | None = None
    try:
        batch = adapter.get_profile_files_batch([(config.client_name, config.vpn_type) for config in configs])
        if isinstance(batch, dict):
            files_by_key = batch
        else:
            logger.debug(
                "Adapter %s returned no batch result for node_id=%s",
                type(adapter).__name__,
                configs[0].node_id,
            )
    except Exception as exc:  # noqa: BLE001 - old or unhealthy agent: fall back to per-client reads
        log = logger.info if isinstance(exc, _EXPECTED_PORTAL_NODE_ERRORS) else logger.warning
        log(
            "Profile files batch failed for node_id=%s (%s), falling back to per-client reads",
            configs[0].node_id,
            type(exc).__name__,
            exc_info=not isinstance(exc, _EXPECTED_PORTAL_NODE_ERRORS),
        )
    for config in configs:
        owner = _owner_for_config(db, config)
        cache_key = owner.id if owner is not None else None
        if cache_key not in policy_cache:
            policy_cache[cache_key] = _portal_visibility_policy(db, owner)
        policy = policy_cache[cache_key]
        if files_by_key is None:
            try:
                files = adapter.get_profile_files(config.client_name, config.vpn_type)
            except Exception as exc:  # noqa: BLE001 - one unhealthy client must not break the whole list
                log = logger.info if isinstance(exc, _EXPECTED_PORTAL_NODE_ERRORS) else logger.warning
                log(
                    "Profile files read failed for node_id=%s client=%s (%s)",
                    config.node_id,
                    config.client_name,
                    type(exc).__name__,
                    exc_info=not isinstance(exc, _EXPECTED_PORTAL_NODE_ERRORS),
                )
                if strict:
                    raise _portal_server_unavailable() from exc
                files = []
        else:
            files = files_by_key.get(profile_files_batch_key(config.client_name, config.vpn_type), [])
        files = enrich_profile_files(config.client_name, files)
        for f in files:
            path = f.get("path") or ""
            if not path:
                continue
            protocol = _portal_protocol_for_file(f, config)
            if not _protocol_feature_enabled(protocol):
                continue
            if not profile_file_allowed(
                policy,
                protocol=protocol,
                variant=f.get("variant", ""),
                path=path,
                kind=f.get("kind", ""),
            ):
                continue
            filename = (
                f.get("download_filename")
                or build_profile_download_filename(
                    config.client_name,
                    protocol=protocol,
                    variant=f.get("variant", ""),
                    path=path,
                )
            )
            label = f.get("name") or filename
            item = {
                "path": path,
                "label": label,
                "filename": filename,
                "vpn_type": protocol,
                "config_id": config.id,
                "client_name": config.client_name,
            }
            if protocol == "openvpn":
                item["transport"] = openvpn_transport(f.get("variant", ""), path)
            out.append(item)
    return out


def _setting_value(db: Session, key: str, default: str = "") -> str:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row and (row.value or "").strip():
        return (row.value or "").strip()
    return default


def _format_bytes_label(n: int) -> str:
    return human_bytes(max(0, int(n or 0)), digits=2) or "0 Б"


_PORTAL_PROTOCOL_TRAFFIC_TYPES: dict[str, frozenset[str]] = {
    "openvpn": OPENVPN_PROTOCOL_ALL,
    "wireguard": WIREGUARD_PROTOCOL,
    "amneziawg": WIREGUARD_PROTOCOL,
    "amneziawg2": AMNEZIAWG2_PROTOCOL,
}
_PORTAL_PROTOCOL_ORDER = ("openvpn", "wireguard", "amneziawg", "amneziawg2")


def _policy_blocked(policy, *, now: datetime | None = None) -> bool:
    if policy is None:
        return False
    if getattr(policy, "is_permanent_blocked", False):
        return True
    if not getattr(policy, "is_temp_blocked", False):
        return False
    until = getattr(policy, "block_until", None)
    if until is None:
        return False
    current = now or datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        return until > current
    except TypeError:
        return False


def _collect_access_policies(
    db: Session, *, node_id: int, client_name: str, protocols: set[str]
) -> dict[str, object]:
    policies: dict[str, object] = {}
    if "openvpn" in protocols:
        row = (
            db.query(OpenVpnAccessPolicy)
            .filter(OpenVpnAccessPolicy.node_id == node_id, OpenVpnAccessPolicy.client_name == client_name)
            .first()
        )
        if row is not None:
            policies["openvpn"] = row
    if "wireguard" in protocols or "amneziawg" in protocols:
        # WG policy rows are stored lowercased across the stack.
        wg_name = client_name.lower()
        row = (
            db.query(WgAccessPolicy)
            .filter(WgAccessPolicy.node_id == node_id, WgAccessPolicy.client_name == wg_name)
            .first()
        )
        if row is not None:
            policies["wireguard" if "wireguard" in protocols else "amneziawg"] = row
    if "amneziawg2" in protocols:
        awg2_name = client_name.lower()
        row = (
            db.query(AmneziaWg2AccessPolicy)
            .filter(
                AmneziaWg2AccessPolicy.node_id == node_id,
                AmneziaWg2AccessPolicy.client_name == awg2_name,
            )
            .first()
        )
        if row is not None:
            policies["amneziawg2"] = row
    return policies


def _name_chunks(names: list[str], size: int = 500) -> list[list[str]]:
    if not names:
        return []
    return [names[start : start + size] for start in range(0, len(names), size)]


def _access_policies_for_clients(
    db: Session, *, node_id: int, client_names: list[str]
) -> dict[str, dict[str, object]]:
    """Policy rows of every requested client in three queries, keyed by the requested name."""
    names = sorted({name for name in client_names if name})
    lowered = sorted({name.strip().lower() for name in names if name.strip()})
    ovpn: dict[str, object] = {}
    wg: dict[str, object] = {}
    awg2: dict[str, object] = {}
    for chunk in _name_chunks(names):
        for row in db.query(OpenVpnAccessPolicy).filter(
            OpenVpnAccessPolicy.node_id == node_id,
            OpenVpnAccessPolicy.client_name.in_(chunk),
        ):
            ovpn[row.client_name] = row
    for chunk in _name_chunks(lowered):
        for row in db.query(WgAccessPolicy).filter(
            WgAccessPolicy.node_id == node_id,
            WgAccessPolicy.client_name.in_(chunk),
        ):
            wg[row.client_name] = row
        for row in db.query(AmneziaWg2AccessPolicy).filter(
            AmneziaWg2AccessPolicy.node_id == node_id,
            AmneziaWg2AccessPolicy.client_name.in_(chunk),
        ):
            awg2[row.client_name] = row
    return {
        name: {
            "openvpn": ovpn.get(name),
            "wireguard": wg.get(name.strip().lower()),
            "amneziawg2": awg2.get(name.strip().lower()),
        }
        for name in names
    }


def _portal_policy_map(rows: dict[str, object] | None, protocols: set[str]) -> dict[str, object]:
    policies: dict[str, object] = {}
    if not rows:
        return policies
    for protocol in _PORTAL_PROTOCOL_ORDER:
        if protocol not in protocols:
            continue
        key = "wireguard" if protocol == "amneziawg" else protocol
        row = rows.get(key)
        if row is not None:
            policies[protocol] = row
    return policies


def _portal_traffic_period(policy) -> int | None:
    if policy is None:
        return None
    period = getattr(policy, "traffic_limit_period_days", None)
    if period in TRAFFIC_LIMIT_PERIOD_DAYS_ALLOWED:
        return int(period)
    return None


def _sum_protocol_traffic(by_protocol: dict[str, int], allowed: frozenset[str] | None) -> int:
    total = 0
    for protocol_type, value in by_protocol.items():
        if allowed is None or (protocol_type or "").strip().lower() in allowed:
            total += int(value or 0)
    return total


def _traffic_by_protocol_for_clients(
    db: Session,
    *,
    node_id: int,
    clients: dict[str, set[str]],
    policies: dict[str, dict[str, object]] | None = None,
) -> dict[str, dict[str, int]]:
    """Per-protocol traffic for portal clients, matching stored names case-insensitively.

    A limit counts on every node separately, so a limited protocol shows this node only;
    without a limit the client sees the sum over the HA group.
    """
    requested_names = {
        (name or "").strip().lower(): name for name in clients if (name or "").strip()
    }
    result: dict[str, dict[str, int]] = {name: {} for name in clients}
    if not requested_names:
        return result
    scope_ids = resolve_traffic_scope(db, node_id).node_ids

    variants: dict[str, list[str]] = {}
    for (stored_name,) in (
        db.query(UserTrafficStatProtocol.common_name)
        .filter(UserTrafficStatProtocol.node_id.in_(scope_ids))
        .distinct()
        .all()
    ):
        raw = str(stored_name or "")
        key = raw.strip().lower()
        if key in requested_names:
            variants.setdefault(key, []).append(raw)
    if not variants:
        return result

    policies = policies or {}
    protocol_periods: dict[tuple[str, str], int | None] = {}
    periods_needed: set[int] = set()
    for client_name, protocols in clients.items():
        client_policies = policies.get(client_name) or {}
        for protocol in protocols:
            period = _portal_traffic_period(client_policies.get(protocol))
            protocol_periods[(client_name, protocol)] = period
            if period is not None:
                periods_needed.add(period)

    totals: dict[str, dict[str, int]] = {}
    group_totals: dict[str, dict[str, int]] = {}
    window_totals: dict[int, dict[str, dict[str, int]]] = {period: {} for period in periods_needed}
    all_variants = sorted({name for names in variants.values() for name in names})
    now = datetime.now(timezone.utc)
    bounds = {
        period: get_traffic_limit_period_bounds(period, now=now) for period in periods_needed
    }
    total_expr = func.coalesce(UserTrafficStatProtocol.total_received, 0) + func.coalesce(
        UserTrafficStatProtocol.total_sent, 0
    )
    sample_expr = func.coalesce(UserTrafficSample.delta_received, 0) + func.coalesce(
        UserTrafficSample.delta_sent, 0
    )
    created_at = created_at_not_indexed()
    for chunk in _name_chunks(all_variants):
        for stat_node_id, stored_name, protocol_type, total in (
            db.query(
                UserTrafficStatProtocol.node_id,
                UserTrafficStatProtocol.common_name,
                UserTrafficStatProtocol.protocol_type,
                func.sum(total_expr),
            )
            .filter(
                UserTrafficStatProtocol.node_id.in_(scope_ids),
                UserTrafficStatProtocol.common_name.in_(chunk),
            )
            .group_by(
                UserTrafficStatProtocol.node_id,
                UserTrafficStatProtocol.common_name,
                UserTrafficStatProtocol.protocol_type,
            )
            .all()
        ):
            ptype = str(protocol_type or "")
            for target in (group_totals, totals) if stat_node_id == node_id else (group_totals,):
                bucket = target.setdefault(str(stored_name), {})
                bucket[ptype] = bucket.get(ptype, 0) + int(total or 0)
        for period, (start, end) in bounds.items():
            if start is None or end is None:
                continue
            since = start.replace(tzinfo=None) if start.tzinfo else start
            until = end.replace(tzinfo=None) if end.tzinfo else end
            target = window_totals[period]
            for stored_name, protocol_type, total in (
                db.query(
                    UserTrafficSample.common_name,
                    UserTrafficSample.protocol_type,
                    func.sum(sample_expr),
                )
                .filter(
                    UserTrafficSample.node_id == node_id,
                    UserTrafficSample.common_name.in_(chunk),
                    created_at >= since,
                    created_at < until,
                )
                .group_by(
                    UserTrafficSample.common_name,
                    UserTrafficSample.protocol_type,
                )
                .all()
            ):
                bucket = target.setdefault(str(stored_name), {})
                ptype = str(protocol_type or "")
                bucket[ptype] = bucket.get(ptype, 0) + int(total or 0)

    for client_name, protocols in clients.items():
        key = (client_name or "").strip().lower()
        stored_names = variants.get(key, [])
        for protocol in protocols:
            allowed = _PORTAL_PROTOCOL_TRAFFIC_TYPES.get(protocol)
            period = protocol_periods.get((client_name, protocol))
            limited = getattr((policies.get(client_name) or {}).get(protocol), "traffic_limit_bytes", None)
            if period is not None:
                source = window_totals.get(period, {})
            else:
                source = totals if limited else group_totals
            consumed = sum(
                _sum_protocol_traffic(source.get(stored, {}), allowed) for stored in stored_names
            )
            result[client_name][protocol] = consumed
    return result


def _traffic_for_client_protocols(
    db: Session,
    *,
    node_id: int,
    client_name: str,
    policy_map: dict[str, object],
    protocols: set[str],
) -> dict[str, int]:
    return _traffic_by_protocol_for_clients(
        db, node_id=node_id, clients={client_name: protocols}, policies={client_name: policy_map}
    )[client_name]


def _earliest_datetime(values: list[datetime | None]) -> datetime | None:
    present = [v for v in values if v is not None]
    return min(present) if present else None


def _format_expires_label(expires_at: datetime | None, *, now: datetime | None = None) -> str:
    if expires_at is None:
        return "Бессрочно"
    current = now or datetime.now(timezone.utc).replace(tzinfo=None)
    delta = expires_at - current
    days_left = delta.days if delta.total_seconds() > 0 else 0
    until = expires_at.strftime("%d.%m.%Y")
    if days_left <= 0:
        return f"истёк {until}"
    return f"{days_left} дн. (до {until})"


def build_portal_status(
    db: Session,
    *,
    node_id: int,
    client_name: str,
    configs: list[VpnConfig],
    policy_rows: dict | None = None,
    traffic_by_protocol: dict[str, int] | None = None,
) -> dict:
    """Account overview for the public portal (status / expiry / traffic)."""
    protocols = {c.vpn_type.value for c in configs}
    if policy_rows is None:
        policy_map = _collect_access_policies(
            db, node_id=node_id, client_name=client_name, protocols=protocols
        )
    else:
        policy_map = _portal_policy_map(policy_rows, protocols)
    if traffic_by_protocol is None:
        traffic_by_protocol = _traffic_for_client_protocols(
            db,
            node_id=node_id,
            client_name=client_name,
            policy_map=policy_map,
            protocols=protocols,
        )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    blocked = any(_policy_blocked(p, now=now) for p in policy_map.values())
    access_until_candidates: list[datetime | None] = []
    for p in policy_map.values():
        for attr in ("expires_at", "access_until"):
            value = getattr(p, attr, None)
            if isinstance(value, datetime):
                access_until_candidates.append(value)
    access_until = _earliest_datetime(access_until_candidates)
    access_expired = bool(access_until and access_until <= now)

    ordered_protocols = [p for p in _PORTAL_PROTOCOL_ORDER if p in protocols] + sorted(
        protocols - set(_PORTAL_PROTOCOL_ORDER)
    )
    states: dict[str, dict] = {}
    for protocol in ordered_protocols:
        row = policy_map.get(protocol)
        limit = getattr(row, "traffic_limit_bytes", None) if row is not None else None
        state = resolve_traffic_limit_state(
            traffic_limit_bytes=limit,
            traffic_limit_period_days=_portal_traffic_period(row),
            consumed_bytes=int(traffic_by_protocol.get(protocol, 0) or 0),
        )
        states[protocol] = state
        if state["traffic_limit_exceeded"]:
            blocked = True

    best_state: dict | None = None
    for protocol in ordered_protocols:
        state = states[protocol]
        if state["traffic_limit_bytes"] is None:
            continue
        if best_state is None:
            best_state = state
            continue
        ratio = state["traffic_consumed_bytes"] / state["traffic_limit_bytes"]
        best_ratio = best_state["traffic_consumed_bytes"] / best_state["traffic_limit_bytes"]
        if ratio > best_ratio:
            best_state = state
    if best_state is not None:
        used_bytes = int(best_state["traffic_consumed_bytes"])
        limit_bytes = int(best_state["traffic_limit_bytes"])
    else:
        used_bytes = sum(int(state["traffic_consumed_bytes"]) for state in states.values())
        limit_bytes = None

    if access_until is not None:
        expires_at = access_until
    else:
        # Prefer actual access deadlines over certificate notAfter.
        expiry_candidates: list[datetime | None] = []
        for c in configs:
            expiry_candidates.append(c.expires_at)
            expiry_candidates.append(c.cert_expires_at)
        expires_at = _earliest_datetime(expiry_candidates)

    expired = bool(expires_at and expires_at <= now)

    if blocked:
        status_key = "blocked"
        status_label = "Заблокирована"
    elif access_expired or expired:
        status_key = "expired"
        status_label = "Истекла"
    else:
        status_key = "active"
        status_label = "Активна"

    expires_label = _format_expires_label(expires_at, now=now)

    if limit_bytes is None:
        traffic_label = f"{_format_bytes_label(used_bytes)} / ∞"
    else:
        traffic_label = f"{_format_bytes_label(used_bytes)} / {_format_bytes_label(limit_bytes)}"

    return {
        "status": status_key,
        "status_label": status_label,
        "expires_at": expires_at.isoformat() + "Z" if expires_at else None,
        "expires_label": expires_label,
        "traffic_used_bytes": used_bytes,
        "traffic_limit_bytes": limit_bytes,
        "traffic_label": traffic_label,
    }


def _portal_brand_title(db: Session) -> str:
    return _setting_value(db, "portal_title") or "Подключение"


def _portal_file_id(node_id: int, path: str) -> str:
    """Opaque public identifier of a profile (the path itself stays internal).

    Includes the server: AWG 2.0 paths of one client are the same on every node.
    """
    return "f_" + hashlib.sha256(f"{node_id}:{path}".encode()).hexdigest()[:24]


def _legacy_portal_file_id(path: str) -> str:
    """Identifier from links issued before 2.27.3: says nothing about the server."""
    return "f_" + hashlib.sha256(path.encode("utf-8")).hexdigest()[:24]


def _portal_download_url(*, base: str, token: str, file_id: str) -> str:
    """Public download URL: only the opaque file id travels in the query."""
    params: dict[str, str] = {"file_id": file_id}
    return f"{base}/api/public/portal/{token}/download?{urlencode(params, quote_via=quote)}"


def _portal_file_entries(*, base: str, token: str, node_id: int, files_meta: list[dict]) -> list[dict]:
    files = []
    for item in files_meta:
        file_id = _portal_file_id(node_id, item["path"])
        download_url = _portal_download_url(base=base, token=token, file_id=file_id)
        entry = {
            "file_id": file_id,
            "label": item["label"],
            "filename": item["filename"],
            "vpn_type": item["vpn_type"],
            "download_url": download_url,
        }
        if item.get("client_name"):
            entry["client_name"] = item["client_name"]
        if item.get("transport"):
            entry["transport"] = item["transport"]
        if item["vpn_type"] == "openvpn" or (item["filename"] or "").lower().endswith(".ovpn"):
            entry["openvpn_import_url"] = openvpn_import_url(download_url)
        files.append(entry)
    return files


def _parse_portal_status_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _apply_user_subscription_status(status_payload: dict, user: User) -> dict:
    deadline = user.access_until
    if deadline is None:
        return status_payload
    updated = dict(status_payload)
    current_expires_at = _parse_portal_status_datetime(updated.get("expires_at"))
    if current_expires_at is None or deadline < current_expires_at:
        updated["expires_at"] = deadline.isoformat() + "Z"
        updated["expires_label"] = _format_expires_label(deadline)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if deadline <= now and updated.get("status") != "blocked":
        updated["status"] = "expired"
        updated["status_label"] = "Истекла"
    return updated


def user_access_status(user: User, *, servers_unavailable: bool) -> dict:
    """Subscription state from the panel database: known even when no server answers."""
    from app.services.user_closed_access import closed_access_view

    state = (closed_access_view(user) or {}).get("state")
    if state in ("suspended", "traffic_limit"):
        status_key, status_label = "blocked", "Заблокирована"
    elif state == "expired":
        status_key, status_label = "expired", "Истекла"
    else:
        status_key, status_label = "active", "Активна"
    until = user.access_until
    return {
        "status": status_key,
        "status_label": status_label,
        "expires_at": until.isoformat() + "Z" if until else None,
        # A single profile may still have its own term, which this summary does not know.
        "expires_label": "—" if until is None and servers_unavailable else _format_expires_label(until),
        "traffic_used_bytes": None,
        "traffic_limit_bytes": None,
        "traffic_label": "—",
    }


def _build_node_portal_entries(
    db: Session,
    *,
    token: str,
    node_id: int,
    client_names: list[str],
    base: str,
    owner_id: int | None = None,
) -> list[dict]:
    """Portal entries of every requested client of one node: one config query, one file batch."""
    query = db.query(VpnConfig).filter(
        VpnConfig.node_id == node_id,
        VpnConfig.client_name.in_(client_names),
        VpnConfig.ha_primary_config_id.is_(None),
    )
    if owner_id is not None:
        query = query.filter(VpnConfig.owner_id == owner_id)
    configs = query.all()
    configs_by_name: dict[str, list[VpnConfig]] = {}
    for config in configs:
        configs_by_name.setdefault(config.client_name, []).append(config)
    files_meta = _list_files_for_configs(db, configs)
    policies_by_client = _access_policies_for_clients(db, node_id=node_id, client_names=client_names)
    client_protocols = {
        name: {config.vpn_type.value for config in configs_by_name.get(name, [])}
        for name in client_names
    }
    client_policies = {
        name: policies_by_client.get(name) or {} for name in client_names
    }
    traffic_by_client = _traffic_by_protocol_for_clients(
        db,
        node_id=node_id,
        clients=client_protocols,
        policies=client_policies,
    )

    entries: list[dict] = []
    for client_name in client_names:
        client_configs = configs_by_name.get(client_name, [])
        client_config_ids = {config.id for config in client_configs}
        client_files = [item for item in files_meta if item["config_id"] in client_config_ids]
        files = _portal_file_entries(
            base=base,
            token=token,
            node_id=node_id,
            files_meta=client_files,
        )
        client_policy_rows = policies_by_client.get(client_name)
        client_traffic = traffic_by_client.get(client_name) or {}
        status_by_protocol: dict[str, dict] = {}
        for config in client_configs:
            proto = config.vpn_type.value
            if proto in status_by_protocol:
                continue
            status_by_protocol[proto] = build_portal_status(
                db,
                node_id=node_id,
                client_name=client_name,
                configs=[config],
                policy_rows=client_policy_rows,
                traffic_by_protocol={proto: int(client_traffic.get(proto, 0) or 0)},
            )
        entries.append(
            {
                "node_id": node_id,
                "client_name": client_name,
                "protocols": sorted({f["vpn_type"] for f in files}),
                "files": files,
                "status": build_portal_status(
                    db,
                    node_id=node_id,
                    client_name=client_name,
                    configs=client_configs,
                    policy_rows=client_policy_rows,
                    traffic_by_protocol=client_traffic,
                ),
                "status_by_protocol": status_by_protocol,
            }
        )
    return entries


def _build_client_portal_entry(
    db: Session,
    *,
    token: str,
    node_id: int,
    client_name: str,
    base: str,
) -> dict:
    return _build_node_portal_entries(
        db,
        token=token,
        node_id=node_id,
        client_names=[client_name],
        base=base,
    )[0]


def build_portal_payload(db: Session, token_row: ClientPortalToken) -> dict:
    base = resolve_portal_base_url(db)
    if not base:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
    from app.services.feature_guards import get_feature_service

    with node_request_timeout_cap(PORTAL_NODE_TIMEOUT_SECONDS):
        entry = _build_client_portal_entry(
            db,
            token=token_row.token,
            node_id=token_row.node_id,
            client_name=token_row.client_name,
            base=base,
        )
    from app.services.portal_app_links import get_effective_app_links

    node_info = _portal_node_info(db, [token_row.node_id]).get(token_row.node_id)
    return {
        "kind": "client",
        "node_id": token_row.node_id,
        "client_name": token_row.client_name,
        "brand_title": _portal_brand_title(db),
        "app_links": get_effective_app_links(db),
        "protocols": entry["protocols"],
        "files": entry["files"],
        "unlock_codes_enabled": get_feature_service().is_enabled("unlock_codes"),
        "status": entry["status"],
        "status_by_protocol": entry.get("status_by_protocol") or {},
        "servers_unavailable": not entry["files"] and node_info is not None and node_info.offline,
    }


def portal_node_label(node: Node) -> str:
    label = (node.portal_label or "").strip()
    return label or node.name


class PortalNodeInfo(NamedTuple):
    label: str
    offline: bool


_EXPECTED_PORTAL_NODE_ERRORS = (HTTPException, httpx.HTTPError, OSError, SshTunnelError)


def _portal_node_info(db: Session, node_ids: list[int]) -> dict[int, PortalNodeInfo]:
    if not node_ids:
        return {}
    rows = db.query(Node).filter(Node.id.in_(node_ids)).all()
    return {int(row.id): PortalNodeInfo(portal_node_label(row), row.status == NodeStatus.offline) for row in rows}


def portal_banner_payload(user: User) -> dict | None:
    """Баннер портала для пользователя (Stage 4) — текст и время показа."""
    text = (user.portal_banner_text or "").strip()
    if not text:
        return None
    return {
        "text": text,
        "created_at": user.portal_banner_at.isoformat() if user.portal_banner_at else None,
    }


def build_user_portal_payload(db: Session, token_row: UserPortalToken) -> dict:
    base = resolve_portal_base_url(db)
    if not base:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
    user = ensure_portal_user(db, token_row.user_id)
    from app.services.feature_guards import get_feature_service

    targets = _owned_portal_targets(db, user_id=user.id)
    node_info = _portal_node_info(db, sorted({node_id for node_id, _ in targets}))
    clients_by_node: dict[int, list[dict]] = {}
    failed_nodes: set[int] = set()
    names_by_node: dict[int, list[str]] = {}
    for node_id, client_name in targets:
        names_by_node.setdefault(node_id, []).append(client_name)
    with node_request_timeout_cap(PORTAL_NODE_TIMEOUT_SECONDS):
        for node_id, client_names in names_by_node.items():
            info = node_info.get(node_id)
            if info is not None and info.offline:
                failed_nodes.add(node_id)
                continue
            try:
                entries = _build_node_portal_entries(
                    db,
                    token=token_row.token,
                    node_id=node_id,
                    client_names=client_names,
                    base=base,
                    owner_id=user.id,
                )
            except Exception as exc:
                failed_nodes.add(node_id)
                logger.warning(
                    "User portal: skipping node_id=%s clients=%s (%s)",
                    node_id,
                    ",".join(client_names),
                    type(exc).__name__,
                    exc_info=not isinstance(exc, _EXPECTED_PORTAL_NODE_ERRORS),
                )
                continue
            for entry in entries:
                if not entry["files"]:
                    continue
                entry["status"] = _apply_user_subscription_status(entry["status"], user)
                entry["status_by_protocol"] = {
                    protocol: _apply_user_subscription_status(status, user)
                    for protocol, status in (entry.get("status_by_protocol") or {}).items()
                }
                clients_by_node.setdefault(node_id, []).append(entry)

    nodes = [
        {
            "node_id": node_id,
            "label": (node_info[node_id].label if node_id in node_info else "") or f"Сервер {node_id}",
            "clients": sorted(entries, key=lambda entry: entry["client_name"]),
        }
        for node_id, entries in clients_by_node.items()
    ]
    nodes.sort(key=lambda node: (node["label"].casefold(), node["node_id"]))
    from app.services.user_closed_access import closed_access_payload

    from app.services.portal_app_links import get_effective_app_links

    return {
        "kind": "user",
        "brand_title": _portal_brand_title(db),
        "app_links": get_effective_app_links(db),
        "unlock_codes_enabled": get_feature_service().is_enabled("unlock_codes"),
        "closed_access": closed_access_payload(db, user),
        "portal_banner": portal_banner_payload(user),
        "access": user_access_status(user, servers_unavailable=bool(failed_nodes)),
        "servers_unavailable": bool(failed_nodes),
        "nodes": nodes,
    }


def build_public_portal_payload(db: Session, resolution: PortalTokenResolution) -> dict:
    if resolution.kind == "client":
        if resolution.client_row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
        return build_portal_payload(db, resolution.client_row)
    if resolution.user_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
    return build_user_portal_payload(db, resolution.user_row)


def _portal_server_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Сервер временно недоступен. Повторите попытку через несколько минут",
    )


def _read_client_portal_profile(
    db: Session,
    *,
    node_id: int,
    client_name: str,
    path: str | None = None,
    file_id: str | None = None,
    owner_id: int | None = None,
    accept_legacy_id: bool = True,
) -> tuple[str, str | bytes]:
    path = (path or "").strip()
    file_id = (file_id or "").strip()
    if not path and not file_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Не указан файл")
    if path and ".." in path:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный путь")
    query = db.query(VpnConfig).filter(
        VpnConfig.node_id == node_id,
        VpnConfig.client_name == client_name,
        VpnConfig.ha_primary_config_id.is_(None),
    )
    if owner_id is not None:
        query = query.filter(VpnConfig.owner_id == owner_id)
    configs = query.all()
    with node_request_timeout_cap(PORTAL_NODE_TIMEOUT_SECONDS):
        allowed_files = _list_files_for_configs(db, configs, strict=True)
        if file_id:
            path = next(
                (
                    item["path"]
                    for item in allowed_files
                    if _portal_file_id(node_id, item["path"]) == file_id
                    or (accept_legacy_id and _legacy_portal_file_id(item["path"]) == file_id)
                ),
                None,
            )
            if path is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")
        elif path not in {item["path"] for item in allowed_files}:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")
        adapter = _adapter_for_node_id(db, node_id)
        hosts = load_node_remote_hosts(db, node_id)
        content = read_profile_files_for_delivery(adapter, [path], hosts)[0]
    filename = build_profile_download_filename(client_name, path=path)
    return filename, content


def read_portal_profile(
    db: Session,
    resolution: PortalTokenResolution,
    path: str | None = None,
    *,
    file_id: str | None = None,
    node_id: int | None = None,
    client_name: str | None = None,
) -> tuple[str, str | bytes]:
    """Read one allowed profile strictly inside the scope of the token.

    ``node_id``/``client_name`` from the query string are legacy hints kept for
    links cached by older builds: a client token always uses its own client, and
    a user token may only pick among the profiles this user owns.
    """
    if resolution.kind == "client":
        if resolution.client_row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
        return _read_client_portal_profile(
            db,
            node_id=resolution.client_row.node_id,
            client_name=resolution.client_row.client_name,
            path=path,
            file_id=file_id,
        )

    if resolution.user_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
    if not ((path or "").strip() or (file_id or "").strip()):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Не указан файл")
    if path and ".." in path:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Некорректный путь")

    targets = _owned_portal_targets(db, user_id=resolution.user_row.user_id)
    node_info = _portal_node_info(db, sorted({node_id for node_id, _ in targets}))
    hint_name = (client_name or "").strip().lower()

    def hint_misses(target: tuple[int, str]) -> tuple[int, int]:
        target_node_id, target_client_name = target
        node_miss = int(node_id is not None and target_node_id != node_id)
        name_miss = int(bool(hint_name) and target_client_name.strip().lower() != hint_name)
        return (node_miss, name_miss)

    unavailable = False
    for target_node_id, target_client_name in sorted(targets, key=hint_misses):
        info = node_info.get(target_node_id)
        if info is not None and info.offline:
            unavailable = True
            continue
        try:
            return _read_client_portal_profile(
                db,
                node_id=target_node_id,
                client_name=target_client_name,
                path=path,
                file_id=file_id,
                owner_id=resolution.user_row.user_id,
                # An old link does not name the server: with several it could give the wrong one.
                accept_legacy_id=len({item[0] for item in targets}) == 1,
            )
        except HTTPException as exc:
            if exc.status_code == status.HTTP_404_NOT_FOUND or exc.status_code >= 500:
                logger.warning(
                    "User portal: skipping node_id=%s client=%s after HTTP %s",
                    target_node_id,
                    target_client_name,
                    exc.status_code,
                )
                unavailable = unavailable or exc.status_code >= 500
                continue
            raise
        except _EXPECTED_PORTAL_NODE_ERRORS as exc:
            logger.warning(
                "User portal: skipping node_id=%s client=%s (%s)",
                target_node_id,
                target_client_name,
                type(exc).__name__,
                exc_info=not isinstance(exc, _EXPECTED_PORTAL_NODE_ERRORS),
            )
            unavailable = True
            continue
    if unavailable:
        raise _portal_server_unavailable()
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Файл не найден")


def redeem_public_portal_code(db: Session, resolution: PortalTokenResolution, *, code: str) -> dict:
    from app.services import unlock_codes as unlock_codes_service
    from app.services.access_until import effective_access_until_for_client

    if resolution.kind == "client":
        if resolution.client_row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)
        result = unlock_codes_service.redeem_unlock_code(
            db,
            code=code,
            client_name=resolution.client_row.client_name,
            node_id=resolution.client_row.node_id,
        )
        access_until = effective_access_until_for_client(
            db,
            resolution.client_row.node_id,
            resolution.client_row.client_name,
        )
        return {
            **result,
            "access_until": access_until.isoformat() if access_until else None,
            "warnings": unlock_codes_service.public_redeem_warnings(result.get("warnings")),
        }

    if resolution.user_row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=PORTAL_LINK_NOT_FOUND)

    # A user portal covers several profiles, so a profile that does not fit the
    # code (or is manually blocked by an admin) must not abort the redeem —
    # manual blocks only have to be preserved, not to veto the subscription.
    retryable_messages = {
        unlock_codes_service._REDEEM_CLIENT_NOT_ALLOWED_MESSAGE,
        unlock_codes_service._REDEEM_PROTOCOL_MISMATCH_MESSAGE,
        unlock_codes_service._REDEEM_MANUAL_BLOCK_MESSAGE,
    }
    last_retryable_error: str | None = None
    for node_id, client_name in _owned_portal_targets(db, user_id=resolution.user_row.user_id):
        try:
            result = unlock_codes_service.redeem_unlock_code(
                db,
                code=code,
                client_name=client_name,
                node_id=node_id,
                user_id=resolution.user_row.user_id,
            )
        except ValueError as exc:
            if str(exc) in retryable_messages:
                last_retryable_error = str(exc)
                continue
            raise
        user = ensure_portal_user(db, resolution.user_row.user_id)
        access_until = user.access_until
        return {
            **result,
            "access_until": access_until.isoformat() if access_until else None,
            "warnings": unlock_codes_service.public_redeem_warnings(result.get("warnings")),
        }

    raise ValueError(last_retryable_error or "Профили пользователя не найдены")


def _link_expires_at(db: Session, row: ClientPortalToken) -> str | None:
    expires_at = portal_link_expires_at(row.created_at, get_portal_link_ttl_days(db))
    return expires_at.isoformat() + "Z" if expires_at else None


def link_response(db: Session, row: ClientPortalToken) -> dict:
    return {
        "kind": "client",
        "token": row.token,
        "node_id": row.node_id,
        "client_name": row.client_name,
        "url": portal_page_url(db, row.token),
        "revoked": row.revoked_at is not None,
        "expires_at": _link_expires_at(db, row),
    }


def user_link_response(db: Session, row: UserPortalToken) -> dict:
    return {
        "kind": "user",
        "token": row.token,
        "user_id": row.user_id,
        "url": portal_page_url(db, row.token),
        "revoked": row.revoked_at is not None,
        "expires_at": None,
    }
