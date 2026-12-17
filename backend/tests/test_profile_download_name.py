"""OpenVPN download names: transport comes from the variant, never from the client name."""

from __future__ import annotations

import pytest

from app.services.profile_download_name import build_profile_download_filename, openvpn_transport

_VARIANT_SUFFIX = {
    "antizapret": ("AZ", ""),
    "antizapret-udp": ("AZ", "-udp"),
    "antizapret-tcp": ("AZ", "-tcp"),
    "vpn": ("VPN", ""),
    "vpn-udp": ("VPN", "-udp"),
    "vpn-tcp": ("VPN", "-tcp"),
}


def _path(variant: str, client: str) -> str:
    tail = {"": ".ovpn", "-udp": "-udp.ovpn", "-tcp": "-tcp.ovpn"}[_VARIANT_SUFFIX[variant][1]]
    return f"/root/antizapret/client/openvpn/{variant}/{variant}-{client}{tail}"


@pytest.mark.parametrize("client", ["work", "work-udp", "work-tcp"])
@pytest.mark.parametrize("variant", list(_VARIANT_SUFFIX))
def test_openvpn_filename_suffix_depends_only_on_variant(client, variant):
    prefix, suffix = _VARIANT_SUFFIX[variant]
    name = build_profile_download_filename(
        client,
        protocol="openvpn",
        variant=variant,
        path=_path(variant, client),
    )
    assert name == f"{prefix}-{client}{suffix}.ovpn"


def test_openvpn_transport_falls_back_to_file_name_tail_without_variant():
    assert openvpn_transport("", "/profiles/ivan-tcp.ovpn") == "tcp"
    assert openvpn_transport("", "/profiles/ivan.ovpn") == "both"
    assert openvpn_transport("antizapret", "/x/antizapret-ivan-tcp.ovpn") == "both"


def test_openvpn_variant_is_taken_from_path_when_missing():
    name = build_profile_download_filename(
        "work-udp",
        protocol="openvpn",
        path=_path("antizapret", "work-udp"),
    )
    assert name == "AZ-work-udp.ovpn"


def test_different_variants_of_same_client_do_not_collide():
    names = {
        build_profile_download_filename(
            "work-udp", protocol="openvpn", variant=variant, path=_path(variant, "work-udp")
        )
        for variant in ("antizapret", "antizapret-udp", "antizapret-tcp")
    }
    assert names == {"AZ-work-udp.ovpn", "AZ-work-udp-udp.ovpn", "AZ-work-udp-tcp.ovpn"}


@pytest.mark.parametrize(
    ("variant", "expected"),
    [
        ("antizapret", "both"),
        ("antizapret-udp", "udp"),
        ("vpn-tcp", "tcp"),
        ("VPN-TCP", "tcp"),
        ("", "both"),
    ],
)
def test_openvpn_transport_from_variant(variant, expected):
    assert openvpn_transport(variant) == expected
