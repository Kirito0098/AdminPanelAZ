"""Write once on a fresh panel/agent install; never infer installation values on upgrade."""

import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

INSTALL_FILE = Path(__file__).resolve().parents[3] / ".runtime" / "openvpn-install.json"


def read_install() -> dict | None:
    try:
        record = json.loads(INSTALL_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def capture_install(adapter) -> None:
    if INSTALL_FILE.exists():
        return
    state = adapter.get_openvpn_tuning()
    values = {key: state.get(key) for key in ("mtu_openvpn", "mtu_wireguard", "dco")}
    if not state.get("confs") and values["mtu_wireguard"] is None:
        return
    record = {"values": values, "captured_at": datetime.now(UTC).replace(tzinfo=None).isoformat()}
    INSTALL_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=INSTALL_FILE.parent, mode="w", encoding="utf-8") as temp:
        json.dump(record, temp)
        temp.flush()
        try:
            INSTALL_FILE.hardlink_to(temp.name)
        except FileExistsError:
            pass  # Another installer published the first complete record.


if __name__ == "__main__":
    from app.services.node_adapter import LocalNodeAdapter

    capture_install(LocalNodeAdapter())
