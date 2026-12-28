"""Carry what belongs to a client, not to a server, when an HA group gets another primary node."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import (
    AmneziaWg2AccessPolicy,
    ClientPortalToken,
    ConfigTag,
    Node,
    OpenVpnAccessPolicy,
    User,
    UserRole,
    VpnConfig,
    VpnConfigTagLink,
    VpnType,
    WgAccessPolicy,
)
from app.services.node_sync.replicate import copy_primary_config_fields
from app.services.policy_import import copy_single_client_policy

_POLICY_MODELS = {
    VpnType.openvpn: OpenVpnAccessPolicy,
    VpnType.wireguard: WgAccessPolicy,
    VpnType.amneziawg2: AmneziaWg2AccessPolicy,
}


def _configs_by_client(db: Session, node_id: int) -> dict[tuple[str, object], VpnConfig]:
    return {
        (config.client_name, config.vpn_type): config
        for config in db.query(VpnConfig).filter(VpnConfig.node_id == node_id).all()
    }


def carry_client_data_to_new_primary(db: Session, old_node_id: int, new_node_id: int) -> None:
    """Owners, blocks, terms, tags and portal links of the clients that exist on both nodes. No commit."""
    old_configs = _configs_by_client(db, old_node_id)
    new_configs = _configs_by_client(db, new_node_id)
    shared = [(old_configs[key], config) for key, config in new_configs.items() if key in old_configs]
    # A full sync in manual mode gives every client of the replica to this account.
    import_owner = db.query(User).filter(User.role == UserRole.admin).first()
    for old, new in shared:
        if import_owner is not None and new.owner_id == import_owner.id:
            description = new.description
            copy_primary_config_fields(new, old)
            new.description = old.description or description
    _copy_policies(db, [old for old, _new in shared], old_node_id, new_node_id)
    _move_tags(db, shared, old_node_id, new_node_id)
    _move_portal_links(db, {name for name, _type in new_configs}, old_node_id, new_node_id)
    db.flush()


def _copy_policies(db: Session, configs: list[VpnConfig], old_node_id: int, new_node_id: int) -> None:
    """Blocks, terms and limits; the periodic policy check applies them on the new primary."""
    old_node, new_node = db.get(Node, old_node_id), db.get(Node, new_node_id)
    restricted = {
        vpn_type: {name.lower() for (name,) in db.query(model.client_name).filter(model.node_id == old_node_id)}
        for vpn_type, model in _POLICY_MODELS.items()
    }
    for config in configs:
        if config.client_name.lower() in restricted[config.vpn_type]:
            copy_single_client_policy(db, old_node, new_node, config.client_name, vpn_type=config.vpn_type)


def _move_tags(db: Session, shared: list[tuple[VpnConfig, VpnConfig]], old_node_id: int, new_node_id: int) -> None:
    tags = {tag.name: tag for tag in db.query(ConfigTag).filter(ConfigTag.node_id == new_node_id)}
    target_by_old_id: dict[int, ConfigTag] = {}
    for tag in db.query(ConfigTag).filter(ConfigTag.node_id == old_node_id).all():
        target = tags.get(tag.name)
        if target is None:
            target = ConfigTag(node_id=new_node_id, name=tag.name, color=tag.color)
            db.add(target)
        target_by_old_id[tag.id] = target
    db.flush()
    for old, new in shared:
        present = {link.tag_id for link in new.tag_links}
        for link in list(old.tag_links):
            target = target_by_old_id.get(link.tag_id)
            if target is not None and target.id not in present:
                db.add(VpnConfigTagLink(vpn_config_id=new.id, tag_id=target.id))
                present.add(target.id)


def _move_portal_links(db: Session, client_names: set[str], old_node_id: int, new_node_id: int) -> None:
    """The link a client already has must open the new primary; one active link per client and node."""
    active = db.query(ClientPortalToken).filter(ClientPortalToken.revoked_at.is_(None))
    taken = {row.client_name for row in active.filter(ClientPortalToken.node_id == new_node_id)}
    for row in active.filter(ClientPortalToken.node_id == old_node_id).all():
        if row.client_name in client_names and row.client_name not in taken:
            row.node_id = new_node_id
