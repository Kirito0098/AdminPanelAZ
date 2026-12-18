"""Config ACL: owned ∪ whitelist for view; mutate only for owner/admin."""

from __future__ import annotations

import logging
import re

from sqlalchemy.orm import Session

from app.models import User, UserConfigAccess, UserRole, VpnConfig

logger = logging.getLogger(__name__)

_BASE_N_RE = re.compile(r"^(.+)-(\d+)$")

# One-shot startup upgrade flags (see privacy_upgrade.run_privacy_upgrade).
GRANT_PREFIX_MARKER = "config_access_explicit_prefix"
GRANT_PREFIX_REVERTED_MARKER = "config_access_prefix_rewrite_reverted"
GRANT_PREFIX_REVERTED_EVENT = "config_access_grants_reverted"
_BELL_MESSAGE_LIMIT = 4000


def _grant_matches(client_name: str, grant: str) -> bool:
    """Exact name, plan-style ``base-N``, or explicit prefix with trailing ``*``."""
    name = client_name.lower()
    g = (grant or "").strip().lower()
    if not g:
        return False
    if g.endswith("*"):
        prefix = g[:-1]
        return bool(prefix) and name.startswith(prefix)
    if name == g:
        return True
    # Grant ``ivan`` covers ``ivan-2`` … ``ivan-20`` (provisioning plan names), not ``ivanov``.
    match = _BASE_N_RE.fullmatch(name)
    if match and match.group(1) == g:
        try:
            return 2 <= int(match.group(2)) <= 20
        except ValueError:
            return False
    return False


def get_user_config_grants(db: Session, user_id: int) -> list[str]:
    rows = db.query(UserConfigAccess).filter_by(user_id=user_id).all()
    return [r.config_group for r in rows if (r.config_group or "").strip()]


def matches_user_config_grant(db: Session, user_id: int, client_name: str) -> bool:
    grants = get_user_config_grants(db, user_id)
    if not grants:
        return False
    return any(_grant_matches(client_name, g) for g in grants)


def can_view_config(user: User, config: VpnConfig, db: Session) -> bool:
    if user.role == UserRole.admin:
        return True
    if config.owner_id == user.id:
        return True
    return matches_user_config_grant(db, user.id, config.client_name)


def is_config_owner(user: User, config: VpnConfig) -> bool:
    """Admin always True; else owner. Does NOT check can_manage_configs (portal uses this)."""
    if user.role == UserRole.admin:
        return True
    return config.owner_id == user.id


def can_mutate_config(user: User, config: VpnConfig) -> bool:
    """Admin always True; else owner AND can_manage_configs."""
    if user.role == UserRole.admin:
        return True
    if not is_config_owner(user, config):
        return False
    return bool(getattr(user, "can_manage_configs", False))


def list_accessible_configs(db: Session, user: User, query_base) -> list[VpnConfig]:
    """Filter a VpnConfig query to configs the user may view."""
    if user.role == UserRole.admin:
        return query_base.order_by(VpnConfig.created_at.desc()).all()
    grants = get_user_config_grants(db, user.id)
    configs = query_base.order_by(VpnConfig.created_at.desc()).all()
    if not grants:
        return [c for c in configs if c.owner_id == user.id]
    return [c for c in configs if c.owner_id == user.id or can_view_config(user, c, db)]


def accessible_client_names(db: Session, user: User, *, node_id: int | None = None) -> set[str] | None:
    """Return None for admin (unrestricted). Otherwise owned ∪ grant-matched names on node."""
    if user.role == UserRole.admin:
        return None
    from app.services.self_service import get_owned_client_names

    owned = get_owned_client_names(db, user, node_id=node_id)
    grants = get_user_config_grants(db, user.id)
    if not grants:
        return owned

    query = db.query(VpnConfig.client_name)
    if node_id is not None:
        query = query.filter(VpnConfig.node_id == node_id)
    query = query.filter(VpnConfig.ha_primary_config_id.is_(None))
    names = {name for (name,) in query.all() if name}
    granted = {n for n in names if any(_grant_matches(n, g) for g in grants)}
    return owned | granted


def set_user_config_access(db: Session, user_id: int, config_groups: list[str]) -> None:
    db.query(UserConfigAccess).filter_by(user_id=user_id).delete()
    seen: set[str] = set()
    for raw in config_groups:
        group = (raw or "").strip()
        if not group or group.lower() in seen:
            continue
        seen.add(group.lower())
        db.add(UserConfigAccess(user_id=user_id, config_group=group))
    db.commit()


def migrate_grants_to_explicit_prefix(db: Session) -> int:
    """One-shot marker: grants keep exact + ``base-N`` access, they are not rewritten.

    2.27.0/2.27.1 rewrote every plain grant into ``name*``, which widened access
    (``ivan*`` matched ``ivanov``) and contradicted :func:`_grant_matches`. The current
    matcher already covers ``ivan``, ``ivan-2``…``ivan-20``, so only the marker is set;
    :func:`revert_grant_prefix_rewrite` narrows installs that ran the old rewrite.
    The return value is kept for the startup log and is always 0.
    """
    from app.services.app_setting_store import _get_setting, _set_setting

    if _get_setting(db, GRANT_PREFIX_MARKER, "") == "1":
        return 0
    _set_setting(db, GRANT_PREFIX_MARKER, "1")
    db.commit()
    return 0


def revert_grant_prefix_rewrite(db: Session) -> int:
    """Counter-step for grants rewritten into ``name*`` by 2.27.0/2.27.1 — runs once.

    Must run before :func:`migrate_grants_to_explicit_prefix`: the old rewrite set the
    same marker this function reads to recognise an install that needs narrowing. When
    the marker is absent the rewrite never ran here, so an admin's explicit ``*`` stays.
    Each ``name*`` becomes ``name``; an identical plain grant of the same user wins and
    the prefix row is dropped. One bell row lists user + old → new so an intentional
    prefix can be restored from the panel.
    """
    from app.services.app_setting_store import _get_setting, _set_setting

    if _get_setting(db, GRANT_PREFIX_REVERTED_MARKER, "") == "1":
        return 0
    if _get_setting(db, GRANT_PREFIX_MARKER, "") != "1":
        _set_setting(db, GRANT_PREFIX_REVERTED_MARKER, "1")
        db.commit()
        return 0

    rows = db.query(UserConfigAccess).all()
    existing: dict[int, set[str]] = {}
    for row in rows:
        existing.setdefault(row.user_id, set()).add((row.config_group or "").strip().casefold())

    changed: list[tuple[int, str, str]] = []
    for row in rows:
        group = (row.config_group or "").strip()
        if not group.endswith("*"):
            continue
        target = group[:-1].strip()
        if not target:
            continue  # bare ``*`` grants nothing; leave it for the admin
        user_id = row.user_id
        if target.casefold() in existing.get(user_id, set()):
            db.delete(row)
        else:
            row.config_group = target
            existing.setdefault(user_id, set()).add(target.casefold())
        changed.append((user_id, group, target))

    _set_setting(db, GRANT_PREFIX_REVERTED_MARKER, "1")
    db.commit()
    if changed:
        logger.info("Config ACL: grants reverted from name* to plain names: %s", changed)
        _notify_grant_prefix_reverted(db, changed)
    return len(changed)


def _notify_grant_prefix_reverted(db: Session, changed: list[tuple[int, str, str]]) -> None:
    """One bell row: which prefix grants were narrowed, so the admin can restore them."""
    from app.services.admin_panel_notifications import write_admin_panel_notification

    user_ids = {user_id for user_id, _, _ in changed}
    usernames = {
        user.id: user.username
        for user in db.query(User).filter(User.id.in_(user_ids)).all()
    }
    by_user: dict[int, list[str]] = {}
    for user_id, old, new in changed:
        by_user.setdefault(user_id, []).append(f"{old} → {new}")

    header = (
        "Гранты, переписанные прошлым обновлением в вид «имя*», возвращены к точным именам: "
        "«имя» снова покрывает имя и имя-2…имя-20, но не чужие имена вроде ivanov."
    )
    footer = (
        "Если префиксный доступ был нужен специально, добавьте грант со звёздочкой заново "
        "в карточке пользователя."
    )
    lines = [
        f"{usernames.get(user_id) or f'ID {user_id}'}: {', '.join(entries)}"
        for user_id, entries in by_user.items()
    ]
    kept: list[str] = []
    size = len(header) + len(footer)
    for line in lines:
        if size + len(line) + 1 > _BELL_MESSAGE_LIMIT:
            break
        kept.append(line)
        size += len(line) + 1
    omitted = len(lines) - len(kept)
    message = "\n".join([header, *kept])
    if omitted:
        message += f"\n… и ещё {omitted} — полный список в журнале панели."
    message += f"\n{footer}"

    write_admin_panel_notification(
        db,
        event_type=GRANT_PREFIX_REVERTED_EVENT,
        title="Гранты доступа к конфигам сужены",
        message=message,
        level="warning",
    )
