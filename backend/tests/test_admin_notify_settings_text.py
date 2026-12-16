from __future__ import annotations

from app.services import admin_notify
from app.services.admin_notify_settings_text import (
    SETTINGS_CHANGE_LABELS,
    user_action_tg_action_line,
)


def test_multiple_arrow_changes_are_formatted_individually():
    line = user_action_tg_action_line(
        "settings_self_service_limits_update",
        details="quota_default=5→10 create_rate_max=3→5",
    )

    assert "Лимит конфигов по умолчанию: 5 → 10" in line
    assert "Лимит созданий: 3 → 5" in line
    assert "cert_days=7 на 14" not in line


def test_key_value_details_without_arrow_are_humanized():
    monitor = user_action_tg_action_line(
        "settings_monitor_update",
        details="cpu=90% ram=85% interval=60s",
    )
    assert "Порог CPU: 90%" in monitor
    assert "Порог RAM: 85%" in monitor

    grace = user_action_tg_action_line(
        "inactive_user_grace_period_months",
        details="grace_months=3",
    )
    assert "Срок хранения конфигов, мес.: 3" in grace


def test_previously_generic_settings_keys_have_labels_and_titles():
    for key in (
        "settings_monitor_update",
        "settings_retention_update",
        "user_visible_vpn_profiles_default",
        "inactive_user_grace_period_months",
        "settings_backup_test_telegram",
    ):
        assert key in SETTINGS_CHANGE_LABELS
        assert key in admin_notify.SETTINGS_TG_TITLES
        assert user_action_tg_action_line(key) != "Изменение настроек"


def test_port_arrow_keeps_previous_wording():
    line = user_action_tg_action_line("settings_port_update", details="8080 → 8443")

    assert line == "Порт панели: с 8080 на 8443"
