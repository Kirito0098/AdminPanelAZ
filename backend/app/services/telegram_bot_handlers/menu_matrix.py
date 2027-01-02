from __future__ import annotations

from collections.abc import Callable

OPERATOR_ACTIONS = frozenset({"summary", "subscribers", "subscriber", "extend30", "extend_confirm", "node_alerts"})
ADMIN_ONLY_ACTIONS = OPERATOR_ACTIONS | frozenset(
    {"requests", "request_card", "inbox", "thread", "settings", "nodes", "hub_nodes", "cidr", "warper", "awg2", "unlock"}
)
ACTION_FEATURE = {
    "node_alerts": "nodes",
    "connect": "qr_downloads",
    "support_history": "user_messaging",
    **dict.fromkeys(("subscribers", "subscriber", "extend30", "extend_confirm"), "user_provisioning"),
    "requests": "user_provisioning",
    "request_card": "user_provisioning",
    "inbox": "user_messaging",
    "thread": "user_messaging",
    "nodes": "nodes",
    "hub_nodes": "nodes",
    "cidr": "routing",
    "warper": "warper",
    "awg2": "awg2",
    "unlock": "unlock_codes",
    "redeem_unlock": "unlock_codes",
    "portal": "client_portal",
    "admin_chat": "user_messaging",
}


def module_key_for(action: str) -> str:
    return ACTION_FEATURE.get(action, action)


def action_available(
    action: str, *, is_admin: bool, feature_on: Callable[[str], bool]
) -> bool:
    if action in ADMIN_ONLY_ACTIONS and not is_admin:
        return False
    key = ACTION_FEATURE.get(action)
    return True if key is None else bool(feature_on(key))
