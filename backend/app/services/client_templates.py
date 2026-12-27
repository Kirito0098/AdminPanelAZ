"""Client template CRUD and apply (one-click create)."""

from __future__ import annotations

import logging

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import ClientTemplate, Node, User, UserRole, VpnConfig, VpnType
from app.services.access_policy import AccessPolicyService, reapply_wireguard_blocks
from app.services.awg2 import require_awg2_installed
from app.services.client_names import validate_new_client_name
from app.services.client_portal import cleanup_deleted_client_records
from app.services.config_provisioning import inherit_owner_access_restrictions
from app.services.feature_guards import FeatureToggleService, require_vpn_type
from app.services.node_manager import get_active_adapter, get_active_node, get_node_antizapret_path
from app.services.node_sync.client_sync import enqueue_maybe_replicate_create, purge_ha_shadow_configs
from app.services.node_sync.policy_sync import maybe_replicate_policy_op
from app.services.openvpn_cert import refresh_config_cert_expiry
from app.services.openvpn_profile_repair import finalize_openvpn_profiles_after_add
from app.services.profile_delivery import load_node_remote_hosts
from app.services.traffic.maintenance import purge_traffic_history_for_reused_name
from app.services.traffic_limit import parse_traffic_limit_bytes, parse_traffic_limit_period_days

logger = logging.getLogger(__name__)

# Explicit null means "clear the value" for these template columns: the API update path sends only
# the fields the admin changed, so a None here is a decision, not a missing value.
_CLEARABLE_TEMPLATE_FIELDS = frozenset(
    {
        "cert_expire_days",
        "traffic_limit_value",
        "traffic_limit_unit",
        "traffic_limit_period_days",
        "description_template",
    }
)

TRAFFIC_LIMIT_PARTIAL = "Лимит трафика в шаблоне задан не полностью: укажите значение и единицу"
TRAFFIC_LIMIT_APPLY_FAILED = "Не удалось применить лимит трафика — конфиг не создан"


def list_templates(db: Session, node_id: int) -> list[ClientTemplate]:
    return (
        db.query(ClientTemplate)
        .filter(ClientTemplate.node_id == node_id)
        .order_by(ClientTemplate.sort_order.asc(), ClientTemplate.name.asc())
        .all()
    )


def get_template(db: Session, node_id: int, template_id: int) -> ClientTemplate | None:
    return (
        db.query(ClientTemplate)
        .filter(ClientTemplate.node_id == node_id, ClientTemplate.id == template_id)
        .first()
    )


def create_template(db: Session, node_id: int, **fields) -> ClientTemplate:
    name = str(fields.get("name") or "").strip()
    if not name:
        raise ValueError("Имя шаблона не может быть пустым")
    conflict = (
        db.query(ClientTemplate)
        .filter(
            ClientTemplate.node_id == node_id,
            func.trim(ClientTemplate.name) == name,
        )
        .first()
    )
    if conflict:
        raise ValueError("Шаблон с таким именем уже существует")
    fields["name"] = name
    row = ClientTemplate(node_id=node_id, is_builtin=False, **fields)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def update_template(db: Session, template: ClientTemplate, **fields) -> ClientTemplate:
    if "name" in fields and fields["name"] is not None:
        name = str(fields["name"]).strip()
        if not name:
            raise ValueError("Имя шаблона не может быть пустым")
        conflict = (
            db.query(ClientTemplate)
            .filter(
                ClientTemplate.node_id == template.node_id,
                func.trim(ClientTemplate.name) == name,
                ClientTemplate.id != template.id,
            )
            .first()
        )
        if conflict:
            raise ValueError("Шаблон с таким именем уже существует")
        template.name = name
        del fields["name"]
    # Clearing one half of the traffic limit clears the other, so a template never keeps a half limit.
    for cleared, partner in (
        ("traffic_limit_value", "traffic_limit_unit"),
        ("traffic_limit_unit", "traffic_limit_value"),
    ):
        if fields.get(cleared, True) is None and partner not in fields:
            fields[partner] = None
    limit_value = fields.get("traffic_limit_value", template.traffic_limit_value)
    limit_unit = fields.get("traffic_limit_unit", template.traffic_limit_unit)
    if bool(limit_value) != bool((limit_unit or "").strip()):
        raise ValueError(TRAFFIC_LIMIT_PARTIAL)
    for key, value in fields.items():
        if value is not None or key in _CLEARABLE_TEMPLATE_FIELDS:
            setattr(template, key, value)
    db.commit()
    db.refresh(template)
    return template


def delete_template(db: Session, template: ClientTemplate) -> None:
    if template.is_builtin:
        raise ValueError("Встроенный шаблон нельзя удалить")
    db.delete(template)
    db.commit()


def _delete_client_on_node(adapter, vpn_type: VpnType, client_name: str) -> None:
    if vpn_type == VpnType.openvpn:
        adapter.delete_openvpn_client(client_name)
    elif vpn_type == VpnType.amneziawg2:
        adapter.awg2_delete_client(client_name)
    else:
        adapter.delete_wireguard_client(client_name)


def _rollback_created_config(db: Session, adapter, config: VpnConfig) -> bool:
    """Undo a config created by ``apply_template`` when a later step failed.

    Returns ``False`` when the node client could not be removed and therefore stays on the node.
    The database row goes first: the panel must not keep a config the user was told was not created.
    """
    config_id = config.id
    client_name = config.client_name
    vpn_type = config.vpn_type
    node_id = config.node_id
    db.rollback()
    row = db.get(VpnConfig, config_id)
    if row is not None:
        purge_ha_shadow_configs(db, config_id)
        db.delete(row)
        cleanup_deleted_client_records(db, row)
        db.commit()
    try:
        _delete_client_on_node(adapter, vpn_type, client_name)
        if vpn_type == VpnType.wireguard:
            reapply_wireguard_blocks(db, db.get(Node, node_id), adapter)
        return True
    except Exception as exc:  # noqa: BLE001 — the limit error is the one to report; the leftover client is logged
        logger.warning(
            "apply template rollback: could not delete client %s on node %s: %s",
            client_name,
            node_id,
            exc,
        )
        return False


def apply_template(
    db: Session,
    template: ClientTemplate,
    *,
    client_name: str,
    owner_id: int,
    actor: User,
    feature_service: FeatureToggleService,
) -> VpnConfig:
    require_vpn_type(template.vpn_type.value, service=feature_service)

    node = get_active_node(db)
    if template.node_id != node.id:
        raise ValueError("Шаблон принадлежит другому узлу")

    existing = (
        db.query(VpnConfig)
        .filter(
            VpnConfig.node_id == node.id,
            VpnConfig.client_name == client_name,
            VpnConfig.vpn_type == template.vpn_type,
        )
        .first()
    )
    if existing:
        raise ValueError("Конфигурация уже существует")
    validate_new_client_name(db, node_id=node.id, client_name=client_name, owner_id=owner_id)

    owner = db.query(User).filter(User.id == owner_id).first()
    if not owner:
        raise ValueError("Владелец не найден")
    if actor.role != UserRole.admin and owner_id != actor.id:
        raise ValueError("Недостаточно прав для назначения владельца")

    adapter = get_active_adapter(db)
    # Parse the template limit before anything is created on the node, so a broken template value
    # fails with its own message and leaves no side effects behind.
    limit_bytes: int | None = None
    period_days: int | None = None
    if bool(template.traffic_limit_value) != bool((template.traffic_limit_unit or "").strip()):
        raise ValueError(TRAFFIC_LIMIT_PARTIAL)
    if template.traffic_limit_value and template.traffic_limit_unit:
        limit_bytes = parse_traffic_limit_bytes(
            template.traffic_limit_value,
            template.traffic_limit_unit,
        )
        period_days = parse_traffic_limit_period_days(template.traffic_limit_period_days)
    cert_days = template.cert_expire_days or 3650
    if template.vpn_type == VpnType.openvpn:
        adapter.add_openvpn_client(client_name, cert_days)
        finalize_openvpn_profiles_after_add(
            adapter,
            client_names=[client_name],
            hosts=load_node_remote_hosts(db, node.id),
        )
    elif template.vpn_type == VpnType.amneziawg2:
        require_awg2_installed(adapter)
        adapter.awg2_add_client(client_name)
    else:
        adapter.add_wireguard_client(client_name)

    config = VpnConfig(
        node_id=node.id,
        client_name=client_name,
        vpn_type=template.vpn_type,
        owner_id=owner_id,
        cert_expire_days=cert_days if template.vpn_type == VpnType.openvpn else None,
        description=template.description_template,
    )
    refresh_config_cert_expiry(config, adapter)
    purge_traffic_history_for_reused_name(db, node_id=node.id, client_name=client_name)
    db.add(config)
    db.commit()
    if template.vpn_type == VpnType.wireguard:
        reapply_wireguard_blocks(db, node, adapter)
    db.refresh(config)

    if limit_bytes is not None:
        svc = AccessPolicyService(
            db,
            antizapret_path=get_node_antizapret_path(db),
            node_id=node.id,
            adapter=adapter,
        )
        try:
            if template.vpn_type == VpnType.openvpn:
                svc.openvpn_set_traffic_limit(
                    client_name,
                    limit_bytes,
                    period_days=period_days,
                    actor=actor.username,
                )
            elif template.vpn_type == VpnType.amneziawg2:
                svc.awg2_set_traffic_limit(
                    client_name,
                    limit_bytes,
                    period_days=period_days,
                    actor=actor.username,
                )
            else:
                svc.wg_set_traffic_limit(
                    client_name,
                    limit_bytes,
                    period_days=period_days,
                    actor=actor.username,
                )
        except Exception as exc:  # noqa: BLE001 — a failed limit must not leave a limit-free config behind
            removed = _rollback_created_config(db, adapter, config)
            detail = TRAFFIC_LIMIT_APPLY_FAILED
            if not removed:
                detail = f"{detail}; клиент остался на узле — удалите его вручную"
            raise ValueError(detail) from exc

    inherit = inherit_owner_access_restrictions(
        db,
        config,
        actor=actor,
        node=node,
        adapter=adapter,
        antizapret_path=get_node_antizapret_path(db),
    )
    if inherit.get("warning"):
        logger.warning("apply template: %s", inherit["warning"])

    enqueue_maybe_replicate_create(
        db,
        node_id=node.id,
        primary_config=config,
        created_by_username=actor.username,
    )
    if limit_bytes is not None:
        maybe_replicate_policy_op(
            db,
            node_id=node.id,
            client_name=client_name,
            vpn_type=template.vpn_type,
            op="set_traffic_limit",
            actor=actor.username,
            limit_bytes=limit_bytes,
            period_days=period_days,
        )

    return config
