"""Assign VpnConfig.owner_id with the same side effects as admin PATCH / bulk change_owner."""

from __future__ import annotations

import secrets
from datetime import datetime

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_password_hash
from app.models import User, UserRole, VpnConfig
from app.schemas import UserFromExistingCreate
from app.services.client_portal import revoke_client_portal_links
from app.services.node_sync.client_sync import maybe_replicate_config_metadata
from app.services.password_policy import validate_password
from app.services.self_service import password_change_required_on_admin_set
from app.services.user_blocks import apply_owner_block_to_config
from app.services.user_identity_conflict import assert_telegram_id_available, pending_deletion_conflict
from app.services.user_subscription import apply_new_owner_access_until, get_user_access_until


Moved = list[tuple[VpnConfig, datetime | None]]


def assign_client_owner(db: Session, *, config: VpnConfig, new_owner: User) -> Moved:
    """Give the client to another user together with every protocol of the same name on the node.

    A portal link, traffic and status are looked up by the client name, so its protocols have one owner.
    The caller commits and passes the result (configs with the previous owner's term) to ``apply_new_owner``.
    """
    if config.ha_primary_config_id is not None:
        raise ValueError("Можно назначать только primary-конфиг (не HA-реплику)")
    same_name = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == config.node_id,
            VpnConfig.ha_primary_config_id.is_(None),
            func.lower(VpnConfig.client_name) == config.client_name.lower(),
        )
        .all()
    )
    moved: Moved = []
    for item in same_name:
        if item.owner_id == new_owner.id:
            continue
        previous = db.get(User, item.owner_id) if item.owner_id else None
        moved.append((item, get_user_access_until(previous) if previous is not None else None))
        item.owner_id = new_owner.id
        revoke_client_portal_links(db, node_id=item.node_id, client_name=item.client_name)
    return moved


def apply_new_owner(db: Session, moved: Moved, *, actor: str) -> None:
    """Give handed-over clients the term and the blocks of their new owner; commits."""
    for item, previous_until in moved:
        maybe_replicate_config_metadata(db, node_id=item.node_id, primary_config=item)
        apply_new_owner_access_until(db, item, previous_until=previous_until, actor=actor)
        apply_owner_block_to_config(db, item, actor=actor)


def hand_over_client(db: Session, *, config: VpnConfig, new_owner: User, actor: str) -> None:
    moved = assign_client_owner(db, config=config, new_owner=new_owner)
    db.commit()
    apply_new_owner(db, moved, actor=actor)


def create_user_from_existing(
    db: Session,
    *,
    payload: UserFromExistingCreate,
    actor: User,
) -> User:
    existing = db.query(User).filter(User.username == payload.username).first()
    if existing is not None:
        if existing.provision_state == "pending_deletion":
            raise pending_deletion_conflict(existing, actor, what="Имя пользователя")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="Пользователь уже существует")

    ids = list(dict.fromkeys(payload.config_ids))  # stable unique
    if not ids:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="Выберите хотя бы один конфиг: абонент без конфигов не создаётся",
        )

    if not payload.panel_login_enabled:
        password = payload.password or secrets.token_urlsafe(24)
    else:
        if not payload.password:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail="Пароль обязателен, когда вход в панель включён",
            )
        password = payload.password
    # A generated password is strong enough, but it may contain no digits at all.
    if payload.password:
        validate_password(password, username=payload.username)

    configs: list[VpnConfig] = []
    for cid in ids:
        cfg = db.query(VpnConfig).filter(VpnConfig.id == cid).first()
        if cfg is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=f"Конфиг {cid} не найден")
        if cfg.ha_primary_config_id is not None:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                detail=f"Конфиг {cid} — HA-реплика; укажите primary",
            )
        configs.append(cfg)

    assert_telegram_id_available(db, payload.telegram_id)

    user = User(
        username=payload.username,
        password_hash=get_password_hash(password),
        role=UserRole.user,
        panel_login_enabled=payload.panel_login_enabled,
        client_base_name=None,
        access_until=payload.access_until,
        config_quota=payload.config_quota,
        telegram_id=(payload.telegram_id or "").strip() or None,
        provision_state="unmanaged",
        must_change_password=password_change_required_on_admin_set(db),
        is_active=True,
    )
    db.add(user)
    db.flush()  # get user.id

    moved: Moved = []
    for cfg in configs:
        moved.extend(assign_client_owner(db, config=cfg, new_owner=user))
    if payload.config_quota and len(moved) > payload.config_quota:
        db.rollback()
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail=f"Квота меньше числа привязываемых конфигов ({len(moved)}): протоколы одного имени переходят вместе",
        )
    db.commit()
    apply_new_owner(db, moved, actor=actor.username)
    db.refresh(user)

    return user
