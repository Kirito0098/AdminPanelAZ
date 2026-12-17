"""Ссылки на приложения в портале: вход валидируется на границе (Fider #41)."""

from app.services.portal_app_links import normalize_app_links


def test_normalize_keeps_known_cells_and_trims():
    links, warnings = normalize_app_links(
        {
            "openvpn": {"android": "  https://files.example.com/ovpn.apk  "},
            "amneziawg2": {"windows": "http://mirror.local/awg.exe"},
        }
    )

    assert links == {
        "openvpn": {"android": "https://files.example.com/ovpn.apk"},
        "amneziawg2": {"windows": "http://mirror.local/awg.exe"},
    }
    assert warnings == []


def test_normalize_drops_foreign_scheme_and_unknown_keys():
    links, warnings = normalize_app_links(
        {
            "openvpn": {"android": "ftp://files.example.com/app.apk", "symbian": "https://x"},
            "unknown": {"ios": "https://x"},
            "wireguard": {"ios": ""},
        }
    )

    assert links == {}
    assert any("http:// или https://" in w for w in warnings)
    assert any("symbian" in w for w in warnings)
    assert any("unknown" in w for w in warnings)


def test_normalize_ignores_broken_payload_shape():
    assert normalize_app_links(["https://x"]) == ({}, [])
    assert normalize_app_links({"openvpn": "https://x"})[0] == {}


def test_effective_links_override_defaults():
    from app.services import portal_app_links as svc

    saved = svc.get_portal_app_links
    try:
        svc.get_portal_app_links = lambda _db: {"openvpn": {"android": "https://own.example/a.apk"}}
        effective = svc.get_effective_app_links(None)
    finally:
        svc.get_portal_app_links = saved

    assert effective["openvpn"]["android"] == "https://own.example/a.apk"
    assert effective["wireguard"]["ios"] == svc.DEFAULT_APP_URLS["wireguard"]["ios"]


def test_app_links_routes_follow_client_portal_toggle():
    from unittest.mock import MagicMock, patch

    import pytest
    from fastapi import HTTPException

    from app.routers import client_portal
    from app.schemas import PortalAppLinksUpdate

    with patch("app.routers.client_portal.get_feature_service") as feats:
        feats.return_value.is_enabled.return_value = False
        with pytest.raises(HTTPException) as get_exc:
            client_portal.get_app_links(_=MagicMock(), db=MagicMock())
        with pytest.raises(HTTPException) as put_exc:
            client_portal.put_app_links(
                PortalAppLinksUpdate(links={}), MagicMock(), admin=MagicMock(), db=MagicMock()
            )

    assert get_exc.value.status_code == 403
    assert put_exc.value.status_code == 403
