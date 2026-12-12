"""Remote-host patch and profile delivery must batch their node calls.

Patching remotes on a node with 500 clients used to be one listing plus up to three calls
per file; the listing is batched and the read/patch/write loop runs on the node through one
route when the agent knows it. Delivery asks for WIREGUARD_HOST once per batch, not per file.
"""

from __future__ import annotations

from collections import Counter

from app.services.profile_delivery import (
    patch_openvpn_profiles_on_node,
    read_profile_file_for_delivery,
    read_profile_files_for_delivery,
)

PROFILE_DIR = "/root/antizapret/client/openvpn/antizapret"
WG_DIR = "/root/antizapret/client/wireguard/vpn"
CLIENTS = tuple(f"client{index:02d}" for index in range(50))


def _ovpn(client_name: str) -> str:
    return f"client\nremote 203.0.113.9 1194\nremote 203.0.113.9 1194 tcp\n<cert>\n</cert>\n"


class _Adapter:
    def __init__(self, clients: tuple[str, ...] = CLIENTS, *, with_patch_route: bool = False):
        self.clients = clients
        self.paths = {name: f"{PROFILE_DIR}/antizapret-{name}-(203.0.113.9).ovpn" for name in clients}
        self.written: dict[str, str] = {}
        self.calls: Counter[str] = Counter()
        self.patch_result: dict | None = {"patched": len(clients), "warnings": []}
        self.patch_args: tuple[list[str], list[str]] | None = None
        if with_patch_route:
            self.patch_openvpn_profile_remote_hosts = self._patch_route

    def _patch_route(self, hosts: list[str], paths: list[str]) -> dict | None:
        self.calls["patch_openvpn_profile_remote_hosts"] += 1
        self.patch_args = (list(hosts), list(paths))
        return self.patch_result

    def list_openvpn_clients(self) -> list[str]:
        self.calls["list_openvpn_clients"] += 1
        return list(self.clients)

    def get_profile_files(self, client_name: str, vpn_type) -> list[dict[str, str]]:
        self.calls["get_profile_files"] += 1
        path = self.paths[client_name]
        return [{"path": path, "filename": path.rsplit("/", 1)[-1]}]

    def get_profile_files_batch(self, clients) -> dict[str, list[dict[str, str]]]:
        from app.services.profile_files import profile_files_batch_key

        self.calls["get_profile_files_batch"] += 1
        return {
            profile_files_batch_key(name, vpn_type): [
                {"path": self.paths[name], "filename": self.paths[name].rsplit("/", 1)[-1]}
            ]
            for name, vpn_type in clients
        }

    def read_profile_file(self, path: str) -> str:
        self.calls["read_profile_file"] += 1
        if path in self.written:
            return self.written[path]
        for name, candidate in self.paths.items():
            if candidate == path:
                return _ovpn(name)
        raise AssertionError(f"unknown profile path {path}")

    def write_profile_file(self, path: str, content: str) -> None:
        self.calls["write_profile_file"] += 1
        self.written[path] = content


class _DeliveryAdapter:
    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()
        self.files = {
            f"{WG_DIR}/vpn-alice-wg.conf": "[Interface]\n[Peer]\nEndpoint = 203.0.113.9:52080\n",
            f"{WG_DIR}/vpn-alice-am.conf": "[Interface]\n[Peer]\nEndpoint = 203.0.113.9:41234\n",
            f"{PROFILE_DIR}/antizapret-alice-(203.0.113.9).ovpn": "client\nremote 203.0.113.9 1194\n",
        }

    def read_profile_file(self, path: str) -> str:
        self.calls["read_profile_file"] += 1
        return self.files[path]

    def get_antizapret_settings(self) -> dict[str, str]:
        self.calls["get_antizapret_settings"] += 1
        return {"wireguard_host": "198.51.100.7"}


def test_patch_lists_fifty_clients_in_one_batch_request():
    adapter = _Adapter()

    result = patch_openvpn_profiles_on_node(adapter, ["198.51.100.7"])

    assert adapter.calls["get_profile_files_batch"] == 1
    assert adapter.calls["get_profile_files"] == 0
    assert result["patched"] == len(CLIENTS)


def test_patch_runs_read_modify_write_on_the_node_when_the_route_exists():
    adapter = _Adapter(with_patch_route=True)

    result = patch_openvpn_profiles_on_node(adapter, ["198.51.100.7"])

    assert adapter.calls["patch_openvpn_profile_remote_hosts"] == 1
    assert adapter.calls["read_profile_file"] == 0
    assert adapter.calls["write_profile_file"] == 0
    assert result == {"patched": len(CLIENTS), "warnings": []}
    hosts, paths = adapter.patch_args or ([], [])
    assert hosts == ["198.51.100.7"]
    assert sorted(paths) == sorted(adapter.paths.values())


def test_patch_falls_back_to_per_file_writes_for_agents_without_the_route():
    adapter = _Adapter(with_patch_route=True)
    adapter.patch_result = None

    result = patch_openvpn_profiles_on_node(adapter, ["198.51.100.7"])

    assert adapter.calls["read_profile_file"] == len(CLIENTS)
    assert adapter.calls["write_profile_file"] == len(CLIENTS)
    assert result["patched"] == len(CLIENTS)
    assert "remote 198.51.100.7 1194\n" in adapter.written[adapter.paths["client00"]]


def test_patch_skips_the_listing_when_clients_are_given():
    adapter = _Adapter()

    patch_openvpn_profiles_on_node(adapter, ["198.51.100.7"], client_names=["client00"])

    assert adapter.calls["list_openvpn_clients"] == 0
    assert adapter.calls["get_profile_files_batch"] == 1


def test_patch_without_hosts_touches_nothing():
    adapter = _Adapter(with_patch_route=True)

    assert patch_openvpn_profiles_on_node(adapter, []) == {"patched": 0, "warnings": []}
    assert not adapter.calls


def test_delivery_batch_asks_for_wireguard_host_once():
    adapter = _DeliveryAdapter()
    paths = list(adapter.files)

    contents = read_profile_files_for_delivery(adapter, paths, hosts=["198.51.100.7"])

    assert adapter.calls["get_antizapret_settings"] == 1
    assert adapter.calls["read_profile_file"] == len(paths)
    assert "Endpoint = 198.51.100.7:52080" in contents[0]
    assert "Endpoint = 198.51.100.7:41234" in contents[1]
    assert "remote 198.51.100.7 1194" in contents[2]


def test_delivery_accepts_a_resolved_wireguard_host():
    adapter = _DeliveryAdapter()
    path = f"{WG_DIR}/vpn-alice-wg.conf"

    content = read_profile_file_for_delivery(adapter, path, ["198.51.100.7"], wireguard_host="198.51.100.7")

    assert adapter.calls["get_antizapret_settings"] == 0
    assert "Endpoint = 198.51.100.7:52080" in content
