/** Русские подписи для кодов действий в журнале аудита. */
const ACTION_LOG_LABELS: Record<string, string> = {
  // Авторизация
  login_success: 'Успешный вход',
  login_failed: 'Неудачный вход',
  password_change: 'Смена пароля',
  '2fa_enable': 'Включение 2FA',
  '2fa_disable': 'Отключение 2FA',
  passkey_register: 'Регистрация passkey',
  passkey_delete: 'Удаление passkey',
  passkey_login_failed: 'Неудачный вход по passkey',
  telegram_link: 'Привязка Telegram',

  // Пользователи
  user_create: 'Создание пользователя',
  user_update: 'Изменение пользователя',
  user_delete: 'Удаление пользователя',

  // Узлы
  node_create: 'Создание узла',
  node_update: 'Изменение узла',
  node_delete: 'Удаление узла',
  node_activate: 'Активация узла',
  node_update_apply: 'Применение обновления узла',
  node_restart_agent: 'Перезапуск node agent',
  node_update_roll_queued: 'Последовательное обновление узлов в очереди',
  node_api_key_rotate: 'Ротация API-ключа узла',
  node_mtls_enable: 'Включение mTLS узла',
  node_default_policy_update: 'Изменение политики узла по умолчанию',
  node_offline: 'Узел недоступен',
  node_online: 'Узел восстановлен',
  node_sync_drift: 'Расхождение синхронизации узла',

  // Конфигурации
  config_create: 'Создание конфигурации',
  config_delete: 'Удаление конфигурации',
  config_download: 'Скачивание конфигурации',
  config_recreate: 'Пересоздание конфигурации',

  // OpenVPN — клиенты
  openvpn_temp_block: 'Временная блокировка OpenVPN',
  openvpn_perm_block: 'Постоянная блокировка OpenVPN',
  openvpn_unblock: 'Разблокировка OpenVPN',
  openvpn_disconnect: 'Отключение OpenVPN',
  openvpn_traffic_limit_set: 'Установка лимита трафика OpenVPN',
  openvpn_traffic_limit_clear: 'Снятие лимита трафика OpenVPN',

  // WG/AWG 1.5 — клиенты
  wg_set_expiry: 'Изменение срока WG/AWG 1.5',
  wg_temp_block: 'Временная блокировка WG/AWG 1.5',
  wg_perm_block: 'Постоянная блокировка WG/AWG 1.5',
  wg_unblock: 'Разблокировка WG/AWG 1.5',
  wg_traffic_limit_set: 'Установка лимита трафика WG/AWG 1.5',
  wg_traffic_limit_clear: 'Снятие лимита трафика WG/AWG 1.5',

  // AWG 2.0 — клиенты
  awg2_traffic_limit_set: 'Установка лимита трафика AWG 2.0',
  awg2_traffic_limit_clear: 'Снятие лимита трафика AWG 2.0',

  // Уведомления (внутренние коды блокировок)
  temp_block: 'Временная блокировка',
  permanent_block: 'Постоянная блокировка',
  unblock: 'Разблокировка',

  // CIDR / маршрутизация
  settings_cidr_deploy: 'Развёртывание CIDR',
  settings_cidr_rollback_queued: 'Откат CIDR в очереди',
  settings_cidr_custom_provider: 'Изменение провайдера CIDR',
  settings_cidr_update_queued: 'Обновление CIDR в очереди',
  settings_cidr_db_refresh_queued: 'Обновление CIDR из базы в очереди',
  settings_cidr_db_snapshot_queued: 'Загрузка готовой CIDR БД с GitHub в очереди',
  settings_cidr_db_clear: 'Очистка базы CIDR',
  settings_cidr_generate_from_db: 'Генерация CIDR из базы',

  // Настройки
  settings_change: 'Изменение настроек',
  settings_port_update: 'Изменение порта панели',
  settings_telegram_auth_update: 'Изменение авторизации Telegram',
  settings_self_service_limits_update: 'Изменение лимитов самообслуживания',
  settings_telegram_update: 'Изменение настроек Telegram',
  settings_telegram_token: 'Изменение токена Telegram-бота',
  settings_telegram_test: 'Тест Telegram-уведомлений',
  settings_telegram_webhook: 'Изменение webhook Telegram',
  settings_nightly_update: 'Изменение ночного рестарта',
  settings_backup_update: 'Изменение настроек бэкапов',
  settings_backup_create: 'Создание бэкапа',
  settings_backup_restore: 'Восстановление из бэкапа',
  settings_backup_upload: 'Загрузка бэкапа',
  settings_backup_delete: 'Удаление бэкапа',
  settings_backup_test_telegram: 'Тест бэкапа в Telegram',
  settings_restart_service: 'Перезапуск службы',
  settings_user_password_update: 'Изменение пароля пользователя',
  settings_user_role_update: 'Изменение роли пользователя',
  settings_run_doall: 'Перегенерация конфигурации VPN',
  settings_reboot_schedule: 'Планирование перезагрузки ОС',
  settings_reboot_cancel: 'Отмена перезагрузки ОС',
  settings_reboot_execute: 'Перезагрузка ОС сервера',
  settings_recreate_profiles: 'Пересоздание профилей',
  settings_vpn_network_publish: 'Публикация панели (адрес и HTTPS)',
  settings_public_download_toggle: 'Переключение публичного скачивания',
  settings_monitor_update: 'Изменение мониторинга',
  settings_retention_update: 'Изменение срока хранения журналов',
  settings_antifilter_refresh: 'Обновление AntiFilter',
  settings_admin_notify_update: 'Изменение уведомлений администратора',
  settings_admin_notify_test: 'Тест уведомлений администратора',
  settings_security_update: 'Изменение настроек безопасности',
  settings_security_temp_whitelist: 'Временный whitelist IP',
  settings_security_temp_whitelist_remove: 'Удаление IP из whitelist',
  settings_security_unban: 'Разбан IP',

  // Безопасность / интеграции
  security_settings_update: 'Изменение безопасности',
  security_temp_whitelist: 'Временный whitelist IP',
  security_temp_whitelist_remove: 'Удаление IP из whitelist',
  event_webhook_settings_update: 'Изменение webhook событий',
  audit_stream_settings_update: 'Изменение потока аудита',
  audit_stream_test: 'Тест потока аудита',
  secrets_rotation_apply: 'Ротация секретов',

  // Система
  system_update_queued: 'Обновление системы в очереди',
  system_rebuild_queued: 'Пересборка frontend в очереди',
  system_restart: 'Перезапуск панели',
  site_diagnostics_close_ip_access: 'Закрытие доступа к панели по IP (nginx)',
  backup_restore: 'Восстановление из бэкапа',
  edit_files_transfer: 'Передача файлов конфигурации',
  ha_replicate_partial_failure: 'Частичный сбой репликации HA',

  // Абоненты: жизненный цикл и заявки
  user_suspend: 'Приостановка абонента',
  user_resume: 'Возобновление абонента',
  user_extend: 'Продление доступа абонента',
  user_traffic_counter_reset: 'Сброс счётчика трафика абонента',
  user_provision_create: 'Создание абонента по плану',
  user_provision_update: 'Изменение плана абонента',
  user_bulk_notify: 'Массовое уведомление абонентов',
  access_request_approve: 'Одобрение заявки',
  access_request_reject: 'Отклонение заявки',
  access_request_cooldown_release: 'Снятие кулдауна заявок',
  client_access_until_sync_from_owner: 'Синхронизация срока доступа с владельцем',
  openvpn_set_access_until: 'Изменение срока доступа OpenVPN',
  wg_set_access_until: 'Изменение срока доступа WG/AWG 1.5',
  awg2_set_access_until: 'Изменение срока доступа AWG 2.0',

  // AWG 2.0 — блокировки
  awg2_temp_block: 'Временная блокировка AWG 2.0',
  awg2_perm_block: 'Постоянная блокировка AWG 2.0',
  awg2_unblock: 'Разблокировка AWG 2.0',

  // OpenVPN, DNS, DDNS и прокси
  openvpn_disconnect_session: 'Отключение сессии OpenVPN',
  openvpn_mtu: 'Изменение MTU OpenVPN',
  openvpn_tuning: 'Тюнинг OpenVPN',
  openvpn_patch: 'Патч OpenVPN',
  openvpn_protocols: 'Изменение протоколов OpenVPN',
  openvpn_dco: 'Изменение DCO OpenVPN',
  dns_servers_choice: 'Изменение DNS-серверов',
  dns_aaaa_mode: 'Изменение режима AAAA-записей',
  ddns_settings: 'Изменение настроек DDNS',
  ddns_update: 'Обновление DDNS',
  proxy_destination_update: 'Изменение назначения прокси',

  // Узлы, портал, сервер
  node_mtls_disable: 'Отключение mTLS узла',
  node_openvpn_multihome_update: 'Изменение режима multihome OpenVPN',
  node_remote_hosts_update: 'Изменение разрешённых удалённых хостов',
  node_remote_hosts_allow_first: 'Разрешение первого удалённого хоста',
  cidr_db_schedule_update: 'Изменение расписания обновления CIDR',
  portal_publish: 'Публикация портала',
  portal_app_links_update: 'Изменение ссылок приложений портала',
  server_config_queued: 'Конфигурация сервера в очереди',
  server_config_done: 'Конфигурация сервера применена',
  telegram_unlink: 'Отвязка Telegram',
}

export function actionLogLabel(action: string): string {
  const key = action.trim()
  if (!key) return '—'
  if (key.startsWith('user_bulk_')) {
    const rest = key.slice('user_bulk_'.length)
    const inner = ACTION_LOG_LABELS[key] ?? ACTION_LOG_LABELS[`user_${rest}`]
    return inner
      ? `Массовая операция: ${inner.toLowerCase()}`
      : `Массовая операция: ${rest.replace(/_/g, ' ')}`
  }
  return ACTION_LOG_LABELS[key] ?? key.replace(/_/g, ' ')
}
