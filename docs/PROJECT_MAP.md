# Карта проекта AdminPanelAZ

> Справочник для навигации по кодовой базе. Обновлять при значительных архитектурных изменениях.

**Relay:** [карта переноса, критерии приёмки и журнал проверок](RELAY_TRANSFER.md).

**AdminPanel AntiZapret** — веб-панель для администрирования VPN-сервера [AntiZapret](https://github.com/GubernievS/AntiZapret-VPN): клиенты (OpenVPN / WG/AWG 1.5 / AWG 2.0), маршрутизация CIDR, мониторинг, бэкапы, Telegram-бот и Mini App.

**Пользовательские инструкции** (без жаргона, для админов и клиентов VPN): [`docs/README.md`](README.md).

---

## Общая архитектура

```
┌─────────────┐  ┌──────────────┐  ┌─────────────┐
│  Web UI     │  │ TG Mini App  │  │ TG Bot      │
│  (React)    │  │ (React)      │  │ (webhook)   │
└──────┬──────┘  └──────┬───────┘  └──────┬──────┘
       │                │                 │
       └────────────────┼─────────────────┘
                        ▼
              ┌─────────────────┐
              │ Nginx / proxy   │
              └────────┬────────┘
                       ▼
              ┌─────────────────┐
              │ FastAPI :8000   │
              │ backend/app/    │
              └────────┬────────┘
         ┌─────────────┼─────────────┐
         ▼             ▼             ▼
   adminpanel.db   cidr.db    Background workers
         │             │             │
         └─────────────┴─────────────┘
                       ▼
         ┌─────────────────────────────┐
         │ Узлы (Node)                 │
         │ VPN local / remote :9100    │
         │ Proxy RU: proxy_agent :9101 │
         └─────────────────────────────┘
```

| Слой | Стек | Точка входа |
|------|------|-------------|
| Backend | Python 3.12 (Ubuntu 24.04) / 3.13 (Debian 13) / 3.14 (Ubuntu 26.04), FastAPI, SQLAlchemy, Pydantic | `backend/app/main.py` |
| Frontend | React 18, TypeScript, Vite, Tailwind, shadcn/ui; Node.js ≥ 22 (`engines` в `frontend/package.json`) | `frontend/src/main.tsx` |
| TG Mini App | Отдельная сборка Vite (`mode=tg-mini`) | `frontend/src/tg-mini/main.tsx` |
| БД | SQLite (основная + отдельная CIDR) | `backend/app/database.py`, `cidr_database.py` |
| Деплой | `install.sh`, systemd | `/opt/AdminPanelAZ` |

---

## Структура каталогов

```
/opt/AdminPanelAZ/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI app, lifespan, роутеры, middleware
│   │   ├── config.py            # Settings (.env)
│   │   ├── models.py            # SQLAlchemy модели (основная БД)
│   │   ├── cidr_models.py       # CIDR-модели (отдельная БД)
│   │   ├── schemas.py           # Pydantic-схемы API
│   │   ├── database.py          # engine, миграции основной БД
│   │   ├── cidr_database.py     # engine CIDR БД
│   │   ├── routers/             # HTTP API (41 модуль роутеров, включая пакет tg_mini/)
│   │   ├── services/            # бизнес-логика (~190 файлов + подпакеты cidr/, node_sync/, rate_limit/, telegram_bot_handlers/, traffic/)
│   │   ├── middleware/          # rate limit, security, sessions
│   │   └── static/tg_mini/      # собранный Mini App
│   ├── node_agent/              # агент VPN-узла (:9100, systemd adminpanelaz-node)
│   └── proxy_agent/             # агент прокси-узла (:9101)
├── frontend/
│   ├── src/
│   │   ├── App.tsx              # маршруты веб-панели (lazy routes + ErrorBoundary)
│   │   ├── pages/               # страницы
│   │   ├── components/          # UI по доменам
│   │   ├── context/             # Auth, Theme, Nodes, Features…
│   │   ├── hooks/               # shared hooks (visibility poll, confirm, …)
│   │   ├── api/                 # HTTP-клиент по доменам (barrel: client.ts)
│   │   └── tg-mini/             # Mini App (отдельное SPA)
│   └── vite.config.ts           # две сборки: default + tg-mini; vitest
├── scripts/                     # firewall, install-wizard, uninstall
├── docs/
│   ├── README.md                # оглавление пользовательских руководств
│   ├── konfiguracii.md          # UI: Конфигурации
│   ├── keenetic.md              # подключение роутера Keenetic (без страницы в UI)
│   ├── monitoring.md
│   ├── traffic-monitoring.md
│   ├── routing-cidr.md
│   ├── antizapret-config.md
│   ├── warper.md
│   ├── awg2.md
│   ├── edit-files.md
│   ├── logs.md
│   ├── server-monitor.md
│   ├── uzly.md
│   ├── proxy-nodes.md           # полная схема прокси (UI + allow-ips + NOC)
│   ├── proxy-agent.md           # systemd install proxy_agent на RU
│   ├── abonenty.md              # UI: Абоненты, Сообщения
│   ├── podpiska.md              # UI: Портал и коды (портал, unlock-ключи)
│   ├── nastrojki/               # инструкции по подразделам Настроек
│   │   ├── README.md
│   │   ├── profil.md … diagnostika.md
│   ├── vozmozhnosti.md          # обзор всех возможностей, эксплуатация, версии node agent
│   ├── Telegram.md              # Telegram (пользователь + setup)
│   ├── GeoIP.md                 # локальная GeoIP (MaxMind)
│   ├── NodeSync.md              # HA / sync groups (разработчик)
│   └── PROJECT_MAP.md           # этот файл
├── install.sh
├── systemd/                     # adminpanelaz*.service (+ adminpanelaz-proxy)
└── .runtime/                    # локальный runtime (опционально)
```

---

## Документация

| Аудитория | Точка входа | Содержание |
|-----------|-------------|------------|
| **Пользователь / админ VPN** | [`docs/README.md`](README.md) | Простые инструкции по каждому разделу меню и настройкам |
| **Разработчик** | этот файл | Архитектура, роутеры, сервисы, модели |
| **Контрибьюторы** | [`CONTRIBUTING.md`](../CONTRIBUTING.md) | Договорённости по коду, команды проверок |
| **Безопасность (ops)** | [`SECURITY.md`](../SECURITY.md) | HTTPS, 2FA, rate limit, Redis |
| **Установка** | [`README.md`](../README.md) | install.sh, первый запуск |

### UI ↔ пользовательская инструкция

| Маршрут | Страница | User doc |
|---------|----------|----------|
| `/` | `DashboardPage` → `ConfigCardsSection` → `bulk_config_ops` (фиксированный набор профилей, повтор с проверкой целей) | [`konfiguracii.md`](konfiguracii.md) |
| `/users` | `UsersPage` → `AccessRequestsDialog` (очередь и история заявок, `status=history`), `BulkUsersActionDialog` → `user_delete_preview` и `block_for_transfer` (массовая передача без плана); вкладки **Абоненты** / **Портал и коды** | [`abonenty.md`](abonenty.md), [`podpiska.md`](podpiska.md) |
| `/monitoring` | `MonitoringPage` (вкладки **Подключения · Службы · Трафик · Ресурсы · Журналы и история инцидентов**; у «Ресурсов» чипы **Узел · Панель · Хост**) | [`monitoring.md`](monitoring.md), [`traffic-monitoring.md`](traffic-monitoring.md), [`logs.md`](logs.md), [`server-monitor.md`](server-monitor.md) |
| `/dns` | `DnsPage` → `dns_servers`, `dns_restore` (сверка подтверждённых адресов по узлу) | [DNS](antizapret-config.md#dns-серверы) |
| `/routing` | `RoutingPage`, `SnapshotStatus`, `CidrScheduleCard`, `RouteDesk` → `cidr.route_forecast` | [`routing-cidr.md`](routing-cidr.md) |
| `/protocols/antizapret` | `AntizapretConfigPage` | [`antizapret-config.md`](antizapret-config.md) |
| `/protocols/openvpn` | `OpenVpnPanelPage`, `OpenVpnComparisonPanel` → `openvpn_install`, `openvpn_comparison` | [`antizapret-config.md`](antizapret-config.md#openvpn-профили-логи-и-состояние-установки) |
| `/protocols/warper` | `WarperPage`, `DoctorSection` → `warper_history` (сводки по узлам, без вывода агента) | [`warper.md`](warper.md) |
| `/protocols/awg2` | `Awg2Page`, `Awg2InstallDialog` → `awg2` (проверка UDP на целевом узле) | [`awg2.md`](awg2.md) |
| `/nodes?tab=proxy` (раньше `/proxy`) | `NodesPage`, `ProxyHubView`, `ProxyNodePanel` → `GET/PUT /nodes/{node_id}/proxy/status` | [`proxy-nodes.md`](proxy-nodes.md) |
| `/telegram` | `TelegramPage`, `TelegramPreview`, `DeliveryHistory` → `telegram_preview`, `notification_delivery`, `noc_report_image` | [`Telegram.md`](Telegram.md) |
| `/subscription` | редирект → `/users?tab=portal` при `user_provisioning`; иначе `SubscriptionPage` | [`podpiska.md`](podpiska.md) |
| `/p/:token` | `PortalPage` (публичный портал, сохраняет доступный протокол при смене профиля и узла) | [`podpiska.md`](podpiska.md#клиентский-портал) |
| `/edit-files` | `EditFilesPage`, `TransferFilesDialog` → `edit_files_transfer` (обратное чтение при ручной передаче) | [`edit-files.md`](edit-files.md) |
| `/traffic` | редирект → `/monitoring?tab=traffic` | [`traffic-monitoring.md`](traffic-monitoring.md) |
| `/logs` | редирект → `/monitoring?tab=logs` | [`logs.md`](logs.md) |
| `/server-monitor` | редирект → `/monitoring?tab=resources&scope=host` | [`server-monitor.md`](server-monitor.md) |
| `/nodes` | `NodesPage`, `FleetHistory`, `routeReports` → `action_log.infrastructure_outcomes` | [`uzly.md`](uzly.md) |
| `/settings` и `?scope=node` | `SettingsPage`, `SettingsDesk` | [`nastrojki/README.md`](nastrojki/README.md) |
| `/login` | `LoginPage` | [`nastrojki/profil.md`](nastrojki/profil.md) (2FA, passkey) |

### Настройки: UI ↔ компонент ↔ user doc

| `SettingsSection` | Компонент | User doc |
|-------------------|-----------|----------|
| `personal` | `PersonalTab`, `TwoFactorTab`, `PasskeysTab`, `NocScheduleCard` (admin) | [`nastrojki/profil.md`](nastrojki/profil.md), [Telegram — расписание NOC](Telegram.md#расписание-noc-сводок) |
| `users` — «Пользователи панели» | `UsersTab`, `PanelAccountList`, `SettingsPage` (выбор передачи профилей, отслеживание очистки) | [`nastrojki/polzovateli.md`](nastrojki/polzovateli.md) |
| `security` | `SecurityTab`, `SecretsRotationWizard`; `security.revoke_active_session` запрещает отзыв текущей сессии | [`nastrojki/bezopasnost.md`](nastrojki/bezopasnost.md) |
| `config_delivery` · `part=apps/public/routes` | `ConfigDeliveryTab` · без `part` — приложения, из «Доступ по IP» — `part=public`, файлы активного узла — `part=routes` | [`nastrojki/razdacha-konfigov.md`](nastrojki/razdacha-konfigov.md) |
| `maintenance` · VPN, `part=services/reboot/storage` | `MaintenanceTab`, `StorageDesk` → `server_reboot`, `admin_maintenance_operations`, `storage_metrics`, `retention_worker` | [`nastrojki/obsluzhivanie.md`](nastrojki/obsluzhivanie.md) |
| `maintenance?part=storage` · диск, прогноз, сроки и GeoIP | `StorageDesk`, `GeoIpPanel` → `settings.py`, `retention.py`, `retention_worker.py`, `storage_metrics.py`, `geoip_updates.py` | [Хранение данных](nastrojki/obsluzhivanie.md#проверить-объём-и-очистить-старые-записи) |
| `vpn_network` | `VpnNetworkTab`, `PublicationBanner` → `settings_vpn_network` → `publication` и отдельная служба `adminpanelaz-publication` (120 с) | [`nastrojki/set-i-publikaciya.md`](nastrojki/set-i-publikaciya.md) |
| `backup` | `BackupTab`, `RestoreBackupDialog` → `backup_operations` (сравнение, явный выбор VPN, `detail.snapshot_id` для отката) | [`nastrojki/rezervnye-kopii.md`](nastrojki/rezervnye-kopii.md) |
| `monitoring` | `MonitoringTab`, `AlertHub`, `AlertRulesCard` → `alert_telemetry`, `notification_policy.preview` (получатели по всем администраторам), `notification_delivery` | [`nastrojki/monitoring-i-alerty.md`](nastrojki/monitoring-i-alerty.md) |
| `panel_notify` — «Уведомления в панели» | `BellNotifyMatrix` | [`nastrojki/monitoring-i-alerty.md`](nastrojki/monitoring-i-alerty.md) |
| `modules` — «Функции панели» | `FeatureTogglesTab` (группы, зависимости, черновик и история вкладки), `ModuleProfiles` (сравнение сценариев и наборы в браузере), `ModuleInsights` (ресурсы, рекомендации и изменения) | [`nastrojki/moduli.md`](nastrojki/moduli.md) |
| `updates` | `UpdatesTab` → `create_update_backup`, CLI `APAZ_PRE_UPDATE_BACKUP=1` → `BackupManager.create_backup(pinned=True)` | [`nastrojki/obnovleniya.md`](nastrojki/obnovleniya.md) |
| `panel_ops` | `PanelOpsTab` → `system._restart_conflict` (409 при незавершённой установке) | [`nastrojki/perezapusk-i-peresborka.md`](nastrojki/perezapusk-i-peresborka.md) |
| `tests` | `DiagnosticsTabs`, `RunbookTab`, `ServerConfigTab` → `siteDiagnosticsReport` (12 отчётов, повтор ошибок) | [`nastrojki/diagnostika.md`](nastrojki/diagnostika.md) |
| `support` — «Поддержка проекта» | `SupportTab` | Шаблоны обращений и внешние ссылки |

Права на разделы определяет `components/settings/SettingsNav.tsx`. В `SettingsDesk.tsx` область **Панель** объединяет аккаунты, доступ и управление, а **Узел** (`?scope=node`) — VPN, файлы и обслуживание сервера. Подразделы используют `?part=`. Хранение данных открывается в области панели по `/settings/maintenance?part=storage`. Адрес `/settings/notifications` перенаправляет на `/settings/panel_notify`. Получатели и события Telegram остаются на вкладке «Уведомления» страницы `/telegram`.

---

## Frontend: страницы ↔ API

| Маршрут | Страница | Feature toggle | User doc | Назначение |
|---------|----------|----------------|----------|------------|
| `/` | `DashboardPage` | — | [konfiguracii](konfiguracii.md) | VPN-клиенты, устройство и ОС, действия, доступ, профиль и файлы |
| `/users` | `UsersPage` → `AccessRequestsDialog` (очередь и история заявок, `status=history`), панель (вкладки **Абоненты** / **Портал и коды**) | `user_provisioning`; вкладка портала — `client_portal` / `unlock_codes` | [abonenty](abonenty.md), [podpiska](podpiska.md) | Абоненты VPN, заявки, сроки, портал и unlock-коды |
| `/messages` | `MessagesPage`, `ChatThread` → `message_attachments.send_reply`, `message_send_receipts` | `user_messaging` | [Обращения](abonenty.md#ответы-цитаты-и-вложения) | Статусы, заметки, цитаты, вложения и повтор с `Idempotency-Key` |
| `/monitoring` | `MonitoringPage` (вкладки; `?tab=connections\|services\|traffic\|resources\|logs`, ресурсы — `?scope=node\|panel\|host`, журналы — `?log=…`) | `anyOf(logs_dashboard, traffic_sync, server_monitor, action_logs)` | [monitoring](monitoring.md), [traffic-monitoring](traffic-monitoring.md), [logs](logs.md), [server-monitor](server-monitor.md) | Подключения, службы, трафик, ресурсы, журналы |
| `/traffic` | редирект → `/monitoring?tab=traffic` (query переносится) | — | [traffic-monitoring](traffic-monitoring.md) | Старый URL |
| `/logs` | редирект → `/monitoring?tab=logs` (`?tab=` → `?log=`) | — | [logs](logs.md) | Старый URL |
| `/server-monitor` | редирект → `/monitoring?tab=resources&scope=host` | — | [server-monitor](server-monitor.md) | Старый URL |
| `/routing` | `RoutingPage` | `routing` | [routing-cidr](routing-cidr.md) | CIDR-провайдеры, конвейер и снимки GitHub |
| `/protocols/antizapret` | `AntizapretConfigPage` (`AntizapretConfigTab`: секция «Адреса подключения» / список remote OpenVPN) | `antizapret_config` | [antizapret-config](antizapret-config.md) | Конфиг AntiZapret (admin); multi-remote OpenVPN per-node |
| `/protocols/openvpn` | `OpenVpnPanelPage` (`OpenVpnPanelTab`) | `openvpn` | [antizapret-config](antizapret-config.md#openvpn-профили-логи-и-состояние-установки) | OpenVPN-панель: адреса, multihome, тюнинг (бывшая вкладка `/antizapret?tab=openvpn-panel`) |
| `/dns` | `DnsPage` | `openvpn` | [DNS](antizapret-config.md#dns-серверы) | Наборы резолверов и ответы AAAA для выбранного узла |
| `/nodes?tab=proxy` | `ProxyHubView` | `proxy_nodes` | [proxy-nodes](proxy-nodes.md) | Назначение прокси и адреса профилей. Переход с `/proxy` сохраняет параметры. |
| `/protocols/warper` | `WarperPage` | `warper` | [warper](warper.md) | AZ-WARP / Cloudflare WARP, дополнительные выходы (ExitsTab, ExitRules, warper_exits.py), транспорт DNS (DnsTransport), сбой warper-resolve (service_failure.py) |
| `/protocols/awg2` | `Awg2Page` | `awg2` | [awg2](awg2.md) | AZ-AWG2: health, клиенты, обфускация, мониторинг `amneziawg2`, сбой awg-expire (service_failure.py) |
| `/antizapret`, `/warper`, `/awg2` | редиректы → `/protocols/*` (у `/antizapret` `?tab=openvpn-panel` → `/protocols/openvpn`) | — | — | Старые URL |
| `/telegram` | `TelegramPage` (вкладки **Бот и вход · Mini App · Команды и связь · Уведомления**) | `telegram` | [Telegram](Telegram.md) | Настройки бота, Mini App, диагностика и журнал доставки (`TelegramPreview`, `telegram_preview.py`) |
| `/subscription` | `SubscriptionPage` либо редирект → `/users?tab=portal` при `user_provisioning` | `client_portal` / `unlock_codes` | [podpiska](podpiska.md) | Клиентский портал, портал пользователей, unlock-ключи (admin) |
| `/p/:token` | `PortalPage` | — (API проверяет `client_portal`) | [podpiska](podpiska.md) | Публичный портал `c_…` / `u_…` на хосте портала |
| `/edit-files` | `EditFilesPage` | `edit_files` | [edit-files](edit-files.md) | Редактор файлов AntiZapret |
| `/nodes` | `NodesPage` | `nodes` или `proxy_nodes` | [Инфраструктура](uzly.md) | VPN, прокси, мастер HA, проверка маршрутов, история и настройки. Только для администратора. |
| `/settings` и `?scope=node` | `SettingsPage`, `SettingsDesk` | — | [nastrojki](nastrojki/README.md) | Пользователи панели, бэкапы, безопасность… |
| `/login` | `LoginPage` | — | [profil](nastrojki/profil.md) | JWT + 2FA + passkey |

**Ключевые контексты:** `AuthContext`, `NodeContext` (узел этой вкладки и основной узел для пользователей), `FeatureModulesContext`, `ThemeContext`.

**Навигация:** модель меню — `frontend/src/components/nav/sidebarNav.ts` (pinned-пункты, группы, футер, фильтрация по роли и feature-флагам), аккордеон группы — `components/nav/SidebarNavGroup.tsx`, вёрстка и бейджи — `components/Layout.tsx`. Вкладки страниц живут в URL через `hooks/usePageTab.ts` (Наблюдение, Абоненты, Telegram, карточка абонента, Routing, AWG2 — `?tab=`, у вложенных — `?scope=` / `?log=`); настройки адресуются путём `/settings/<section>`.

**API-клиент:** `frontend/src/api/` (barrel `client.ts`) → базовый URL `/api`, Bearer token + refresh cookie.

**Общие хелперы `lib/`:** `clipboard.ts` — `copyText` с фолбэком `execCommand` для HTTP; `profileDownloadName.ts` — `openvpnTransportFromName` (единый детектор транспорта OpenVPN для имени файла, карточек и портала); `userPlanHelpers.ts` — `nodesMissingAwg2` только по явному `false` и `nodesAwg2Unknown` для неизвестного статуса AWG 2.0.

---

## Backend: роутеры (`/api/...`)

| Роутер | Домен |
|--------|-------|
| `auth`, `session`, `users` | Аутентификация, 2FA, пользователи, роли |
| `configs`, `configs_bulk`, `config_tags`, `client_access` | VPN-клиенты, массовые операции, теги, блокировки, лимиты, сроки (`access_until`) |
| `client_portal`, `public_portal`, `unlock_codes` | Подписка: admin API ссылок портала (`/portal`, `c_…` / `u_…`), публичный портал без входа (`/public/portal/{token}`, redeem), unlock-ключи |
| `nodes` | Управление узлами, health, обновления; **admin** `GET/PUT /nodes/{id}/remote-hosts` → `{ hosts, warnings }` (список OpenVPN remote в БД; непустой PUT best-effort пишет `hosts[0]` в `OPENVPN_HOST`); **admin** `POST /nodes/{id}/remote-hosts/allow-first` → `{ added, host, detail?, warnings }` (идемпотентно дописать `hosts[0]` в `allow-ips.txt` + apply); **admin** `POST /nodes/ssh-host-key/discover` (отпечаток SSH host key для подтверждения) и поле `ssh_host_key_fingerprint` в `NodeResponse`; при `proxy_nodes`: CRUD `node_kind=proxy` (default port 9101); **admin** `GET/PUT /nodes/{id}/proxy/status`, `PUT /nodes/{id}/proxy/destination`, `GET /nodes/{id}/proxy/mappings` (handler-level toggle, `/api/nodes` в ALWAYS_ALLOWED) |
| `node_sync` | HA / sync groups (`/nodes/sync-groups`) |
| `monitoring`, `alert_rules` | NOC: подключения, гео, службы; правила алертов |
| `openvpn_buffer_guard` | OpenVPN Buffer Guard (`/openvpn-buffer-guard`) |
| `dns_aaaa` | Переключатель AAAA-ответов резолверов AntiZapret активного узла (`/dns-aaaa`) |
| `dns_servers` | Выбор upstream DNS для `kresd@1` / `kresd@2`: патч `kresd.conf`, перезапуск резолверов (`/dns-servers`) |
| `openvpn_tuning` | `duplicate-cn` и подробные логи OpenVPN, состояние установки (MTU, DCO, патч, протоколы) — `/openvpn-tuning` |
| `traffic` | Сбор и отображение трафика |
| `routing`, `cidr_db` | CIDR-провайдеры, pipeline, deploy |
| `warper` | AZ-WARP |
| `awg2` | AZ-AWG2 (клиенты `amneziawg2`, обфускация, мониторинг, Dashboard, docs) |
| `edit_files` | Редактор конфигов AntiZapret |
| `backups`, `maintenance`, `settings_reboot`, `settings_telegram`, `settings_vpn_network`, `settings_cloudflare`, `system` | Бэкапы, обслуживание, reboot, Telegram/admin-notify, VPN-сеть/DDNS, Cloudflare, обновления |
| `settings`, `security` | Настройки панели, IP whitelist, firewall |
| `server_monitor` | Мониторинг сервера (vnStat) |
| `logs` | Action logs |
| `feature_toggles` | Включение/выключение модулей (`/feature-toggles`, `/feature-modules`) |
| `tg_mini`, `telegram_webhook` | Telegram Mini App + бот |
| `public_download` | Публичная выдача маршрутных файлов (Keenetic / MikroTik / TP-Link) |
| `legacy_gone` | 410 с подсказкой «обновите страницу» на удалённые в 2.27.0 маршруты старого UI: `GET /configs/{id}/download`, `GET /configs/{id}/qr`, `GET/POST /public/qr-download/{token}` |
| `tasks` | Фоновые задачи (CIDR pipeline и др.) |
| `site_diagnostics` | Диагностика «Проверка работы» (`/site-diagnostics`) |
| `ip_blocked` | Страница блокировки IP (без `/api`) |

Регистрация роутеров: `backend/app/main.py` (`public_portal` при `ACCESS_PATH` подключается ещё и на корневой `/api`).

---

## Сервисный слой (где искать логику)

### VPN и узлы
- `expected_node.py` — узел запроса: `X-Work-Node-Id` (свой узел администратора панели, 409 `work_node_unavailable`) и `X-Expected-Node-Id` (остальные, 409 `active_node_changed`)
- `node_manager.py` — активный узел, CRUD узлов; activate / `get_active_node` только `node_kind=vpn`
- `node_adapter.py`: абстракция **LocalAdapter** / **RemoteAdapter** (HTTP к VPN node agent :9100); потоковое чтение ответов с лимитами (JSON 16 МБ, monitoring overview 8 МБ, бинарные/архивы 256 МБ)
- `proxy_node_adapter.py` — HTTP к **proxy_agent** `:9101` (health, `/proxy/status`, `/proxy/destination`, `/proxy/mappings`)
- `proxy_node_endpoint.py` — один `proxy_agent` (host:port) = одна карточка прокси: 409 на дубль при create/update, флаг `duplicate_proxy_endpoint` для старых дублей
- `node_transport.py`: единственный реестр способов связи узла (`http` / `mtls` / `ssh`) и TLS-флага; `node_transport_preflight.py`: пробы перед переключением и общий `resolve_ssh_connection_fields` (preflight и `PATCH /nodes/{id}/transport` проверяют SSH-поля одинаково); `ssh_tunnel_pool.py`: SSH-туннель, проверка подтверждённого host key (`discover_ssh_host_key_text`, `ssh_host_key_fingerprint`), без молчаливого TOFU
- `backend/proxy_agent/` — отдельный FastAPI-агент на RU; systemd `adminpanelaz-proxy`, install: `scripts/install-proxy-systemd.sh`; user: [`proxy-agent.md`](proxy-agent.md)
- Feature toggle `proxy_nodes` (`FEATURE_PROXY_NODES_ENABLED`, default off) — `feature_toggles.py` / `is_proxy_nodes_enabled`
- sync groups / HA — UI: `NodeSyncGroupSection.tsx`, API: `nodes` router; см. [`NodeSync.md`](NodeSync.md), user: [`uzly.md`](uzly.md)
- `antizapret.py`, `openvpn_management.py`, `wg_runtime.py` — работа с VPN на узле
- `openvpn_remote_hosts.py` — validate / normalize / `apply_openvpn_remote_hosts` (патч multi-remote в `.ovpn`); `append_host_to_allow_ips`
- `openvpn_multihome.py` — `apply_multihome_to_conf` (директива `multihome` в OpenVPN server conf; restore через панель)
- `wireguard_endpoint.py` — `apply_wireguard_endpoint_host` (патч `Endpoint` → `WIREGUARD_HOST` при выдаче WG/AWG)
- `profile_delivery.py` — `read_profile_file_for_delivery` (`.ovpn` multi-remote; WG/AWG Endpoint из setup `WIREGUARD_HOST`, не из OpenVPN-списка); `patch_openvpn_profiles_on_node` (после успешного `recreate_profiles` / `client.sh 7` из панели — multi-remote на диск)
- `profile_files.py` — конфиги

### Мониторинг и трафик
- `monitoring_overview.py`, `ip_geo.py`, `geoip_local.py`, `geoip_updates.py`, `GeoIpPanel.tsx` — NOC-сводка, обновление локальных баз GeoIP по расписанию ([`GeoIP.md`](GeoIP.md))
- `noc_schedule.py`, `noc_report.py`, `noc_report_scheduler.py` — персональное расписание и доставка NOC-сводок в Telegram
- `admin_panel_notifications.py`, `admin_notify.py`, `admin_notify_settings_text.py`, `notify_backends.py`, `notify_time.py` — колокольчик панели (лента, состояние и SSE-снимок), доставка уведомлений администраторам в Telegram, тексты изменений настроек, часовые пояса получателей
- `traffic/` — collector, sessions, chart, worker, `rollup.py` (свёртка поминутных сэмплов старше `TRAFFIC_SAMPLE_RAW_DAYS` (7) в 15-минутные; вызывается из `retention_worker`)
- `traffic_limit.py`, `traffic_limit_reconcile.py` — лимиты
- `resource_metrics*.py`, `panel_resource_metrics*.py` — CPU/RAM узлов и панели

### CIDR / маршрутизация
- `services/cidr/` — pipeline, scheduler, deploy, `route_budget.py` (бюджет маршрутов: оценка → артефакты)
- `services/cidr/pipeline/` — orchestrator, db_pipeline, file_pipeline (в т.ч. `runtime_backups`), csv import, `provider_sources.py`, `dbip_geo.py` (резервная география DB-IP Country Lite при сбое гео-источника RIPE Stat)
- `services/cidr/pipeline/manual_entries.py` — CIDR, добавленные вручную (таблица `provider_manual_cidr` основной БД); `services/cidr/list_files.py` — атомарная запись list-файлов
- `services/cidr/cidr_tasks.py` — единый pipeline-lock и фоновые задачи CIDR; `cidr_db_snapshot` входит в `ACTIVE_PIPELINE_TASK_TYPES` (взаимный 409 с остальными задачами), его таймаут зависания `CIDR_TASK_STALE_SECONDS["cidr_db_snapshot"] = 900`
- `services/cidr/snapshot.py` — снимок пулов провайдеров: сборка в CI (`.github/workflows/cidr-snapshot.yml`, релиз `cidr-snapshots`, версионированное имя `adminpanelaz-cidr-snapshot-v{SCHEMA_VERSION}.zip`, `require_all` + `verify_snapshot` до публикации) и потоковая загрузка кнопкой «Готовая БД с GitHub» (`POST /routing/cidr-db/snapshot/download`); проверка публичных IPv4-диапазонов, лимитов роста/падения покрытия пула (по адресам, не по строкам) и доли строк с геоданными, `require_all` отклоняет и `partial`-провайдеров, отказ снимка старше 7 суток, пропуск локально более свежего пула, временный каталог `snapshot_workdir()` под `backup_root` (0700); формат версии 2, у провайдеров с DB-IP-географией — `provenance` в manifest и `NOTICE.txt` в архиве с атрибуцией CC BY 4.0
- `services/node_sync/provider_sync.py` — HA-репликация list-файлов, toggle провайдера и deploy на реплики
- `services/node_sync/replica_apply.py` — общий фоновый обход реплик для настроек уровня узла (DNS-серверы, OpenVPN tuning): задача `replica_apply`, изменение хранится в `replica_pending_changes`, пока реплика его не примет; «Повторить» — задача `node_sync_retry_settings`
- `services/node_sync/drift_notify.py` — переходы HA-дрейфа: уведомление о расхождении и приостановке авто-лечения, парное уведомление о восстановлении, состояние хранится в `AppSetting`

### Telegram
- `telegram_bot.py` + `telegram_bot_handlers/` — команды бота, меню гостя (`guest.py`), абонента (`subscriber.py`) и администратора (`operator_menu.py`), подтверждение чеков (`access_requests.py`), очереди заявок и обращений. Права кнопок задаёт `menu_matrix.py`, карточки формирует `telegram_widgets/hub.py`.
- `telegram_webhook.py`, `telegram_config_send.py`
- `telegram_widgets/` — интерактивные карточки: `common.py` (`push_state`/`apply_state` — единая правка chatData и caption, `last_state` пишется только после успеха, удаление строки при постоянной ошибке Telegram; `edit_widget_data` возвращает `WidgetEditResult` с признаком `permanent`), `hub.py`, `access_request.py`, `portal.py`
- `tg_mini/` (router package) — API для Mini App
- Документация: `docs/Telegram.md`

### Безопасность
- `security.py`, `totp_service.py`, `ip_restriction.py`
- `auth_rate_limit.py`, `active_web_session.py`, `stream_ticket.py`: лимит входа по IP и логину, отзыв web-сессий и stream-ticket
- `outbound_target_validation.py`: SSRF-валидация webhook и audit stream (HTTP/syslog, opt-in `ALLOW_INTERNAL_NODES`)
- `portal_redeem_lockout.py`: lockout погашения портала по SHA-256 токена
- `openapi_docs_gate.py`: доступ к `/openapi*` с учётом `must_change_password`
- `feature_guards.py`, `feature_toggles.py`
- `middleware/` — rate limit, CSP, active sessions

### Подписка и портал
- `user_subscription.py` — срок `access_until` пользователя, каскад на owned-профили, продление по unlock-ключу
- `access_until.py`, `access_expiry_worker.py` — сроки на политиках клиентов и их истечение
- `unlock_codes.py` — создание, отзыв и погашение unlock-ключей
- `client_portal.py`, `portal_host_gate.py` — ссылки `c_…` / `u_…`, выдача файлов, ограничение путей на хосте портала
- Пользовательская инструкция: [`podpiska.md`](podpiska.md)

### Прочее
- `openvpn_buffer_guard.py`, `openvpn_buffer_guard_worker.py` — OpenVPN Buffer Guard
- `kresd_aaaa.py` — переключатель AAAA-ответов Knot Resolver (блок NODATA в `custom.lua` / `custom2.lua`)
- `backup_manager.py`, `backup_scheduler.py` — архив без `cidr.db` (старые архивы с ним восстанавливаются), копия `user_traffic_sample` только за 31 день; `backup_telegram_privacy.py` — лимит файла Telegram 50 МБ
- `warper.py` — AZ-WARP
- `awg2.py` — AZ-AWG2 detect/health/status, клиенты `awg-client`, obfuscation, monitoring (`awg_stats` / dump)
- `background_tasks.py` — long-running задачи с polling; `find_active_task` игнорирует активные строки без живого владельца (`process_identity.is_owner_alive`)
- `task_conflicts.py` — единый реестр взаимно исключающих фоновых задач (`update_system`, `rebuild_frontend` — «Пересборка интерфейса», `server_config`, `vpn_network_publish`, `portal_publish`, `site_diagnostics_close_ip`) → 409 с `active_task_id` и единым текстом «… уже выполняется. Дождитесь окончания.»; `panel_ops_lock(db)` — `flock` на `<sqlite-db>.panel-ops.lock` вокруг проверки конфликта и постановки задачи
- `admin_notify.py` — уведомления администраторам в Telegram и в колокольчик панели

---

## Модели данных (основная БД)

| Модель | Назначение |
|--------|------------|
| `User`, `RefreshToken`, `ActiveWebSession` | Пользователи, сессии; у `User` личные NOC-поля: `noc_daily_time`, `noc_weekly_dow`, `noc_weekly_time` (+ `timezone` / `last_client_timezone`) и `totp_last_used_step` для одноразового TOTP |
| `VpnConfig` | Привязка клиента к узлу и владельцу |
| `Node` | Узел: `node_kind` ∈ {`vpn`,`proxy`} (default `vpn`); local/remote, API key, mTLS; `ssh_host_key` (подтверждённый SSH host key); `openvpn_remote_hosts`: JSON remote OpenVPN (VPN); `openvpn_multihome`: bool, multi-IP OpenVPN reply (VPN, node-local); у proxy `destination_ip` (кэш DESTINATION); `linked_vpn_node_id` (опц. FK на VPN-узел; UI «Привязан к» HA-группа/сервер) |
| `WgAccessPolicy`, `OpenVpnAccessPolicy`, `AmneziaWg2AccessPolicy` | Блокировки, лимиты трафика, сроки доступа по протоколам |
| `UnlockCode`, `UnlockCodeRedemption` | Unlock-ключи и их погашения (на клиента + узел или на пользователя) |
| `ClientPortalToken`, `UserPortalToken` | Ссылки портала клиента (`c_…`) и пользователя (`u_…`) |
| `TrafficSessionState`, `UserTrafficStatProtocol`, `UserTrafficSample` | Трафик |
| `NodeResourceSample`, `PanelResourceSample` | Метрики ресурсов; у `PanelResourceSample` поле `source` различает снимки хоста (`host_snapshot`) и процесса панели (`panel_full`) |
| `AdminPanelNotification`, `AdminPanelNotificationState` | Записи колокольчика и личное состояние администратора (прочитано, скрыто, отложено до, `updated_at` для SSE) |
| `OpenVpnBufferGuardSettings`, `OpenVpnBufferGuardEvent` | OpenVPN Buffer Guard: настройки по узлу и события |
| `ServerRebootRecord` | Запланированные перезагрузки ОС узла (общие для всех uvicorn-воркеров) |
| `TelegramProcessedUpdate` | Уже обработанные update Telegram (защита от повторной обработки) |
| `SharedState` | Общее состояние воркеров (диалоги бота, OIDC) |
| `ProviderMeta` | Мета CIDR-провайдеров |
| `AppSetting` | key-value настройки |
| `UserActionLog` | Аудит действий |

Всего в `models.py` 52 модели; в таблице — основные.

**Отдельная БД:** `ProviderCidr` в `cidr_models.py` → `cidr.db`.

---

## Фоновые workers (запуск в `lifespan`)

Список и запуск — `backend/app/services/lifespan_workers.py` (`spawn_background_tasks`); `main.py` только вызывает его в `lifespan`. При нескольких uvicorn-воркерах задачи работают в одном из них (file lock `WorkerLeaderLock`), остальные ждут и перехватывают, если он завершился. Стартуют все workers; каждый цикл сам проверяет свои переключатели, поэтому они действуют без перезапуска панели.

- `run_traffic_collector_loop` — сбор трафика
- `run_node_health_loop` — health узлов
- `run_resource_metrics_loop` / `run_panel_resource_metrics_loop` — метрики
- `run_connection_history_loop` — история подключений
- `run_backup_scheduler_loop`, `run_runtime_backup_cleanup_loop` — бэкапы по расписанию и чистка
- `run_cidr_db_scheduler_loop` — обновление CIDR
- `run_wg_policy_sync_loop` — синхронизация WG-политик
- `run_node_sync_reconcile_loop` — сверка HA-групп
- `run_nightly_idle_restart_loop` — ночной рестарт (по часам сервера; на новых установках выключен)
- `run_node_key_rotation_loop` — ротация ключей узлов
- `run_cert_sync_loop` — синхронизация сертификатов
- `run_retention_loop` — очистка старых данных
- `run_db_compaction_loop` — ночью (02:00–06:00 по времени сервера) возвращает диску место, освобождённое очисткой: `services/db_compaction.py`
- `run_user_reminder_loop`, `run_access_expiry_loop`, `run_awg2_expire_loop` — напоминания и истечение сроков доступа
- `run_noc_report_scheduler_loop` — NOC-сводки в Telegram
- `run_alert_rules_loop` — правила алертов
- `run_cloudflare_ips_scheduler_loop` — обновление IP Cloudflare
- `run_openvpn_buffer_guard_loop` — OpenVPN Buffer Guard
- `run_webhook_delivery_loop` — доставка webhook (запускается всегда)
- `run_resource_monitor_loop` — алерты CPU/RAM

---

## Telegram Mini App

- Сборка: `vite build --mode tg-mini` → `backend/app/static/tg_mini/`
- В `frontend/src/tg-mini/App.tsx` маршрут `/` открывает Overview для администратора и «Мой VPN» для абонента. До привязки Telegram доступен GuestEntry с переходами в бот.
- Администратор использует `/configs`, `/clients`, `/requests`, `/more` и `/unlock-codes`. Сводку `GET /overview` формирует `backend/app/services/tg_mini_overview.py`. У абонента список устройств открывается по `/devices`.
- Общие маршруты — `/settings` и `/messages`. В чате история загружается по `before_id`, идентификаторы видимых сообщений передаются в `/messages/{user_id}/read` и `/me/messages/read`.
- Оформление Relay задают `frontend/src/styles/relay-theme.css` и `frontend/src/tg-mini/styles/`. Навигацию по ролям формируют `MiniShell` и `MiniBottomNav`.
- Auth: `TgAuthContext` + initData Telegram
- API: `frontend/src/tg-mini/api.ts` → `/api/tg-mini/...` и допущенные панельные маршруты (`/api/me/plan-configs`, `/api/configs/...` и др.)

---

## Конфигурация и запуск

| Файл | Роль |
|------|------|
| `backend/.env` | Секреты, БД, feature flags, порты |
| `backend/app/config.py` | Pydantic Settings (defaults) |
| `systemd/*.service` | Production: uvicorn через venv (`scripts/systemd-exec-*.sh`) |
| `install.sh` | Production: HTTP-default (`http_direct`), systemd, wizard; HTTPS/nginx — в UI |

**Типичные пути:**
- AntiZapret: `/root/antizapret` (`antizapret_path`)
- Бэкапы: `/var/backups/adminpanelaz`
- БД: `backend/data/adminpanel.db`
- CIDR: `backend/data/cidr/cidr.db`

**Порты:** backend `:8000` (prod systemd); frontend Vite `:5173` (только локальная разработка).

---

## Быстрая навигация «хочу изменить X»

| Задача | Куда идти |
|--------|-----------|
| Новый API endpoint | `backend/app/routers/` + `schemas.py` + `frontend/src/api/client.ts` |
| UI страница | `frontend/src/pages/` + `components/` |
| Логика VPN на узле | `node_adapter.py`, `antizapret.py` |
| Блокировка/лимит клиента | `client_access` router, `WgAccessPolicy` / `OpenVpnAccessPolicy` |
| CIDR deploy | `services/cidr/pipeline/` |
| Telegram-команда | `services/telegram_bot_handlers/` |
| Feature flag | `services/feature_toggles.py` + `FeatureGuardRoute` на фронте |
| User doc для UI-раздела | `docs/<module>.md` или `docs/nastrojki/<section>.md` + строка в [`docs/README.md`](README.md) |
| Миграция БД | `database.py` → `run_db_migrations()` |
| Фоновая задача | `background_tasks.py` + `tasks` router |

---

## Роли пользователей

- **admin** — полный доступ, узлы, warper, telegram
- **user** — свои конфиги + опционально whitelist (`user_config_access`) и флаг `can_create_configs`; без NOC/журналов/маршрутизации

---

## Связанные документы

### Пользовательские руководства

- [`docs/README.md`](README.md) — оглавление всех инструкций
- [`docs/nastrojki/README.md`](nastrojki/README.md) — настройки панели
- [`docs/Telegram.md`](Telegram.md) — Telegram-интеграция
- [`docs/GeoIP.md`](GeoIP.md) — локальная GeoIP (MaxMind)

### Разработка и эксплуатация

- [`README.md`](../README.md) — установка, возможности, ссылки на user docs
- [`SECURITY.md`](../SECURITY.md) — безопасность
- [`CHANGELOG.md`](../CHANGELOG.md) — история изменений
- [`docs/NodeSync.md`](NodeSync.md) — HA / sync groups (API, ограничения)
- [`docs/PROJECT_MAP.md`](PROJECT_MAP.md) — этот файл
