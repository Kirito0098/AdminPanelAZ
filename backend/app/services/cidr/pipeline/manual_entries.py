"""CIDRs typed in by the user, kept apart from the provider pool and the built files.

A refresh replaces the whole pool and a build overwrites ``custom-ips.txt`` with a list cut to
the route limit, so neither may be the only copy of what the user entered.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

from app.models import ProviderManualCidr
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.cidr.pipeline.provider_sources import CUSTOM_PROVIDER_KEY

# Text of custom-ips.txt as the panel last read or wrote it: a difference is an edit by the user.
CUSTOM_LIST_SEEN_KEY = "cidr_custom_list_seen"


def list_manual_cidrs(db, provider_key: str) -> list[str]:
    rows = (
        db.query(ProviderManualCidr.cidr)
        .filter(ProviderManualCidr.provider_key == provider_key)
        .order_by(ProviderManualCidr.id)
        .all()
    )
    return [row.cidr for row in rows]


def store_manual_cidrs(db, provider_key: str, cidrs: Iterable[str]) -> None:
    """Make the stored set equal to ``cidrs``; the caller commits."""
    wanted = dict.fromkeys(cidrs)
    current = set(list_manual_cidrs(db, provider_key))
    for row in db.query(ProviderManualCidr).filter(ProviderManualCidr.provider_key == provider_key).all():
        if row.cidr not in wanted:
            db.delete(row)
    db.add_all(ProviderManualCidr(provider_key=provider_key, cidr=cidr) for cidr in wanted if cidr not in current)
    db.flush()


def parse_list(text: str) -> list[str]:
    from app.services.cidr.pipeline.db_service import _parse_custom_provider_text

    return [item["cidr"] for item in _parse_custom_provider_text(text)[0]]


def apply_list_edit(current: Iterable[str], before: str, after: str) -> list[str]:
    """Repeat on ``current`` what the user changed between two versions of the file.

    The file may be a build result, cut to the limit and with neighbours merged, so an entry
    missing from it was not necessarily deleted, and a deleted line may cover several entries.
    """
    old, new = parse_list(before), parse_list(after)
    removed = [ipaddress.ip_network(cidr) for cidr in set(old) - set(new)]
    kept = [
        cidr
        for cidr in current
        if not removed or not any(ipaddress.ip_network(cidr).subnet_of(net) for net in removed)
    ]
    known = set(old)
    return list(dict.fromkeys([*kept, *(cidr for cidr in new if cidr not in known)]))


def custom_entries(db, cidr_db, file_text: str | None) -> list[str]:
    """The user's own list with unseen edits of the file applied. Writes nothing."""
    from app.cidr_models import ProviderCidr

    current = list_manual_cidrs(db, CUSTOM_PROVIDER_KEY)
    seen = _get_setting(db, CUSTOM_LIST_SEEN_KEY, None)
    if seen is None:
        # First run after an update: entries lived only in the pool and in the file.
        pool = cidr_db.query(ProviderCidr.cidr).filter(ProviderCidr.provider_key == CUSTOM_PROVIDER_KEY).all()
        return list(dict.fromkeys([*current, *(row.cidr for row in pool), *parse_list(file_text or "")]))
    if file_text is None or file_text == seen:
        return current
    return apply_list_edit(current, seen, file_text)


def sync_custom_list(db, cidr_db, file_text: str | None = None) -> list[str]:
    """Store ``custom_entries``; reads the file on the controller when no text is given."""
    if file_text is None:
        file_text = read_custom_list()
    entries = custom_entries(db, cidr_db, file_text)
    store_manual_cidrs(db, CUSTOM_PROVIDER_KEY, entries)
    if file_text is not None or _get_setting(db, CUSTOM_LIST_SEEN_KEY, None) is None:
        _set_setting(db, CUSTOM_LIST_SEEN_KEY, file_text or "")
    db.commit()
    return entries


def read_custom_list() -> str | None:
    from app.services.cidr.pipeline.db_service import _custom_provider_list_path

    try:
        return _custom_provider_list_path().read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


def remember_custom_list(db, text: str) -> None:
    """The panel itself wrote ``text`` to the file (build, rollback): not a user edit."""
    _set_setting(db, CUSTOM_LIST_SEEN_KEY, text, commit=True)
