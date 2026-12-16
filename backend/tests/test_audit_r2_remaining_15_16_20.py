"""Regression tests for r2 findings 15 (empty OpenVPN profiles), 16 (temp-ban race), 20 (runtime re-block errors)."""

from __future__ import annotations

import io
import tarfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app.models import AmneziaWg2AccessPolicy, Node, NodeStatus, OpenVpnAccessPolicy, WgAccessPolicy
from app.services import openvpn_buffer_guard as guard
from app.services.access_policy import AccessPolicyService
from app.services.antizapret import AntiZapretService
from app.services.node_sync import vpn_state_sync


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _node(db) -> Node:
    node = Node(
        name="node",
        host="127.0.0.1",
        port=9100,
        api_key_hash="h",
        api_key_encrypted="e",
        status=NodeStatus.online,
        is_local=True,
        node_kind="vpn",
        node_metadata="{}",
    )
    db.add(node)
    db.commit()
    db.refresh(node)
    return node


# --- finding 15: empty OpenVPN/WG profile archives clear replicas -----------


def _empty_tar_gz() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz"):
        pass
    return buffer.getvalue()


def _service_with_profiles(tmp_path: Path) -> AntiZapretService:
    service = AntiZapretService(base_path=tmp_path / "antizapret")
    for sub, name in (("openvpn", "a.ovpn"), ("wireguard", "a.conf"), ("amneziawg", "a.conf")):
        path = service.client_dir / sub / "vpn" / name
        path.parent.mkdir(parents=True)
        path.write_text(f"old-{sub}")
    return service


def _tree(root: Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): p.read_text()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.mark.parametrize(
    ("method", "subdirs"),
    [
        pytest.param("import_openvpn_client_profiles_archive", ("openvpn",), id="openvpn"),
        pytest.param("import_wireguard_client_profiles_archive", ("wireguard", "amneziawg"), id="wireguard"),
    ],
)
def test_agent_empty_profiles_archive_clears_target_dirs(tmp_path, method, subdirs):
    service = _service_with_profiles(tmp_path)

    getattr(service, method)(_empty_tar_gz())

    tree = _tree(service.client_dir)
    for sub in subdirs:
        assert not any(key.startswith(f"{sub}/") for key in tree), tree
    for sub in {"openvpn", "wireguard", "amneziawg"} - set(subdirs):
        assert tree[f"{sub}/vpn/" + ("a.ovpn" if sub == "openvpn" else "a.conf")] == f"old-{sub}"


@pytest.mark.parametrize("client_name", [None, "alice"])
def test_copy_openvpn_profiles_empty_primary_clears_replica(tmp_path, client_name):
    primary = AntiZapretService(base_path=tmp_path / "primary")
    replica = AntiZapretService(base_path=tmp_path / "replica")
    old = replica.client_dir / "openvpn" / "antizapret" / "antizapret-alice.ovpn"
    old.parent.mkdir(parents=True)
    old.write_text("stale-profile")

    vpn_state_sync.copy_openvpn_profiles_from_primary(primary, replica, client_name=client_name)

    assert not list(replica.client_dir.rglob("*.ovpn"))


def test_copy_openvpn_profiles_zero_byte_archive_clears_when_primary_has_no_clients():
    primary = MagicMock()
    replica = MagicMock()
    primary.export_openvpn_client_profiles_archive.return_value = b""
    primary.list_openvpn_clients.return_value = []

    vpn_state_sync.copy_openvpn_profiles_from_primary(primary, replica)

    archive = replica.import_openvpn_client_profiles_archive.call_args.args[0]
    assert archive
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        assert not [member for member in tar.getmembers() if member.isfile()]


def test_copy_openvpn_profiles_zero_byte_archive_with_primary_clients_still_raises():
    primary = MagicMock()
    replica = MagicMock()
    primary.export_openvpn_client_profiles_archive.return_value = b""
    primary.list_openvpn_clients.return_value = ["alice"]

    with pytest.raises(RuntimeError, match="Пустой архив OpenVPN-профилей"):
        vpn_state_sync.copy_openvpn_profiles_from_primary(primary, replica)

    replica.import_openvpn_client_profiles_archive.assert_not_called()


# --- finding 16: buffer guard temp ban uses the per-node banned_clients lock -


class _InterleavingAdapter:
    """Both readers enter read_config_file before either writes when unserialized."""

    def __init__(self) -> None:
        self.content = ""
        self.guard = threading.Lock()
        self.reads = 0
        self.two_reads = threading.Event()

    def read_config_file(self, _filename: str) -> str:
        with self.guard:
            snapshot = self.content
            self.reads += 1
            first = self.reads == 1
            if not first:
                self.two_reads.set()
        if first:
            self.two_reads.wait(timeout=0.3)
        return snapshot

    def write_config_file(self, _filename: str, content: str) -> None:
        with self.guard:
            self.content = content

    def ensure_openvpn_ban_check(self) -> None:
        return None

    def banned(self) -> set[str]:
        return {line for line in self.content.splitlines() if line.strip()}


def test_concurrent_temp_bans_keep_both_clients(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCESS_POLICY_LOCK_DIR", str(tmp_path))
    node = SimpleNamespace(id=1, name="node", node_metadata="{}")
    adapter = _InterleavingAdapter()
    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def worker(name: str) -> None:
        try:
            barrier.wait(timeout=3)
            assert guard._apply_temp_ban(MagicMock(), node, adapter, name, 60) is not None
        except Exception as exc:  # noqa: BLE001 - surfaced by assertion below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(name,)) for name in ("alice", "bob")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert errors == []
    assert adapter.banned() == {"alice", "bob"}


def test_temp_ban_and_admin_block_share_banned_clients_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCESS_POLICY_LOCK_DIR", str(tmp_path))
    engine = create_engine(
        f"sqlite:///{tmp_path / 'policy.db'}", connect_args={"check_same_thread": False, "timeout": 10}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    with factory() as setup:
        node = Node(name="node", host="127.0.0.1", port=9100, is_local=False)
        setup.add(node)
        setup.flush()
        setup.add(OpenVpnAccessPolicy(node_id=node.id, client_name="alice"))
        setup.commit()
        node_id = node.id
    adapter = _InterleavingAdapter()
    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def admin_block() -> None:
        session = factory()
        try:
            service = AccessPolicyService(
                session, antizapret_path=tmp_path, node_id=node_id, adapter=adapter
            )
            barrier.wait(timeout=3)
            service.openvpn_permanent_block("alice", actor="admin")
        except Exception as exc:  # noqa: BLE001 - surfaced by assertion below
            errors.append(exc)
        finally:
            session.close()

    temp_node = SimpleNamespace(id=node_id, name="node", node_metadata="{}")

    def temp_ban() -> None:
        try:
            barrier.wait(timeout=3)
            assert guard._apply_temp_ban(MagicMock(), temp_node, adapter, "bob", 60) is not None
        except Exception as exc:  # noqa: BLE001 - surfaced by assertion below
            errors.append(exc)

    threads = [threading.Thread(target=admin_block), threading.Thread(target=temp_ban)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    engine.dispose()

    assert errors == []
    assert adapter.banned() == {"alice", "bob"}


# --- finding 20: runtime re-block errors propagate to callers --------------


@pytest.mark.parametrize("protocol", ["wg", "awg2"])
def test_single_reconcile_raises_when_reapply_batch_has_client_error(db, protocol):
    node = _node(db)
    model = WgAccessPolicy if protocol == "wg" else AmneziaWg2AccessPolicy
    db.add_all(
        [
            model(node_id=node.id, client_name="ivan"),
            model(
                node_id=node.id,
                client_name="other",
                is_permanent_blocked=True,
                block_reason="manual_permanent",
            ),
        ]
    )
    db.commit()
    adapter = MagicMock()
    service = AccessPolicyService(
        db, antizapret_path=Path("/tmp"), node_id=node.id, adapter=adapter
    )
    if protocol == "wg":
        adapter.unblock_wireguard_client_runtime.return_value = {"success": True}
        adapter.block_wireguard_clients_runtime.return_value = {
            "other": {
                "success": False,
                "error_count": 1,
                "errors": [{"stderr": "wg set failed"}],
            }
        }
        with pytest.raises(RuntimeError, match="other") as excinfo:
            service.reconcile_wg("ivan", force_runtime=True)
    else:
        adapter.unblock_awg2_client_runtime.return_value = {"success": True}
        adapter.block_awg2_clients_runtime.return_value = {
            "other": {
                "success": False,
                "error_count": 1,
                "errors": [{"stderr": "awg set failed"}],
            }
        }
        with pytest.raises(RuntimeError, match="other") as excinfo:
            service.reconcile_awg2("ivan", force_runtime=True)

    assert "failed" in str(excinfo.value)


def test_reconcile_all_wg_raises_when_reapply_batch_fails(db, monkeypatch):
    node = _node(db)
    past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
    db.add_all(
        [
            WgAccessPolicy(
                node_id=node.id,
                client_name="expired",
                is_temp_blocked=True,
                block_until=past,
                block_reason="manual_temp",
            ),
            WgAccessPolicy(
                node_id=node.id,
                client_name="other",
                is_permanent_blocked=True,
                block_reason="manual_permanent",
            ),
        ]
    )
    db.commit()
    adapter = MagicMock()
    adapter.unblock_wireguard_client_runtime.return_value = {"success": True}
    adapter.block_wireguard_clients_runtime.return_value = {
        "other": {
            "success": False,
            "error_count": 1,
            "errors": [{"stderr": "wg set failed"}],
        }
    }
    service = AccessPolicyService(
        db, antizapret_path=Path("/tmp"), node_id=node.id, adapter=adapter
    )

    with pytest.raises(RuntimeError, match="other") as excinfo:
        service.reconcile_all_wg_policies(node_id=node.id, apply_runtime=True)

    assert "wg set failed" in str(excinfo.value)


def test_reconcile_all_wg_raises_when_per_client_runtime_fails(db):
    node = _node(db)
    db.add(
        WgAccessPolicy(
            node_id=node.id,
            client_name="blocked",
            is_permanent_blocked=True,
            block_reason="manual_permanent",
        )
    )
    db.commit()
    adapter = MagicMock()
    adapter.block_wireguard_client_runtime.return_value = {
        "success": False,
        "error_count": 1,
        "errors": [{"stderr": "wg set failed"}],
    }
    service = AccessPolicyService(
        db, antizapret_path=Path("/tmp"), node_id=node.id, adapter=adapter
    )

    with pytest.raises(RuntimeError, match="blocked") as excinfo:
        service.reconcile_all_wg_policies(
            node_id=node.id, apply_runtime=True, sync_all_runtime=True
        )

    assert "wg set failed" in str(excinfo.value)


def test_reconcile_all_awg2_raises_when_reapply_batch_fails(db):
    node = _node(db)
    db.add_all(
        [
            AmneziaWg2AccessPolicy(node_id=node.id, client_name="open"),
            AmneziaWg2AccessPolicy(
                node_id=node.id,
                client_name="other",
                is_permanent_blocked=True,
                block_reason="manual_permanent",
            ),
        ]
    )
    db.commit()
    adapter = MagicMock()
    adapter.unblock_awg2_client_runtime.return_value = {"success": True}
    adapter.block_awg2_clients_runtime.return_value = {
        "other": {
            "success": False,
            "error_count": 1,
            "errors": [{"stderr": "awg set failed"}],
        }
    }
    service = AccessPolicyService(
        db, antizapret_path=Path("/tmp"), node_id=node.id, adapter=adapter
    )

    with pytest.raises(RuntimeError, match="other") as excinfo:
        service.reconcile_all_awg2_policies(
            node_id=node.id, apply_runtime=True, sync_all_runtime=True
        )

    assert "awg set failed" in str(excinfo.value)
