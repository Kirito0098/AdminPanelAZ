"""Inline comments in setup (KEY=value # comment): reading must not swallow them, writing must keep '#'."""

from __future__ import annotations

from pathlib import Path

from app.services import antizapret_settings, kresd_dns_choice


def test_read_settings_strips_inline_comments(tmp_path: Path):
    setup = tmp_path / "setup"
    setup.write_text(
        "OPENVPN_BACKUP_TCP=y # резерв\n"
        "OPENVPN_HOST=vpn.example.com # main\n"
        "ANTIZAPRET_WARP=2 # WARP\n"
        "ROUTE_ALL=y # всё\n"
        "DNS_WARP=2 # старый числовой флаг\n",
        encoding="utf-8",
    )

    settings = antizapret_settings.read_antizapret_settings(setup)

    assert settings["OPENVPN_BACKUP_TCP"] == "y"
    assert settings["openvpn_host"] == "vpn.example.com"
    assert settings["ANTIZAPRET_WARP"] == "2"
    assert settings["route_all"] == "y"
    assert settings["DNS_WARP"] == "y"


def test_read_setup_env_value_strips_inline_comment(tmp_path: Path):
    setup = tmp_path / "setup"
    setup.write_text("OPENVPN_HOST=vpn.example.com # main\nANTIZAPRET_DNS=4 # dns\n", encoding="utf-8")

    assert antizapret_settings.read_setup_env_value(setup, "OPENVPN_HOST", "") == "vpn.example.com"
    assert antizapret_settings.read_setup_env_value(setup, "ANTIZAPRET_DNS", "") == "4"


def test_update_settings_preserves_inline_comment_hash(tmp_path: Path):
    setup = tmp_path / "setup"
    setup.write_text(
        "OPENVPN_BACKUP_TCP=n # резерв\n"
        "OPENVPN_HOST=vpn.example.com # main\n",
        encoding="utf-8",
    )

    result = antizapret_settings.update_antizapret_settings(
        setup,
        {"OPENVPN_BACKUP_TCP": True, "openvpn_host": "vpn2.example.com"},
    )

    assert result["changes"] == 2
    assert result["needs_apply"] is True
    content = setup.read_text(encoding="utf-8")
    assert "OPENVPN_BACKUP_TCP=y # резерв\n" in content
    assert "OPENVPN_HOST=vpn2.example.com # main\n" in content
    assert antizapret_settings.read_antizapret_settings(setup)["OPENVPN_BACKUP_TCP"] == "y"
    assert antizapret_settings.read_antizapret_settings(setup)["openvpn_host"] == "vpn2.example.com"


def test_update_settings_same_value_keeps_line_untouched(tmp_path: Path):
    setup = tmp_path / "setup"
    original = "OPENVPN_BACKUP_TCP=y # резерв\n"
    setup.write_text(original, encoding="utf-8")

    result = antizapret_settings.update_antizapret_settings(setup, {"OPENVPN_BACKUP_TCP": True})

    assert result["changes"] == 0
    assert result["needs_apply"] is False
    assert setup.read_text(encoding="utf-8") == original


def test_update_settings_legacy_block_ads_keeps_comment(tmp_path: Path):
    setup = tmp_path / "setup"
    setup.write_text("BLOCK_ADS=n # ads\n", encoding="utf-8")

    result = antizapret_settings.update_antizapret_settings(setup, {"ANTIZAPRET_ADBLOCK": True})

    assert result["changes"] == 1
    assert setup.read_text(encoding="utf-8") == "ANTIZAPRET_ADBLOCK=y # ads\n"


def test_write_protocol_enable_flags_preserves_inline_comment(tmp_path: Path):
    setup = tmp_path / "setup"
    setup.write_text("OPENVPN_UDP_ENABLE=y # udp\nOPENVPN_TCP_ENABLE=y # tcp\n", encoding="utf-8")

    antizapret_settings.write_protocol_enable_flags(
        setup, {"OPENVPN_UDP_ENABLE": "n", "OPENVPN_TCP_ENABLE": "y"}
    )

    content = setup.read_text(encoding="utf-8")
    assert "OPENVPN_UDP_ENABLE=n # udp\n" in content
    assert "OPENVPN_TCP_ENABLE=y # tcp\n" in content
    assert antizapret_settings.read_protocol_enable_flags(setup)["OPENVPN_UDP_ENABLE"] == "n"


def test_with_setup_dns_keys_preserves_inline_comments():
    content = "ANTIZAPRET_DNS=1 # dns\nVPN_DNS=2 # vpn\nROUTE_ALL=n\n"

    updated = kresd_dns_choice.with_setup_dns_keys(content, antizapret=4, vpn=1)

    assert "ANTIZAPRET_DNS=4 # dns\n" in updated
    assert "VPN_DNS=1 # vpn\n" in updated
    assert "ROUTE_ALL=n\n" in updated
