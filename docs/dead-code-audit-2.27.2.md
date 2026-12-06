# Аудит мёртвого кода — AdminPanelAZ (release/2.27.2, HEAD 8295cbf3)

Только анализ на момент снятия (HEAD 8295cbf3). Чистка выполнена отдельной фазой 2: пункты с ✅ удалены, итог — в §7 (baskets A–D). Хвостовая чистка §7.4 закрыта в basket D — §7.5.
Команда `dead-code-audit`: backend-analyst (t1, t6), frontend-analyst (t2, t5), infra-analyst (t3, t7), консолидация (t4, t8).
Единственная правка за рамками «только анализ» — включены `noUnusedLocals`/`noUnusedParameters` в `frontend/tsconfig.json` (typecheck после этого чист, новых локальных мёртвых символов не вскрыл).

## Pass 2 — расширенный охват (t5/t6/t7)

Второй проход по областям, помеченным в pass 1 как «вне охвата»: props-поля, неиспользуемые
параметры, мёртвые ветки внутри функций, поля моделей, орфаны в docs/plans/deploy.

### P2-1. Backend — расширенный (t6)
- **Мёртвые ветки внутри функций — 0.** Рекурсивный AST по телам/if/for/try/match: недостижимого кода 0, константных условий 0 (37 `while True:` — живые циклы воркеров).
- **Неиспользуемые параметры — 25 реальных** (ruff ARG + сверка всех call-site) — ✅ удалено. Примеры: `node_manager.py:113 store_api_key(db_key_hash)` — все 3 вызова передают `""`; `panel_publish_info.py:708/977` (`ssl_cert_suggestions`, `backend_port`); `noc_report.py:119` (`until` игнорируется — кандидат на баг); `deliver_approved_request(…, plan)` не использует `plan`; `build_deep_health app_root`; 4 FastAPI-функции с неиспользуемым `request`. Контрактные (SQLAlchemy events, hook-бэкенды, `progress_updater`, `require_admin`, catch-all path-параметры) — не зачислены.
  > Удалены из сигнатур и всех вызовов; каскадно убраны ещё 2 параметра (`_webhook_url_for_upgrade(db)`, `pending_deletion_conflict(db)`). `noc_report` `until` удалён без изменения поведения; кандидат-баг «период не ограничен сверху» в basket C закрыт как «не баг»: пересечение с `[since, until)` обрезается в `_session_active_interval` (см. §7.3 п.6).
- **Мёртвые поля моделей**: `node_transport.py` `display_name` и `id` — не читаются никогда — ✅ удалены (basket C). `TrafficHaContext.aggregation_mode` — не мёртвое, но настройка не используется backend'ом (default `"sum"` уходит на фронт) — ✅ оставлено с пометкой-комментарием: удаление изменило бы JSON-контракт ради поля без потребителей (§7.3 п.4).

### P2-2. Frontend — расширенный (t5)
Прогоны: `tsc --noEmit --noUnusedLocals --noUnusedParameters --allowUnreachableCode false` → 0 диагностик.
Примечание: tsc 5.9.3 НЕ ловит `if(true)/if(false)`, одинаковые `?:`, пустые catch-биндинги — они найдены вручную ниже.
- **Props-поля**: «передаётся, но не читается» — 0. Ни один call-site не передаёт — 66 (31 `className` + 35 прочих); из них **16 без default ⇒ внутри всегда `undefined` ⇒ ветки по ним мертвы** (полный перечень путей:строк в output t5) — ✅ удалено (42 файла, значения заинлайнены).
- **Параметры**: tsc чист; `_`-префикс 16 (намеренно); пустых catch-биндингов нет (340 catch без переменной) — ✅ `noUnusedLocals`/`noUnusedParameters` уже включены в tsconfig.
- **Мёртвые ветки**: одинаковые `?:` (3) — `SecretsRotationWizard:75`, `publishWizardUi:288`, `tg-mini/pages/Configs:500`; недостижимый default при исчерпывающем switch (5) — `SecretsRotationWizard:128/147`, `ui/BackgroundTaskProgress:20`, `lib/closedAccess:74`, `pages/SettingsPage:268`; case=default (1) — `lib/actionLogDetails:397`; пустых catch 38 (полный список в output t5); union-значения нигде не производятся — `FieldLayout 'list'` (`antizapretConfigSchema:15`), `BulkAction 'block_perm'` (`ConfigCardsSection:103`); мёртвые поля `SIDEBAR_NAV.pinned/.footer` (`sidebarNav.ts:122/124`) — ✅ закрыто в basket D (§7.5): ветки, union-значения и мёртвые поля `SIDEBAR_NAV` убраны; 38 пустых catch оставлены осознанно — намеренный best-effort, не мёртвый код.

### P2-3. Infra — docs/plans/deploy (t7)
- «deploy/ вне nginx» — ПУСТО (deploy/ = только deploy/nginx/).
- **В git мёртвых файлов docs/ НЕТ** — все 47 отслеживаемых имеют входящие ссылки. Мёртвое лежит в gitignored-локали + tmp-артефакты.
- F1 [high] `docs/dead-code-audit-2.27.2.md.dsh-remote-edit-*.tmp` — осиротевший 0-байтовый tmp рядом с отчётом. — ✅ удалён.
- F2 [medium] `plans/` целиком (5 файлов, 76K, gitignored, 0 ссылок, под release/2.26.6). — ✅ удалено в basket D (бэкап вне репо, см. §7.5).
- F3 [medium] 14 орфан-планов в `docs/superpowers/plans/` (фичи уже в 2.27.0). — ✅ удалено в basket D: 14 планов + `README.md`, каталог `docs/superpowers/plans/` удалён.
- F4 [medium] 6 орфан-файлов в `docs/superpowers/specs/` + INDEX.md без входящей ссылки. — ✅ закрыто в basket D: 4 орфан-спеки 2.26.6 в корне `specs/` удалены точечно, `specs/INDEX.md` удалён, остальные орфан-файлы ушли вместе с архивом (F5); живой спек 2.28.x сохранён (§7.5).
- F5 [low] `docs/superpowers/` (66 файлов, 1.3 MB) — архив (INDEX помечает «target 2.26.6», релиза такого нет). — ✅ разобран в basket D: 66 → 1 файл (оставлен живой `specs/2026-11-24-frontend-artifact-per-commit-design.md`, target 2.28.x).
- F6 [low] 6 битых целей (CHANGELOG.md, plans/ponytail-audit.md). — ✅ закрыто в basket D: цель `plans/ponytail-audit.md` исчезла вместе с `plans/`; 5 целей в исторических записях `CHANGELOG.md` не переписывались осознанно.
- F7–F9 [info] `CONTRIBUTING.md:25` упоминает несуществующий `docs/plans/`; `docs/assets/telegram-promo/*.png` (12 файлов/17 MB) только из README; `docs/code-review-2026-09.md` (268 KB) — живой, но тяжёлый. — без изменений.

## Сводка по подсистемам

| Подсистема | Вердикт | Ключевые находки |
|---|---|---|
| backend/app (Python) | мёртвых модулей/классов/веток нет | 7 импортов, 3 эндпоинта + мёртвая цепочка, 52 символа с 0 ссылок, 5 legacy-алиасов, 65 констант (по факту 66) |
| frontend/src (React/TS) | мёртвых модулей/хуков/компонентов нет | 15 мёртвых экспортов, 38 CSS-классов + keyframes, 92 «лишних export» |
| scripts/deploy/agents/install | чисто в bash и python-агентах | 1 мёртвый nginx-шаблон, 1 устаревший скрипт mTLS, 1 legacy-ветка, 6 битых ссылок в доках |

## 1. Backend — backend/app (t1)

Методика: ruff (F401/F811/F841/F821 + ARG/ERA/B), AST-граф импортов 407 модулей + достижимость от app.main, инвентаризация 469 маршрутов и сверка с frontend/tests/scripts/install/docs, AST-индекс 5250 определений + подсчёт ссылок, grep -w, vulture, graphify.

### 1.1 Мёртвые модули — НЕТ
Все 407 модулей достижимы от app.main.

### 1.2 Неиспользуемые импорты — 7 (ruff F401) — ✅ закрыто
> 6 импортов удалены; `tg_mini/helpers.py` `_set_setting` оставлен как обязательный re-export через `tg_mini/__init__` с `# noqa: F401`. Ruff чист.
- backend/app/routers/tg_mini/helpers.py:19 — _set_setting
- backend/app/services/noc_report.py:29 — _set_setting
- backend/app/services/portal_redeem_lockout.py:5 — get_settings
- backend/app/services/public_download_rate_limit.py:5 — get_settings
- backend/app/services/telegram_bot.py:20 — handle_configs
- backend/app/services/telegram_bot.py:48 — handle_status
- backend/app/services/telegram_widgets/hub.py:18 — _get_setting

### 1.3 Эндпоинты без потребителя — 3 (+ мёртвая цепочка) — ✅ удалено (basket C)
- backend/app/routers/alert_rules.py:139 — POST /api/alert-rules/evaluate (ручной дубль фонового evaluate_alert_rules). Схема AlertRuleEvaluateResult (schemas.py:1201) используется только этим эндпоинтом.
- backend/app/routers/security.py:340 — POST /api/security/portal-readiness-check
- backend/app/routers/security.py:361 — POST /api/security/portal-readiness-prepare
  Цепочка, достижимая только отсюда: background_tasks.py:920 (task_portal_readiness), типы задач 97-98/128-129/178-181, modules/services/portal_readiness.py:1, scripts/nginx-portal-readiness.sh.
  > Статус basket C: эндпоинты и вся цепочка удалены, включая `scripts/test-nginx-portal-readiness.sh` — единственный потребитель удалённого скрипта (его авто-подхватывает `scripts/run-shell-tests.sh`, который запускает CI). Регрессия закрыта `backend/tests/test_dead_endpoints_removed.py` (5 тестов): маршруты отсутствуют в OpenAPI, POST на них даёт 404/405, соседние маршруты `alert-rules`/`security` по-прежнему зарегистрированы.

### 1.4 Символы с 0 ссылок — 52 (49 мёртвых + 3 намеренных) — ✅ закрыто (basket C)
Группы: 7 clear_*_cache; ~20 методов NodeAdapter/Local/Remote (warper-domains, get_awg2_client_stats, get_openvpn_data_source — фича выпилена); 4 ssl_context в node_transport.py + _has_ssh_credentials; 3 maybe_replicate_*; set_webhook/delete_webhook (async); diff_scenario_preset; TrafficCollectorService.reset_traffic; find_config_by_name; get_preset; restart_node_agent; resolve_public_base_url; check_panel_update_in_thread; run_grace_cleanup; handle_link_code; _unlock_codes_enabled; _ha_sync_awg2_from_active и др. (полный перечень путей:строк — в output задачи t1).
> Статус basket C: 49 мёртвых символов удалены; 3 намеренных сохранены — `_TelegramJwksClient.fetch_data`, `clear_all_for_tests`, `reset_bot_api_sync_client_for_tests`. Живые одноимённые сущности (`reset_traffic` в routers/traffic.py, `enqueue_maybe_replicate_*`, `maybe_replicate_config_metadata/policy_op`) не тронуты; остаточных ссылок нет, кроме этого отчёта.

### 1.5 Legacy-алиасы без потребителей — 5 — ✅ удалено
noc_report.py:1067, :1068, :1069, :1175; node_status_notify.py:248.

### 1.6 Неиспользуемые константы — 65 (по факту 66) — ✅ удалено (basket C)
17 словарей/синглтонов (вкл. antizapret_service:1578) + 48 i18n-строк telegram_bot_i18n.py (полный перечень в output t1).
> Статус basket C: удалено 66 констант — 17 словарей/синглтонов + 48 i18n-имён + `SETTINGS_SECTION_LABELS`, упомянутый в том же пункте отдельно. Заодно убраны осиротевшие комментарии и опустевшие секции i18n (Security/Monitor/AdminNotify).

### 1.7 Мёртвые ветки/классы — 0
AST не находит недостижимого кода; 66 «только в своём файле» — живые.

## 2. Frontend — frontend/src (t2)

Методика: tsc --noEmit (0 ошибок), eslint --quiet (0), TS language service findReferences по 1673 экспортам, DFS достижимости модулей, скан CSS-классов, npm-deps и CSS-переменных. Важно: noUnusedLocals/noUnusedParameters включены (`true`) в ходе аудита ⇒ tsc ловит локальные мёртвые символы.

### 2.1 Мёртвых модулей/хуков/компонентов — НЕТ
462 файла; недостижим только vite-env.d.ts (ambient — норма).

### 2.2 Мёртвые экспорты — 15 (0 ссылок) — ✅ удалено
- api/http.ts:36 getToken() — @deprecated, вызовов нет.
- api/settings.ts:57 getUserConfigAccess, :61 setUserConfigAccess — мёртвые API-обёртки.
- lib/expectedNode.ts:15 getExpectedNodeId().
- lib/accessRequests.ts:8 REQUEST_TYPE_LABELS.
- lib/uiLabels.ts:22 connectionSourceLabel, :28 COL_REAL_IP.
- lib/vpnTypes.ts:55 vpnTypeLabel.
- tg-mini/api.ts:165 removeTgMePlanConfig.
- types.ts:340 ClientTemplate, :589 ConnectionLogsSnapshot, :953 TgMiniWarperStatus, :979 TgMiniAwg2Status, :2853 ConfirmDeletionsPayload.
- api/users.ts:24 UserProvisionSummary — дубль живого types.ts:2726, разошёлся на 5 полей. Удалять api/users.ts:24, не types.ts.
> Статус: все 15 удалены; `api/users.ts` теперь импортирует канонический `UserProvisionSummary` из `types.ts`.

### 2.3 Мёртвые CSS-классы — 38 + 1 @keyframes — ✅ удалено (45 селекторов)
styles/index.css (4): .px-safe:113, .orientation-compact-settings-section-header:151, .orientation-compact-settings-tab:156, .monitoring-chart-frame:278.
tg-mini/styles/tg-mini.css (33 класса от удалённых экранов Mini App + @keyframes tg-mini-pulse-dot:1242). Полный перечень — в отчёте t2 (§3).
> Статус: удалено 45 селекторов — 4 в `styles/index.css` и 41 строка в `tg-mini.css` (классы + `@keyframes`).

### 2.4 Избыточный export — 92 (используется только внутри своего файла) — ✅ 82 удалено, 10 осознанно оставлено
60 интерфейсов в types.ts + 23 в api/components/lib (полный перечень в отчёте t2 §4). Ещё 9 имеют ссылки только из тестов.
> Статус: 82 из 92 сняты (17 файлов + 2 мёртвых экспорта в basket C: `lib/vpnTypes.ts:49 protocolFullLabel`, `types.ts:933 TgMiniAwg2TopTraffic`). 10 не тронуты осознанно: 9 — импорты только из тестов (✅ закрыты в basket D, §7.5), 1 — `UserProvisionSummary`, сведённый к каноническому `types.ts` ещё в basket A.
> Статус basket D: 9 test-only экспортов сняты с публичного API и остались приватными (используются внутри своих модулей): `api/http.ts` — `unwrapErrorPayload`, `isNodeAgentAuthFailureDetail`, `REFRESH_TIMEOUT_MS`; `routing/providerFilters.ts` — `FilterableProvider`; `routing/utils.ts` — `statusMeta`, `SERVER_UNAVAILABLE_MESSAGE`; `lib/configCardUtils.ts` — `openvpnTransportFromClient`; `tg-mini/api.ts` — `setTgToken`, `refreshTgSession`. Тесты без потери покрытия переведены на публичные пути: `httpErrorPayload.test.ts` удалён (он проверял только приватный `unwrapErrorPayload`), остальные — на `statusBadgeVariant`, `buildClientConnectionMap`/`isConfigConnected`, `refreshTgSessionFromInitData` и прод-путь авторизации.

### 2.5 Дубли-ловушки (не мёртвое)
- formatRelative — ✅ дедуплицирован: единственная реализация `lib/datetime.ts:115`; `components/notifications/time.ts` удалён.
- SidebarNavGroup — компонент (components/nav/SidebarNavGroup.tsx:20) vs тип (components/nav/sidebarNav.ts:31) — ✅ проверено в basket C: разные живые сущности, оставлены без правок.

### 2.6 Ложные срабатывания (не удалять)
31 default-экспорт страниц/lazy-компонентов; .monitoring-slice-dot-0..6 (шаблонная строка); .recharts-*; .tg-mini-app (tg-mini.html:12); barrel api/client.ts — живой.

## 3. Infra — scripts/, deploy/, node_agent/, proxy_agent/, install.sh (t3)

Методика: матрица вызовов 108 скриптов; транзитивный анализ 782 bash-функций; shellcheck (30 SC2034 false positive из-за source, 0 SC2317); ruff+AST python-агентов (165 эндпоинтов, «NO PROD CALLER: 0»); env-ключи; 9 шаблонов deploy/nginx; systemd units.

### 3.1 Мёртвое
- D1 [high] deploy/nginx/adminpanelaz-http.conf.template — 0 ссылок; HTTP-only vhost; последнее изменение «Release 2.27.0». — ✅ удалён.
- D2 [medium] scripts/generate-mtls-certs.sh (69 стр.) — устаревший ручной mTLS; SECURITY.md пишет «устарела — используйте кнопку в UI»; дубль backend/app/services/node_mtls_certs.py. — ✅ удалён.
- D3 [low] legacy-ветка --with-daemon: install.sh (127/274/332-333/1669-1678/1855/1948-1957/2190/2287-2309), install-wizard.sh:908-922, install-ui.sh:281. — ✅ удалён полностью (t5; `--with-daemon` теперь ошибка «Неизвестный аргумент»).
- D4 [low] комментарии про legacy start.sh units: refresh-systemd-units.sh:3, adminpanel-menu.sh:856. — ✅ удалено в basket D: комментарии сняты, поведение не менялось.
- D5 [info] 6 битых ссылок в доках на несуществующие скрипты. — ✅ итог: ссылки на D1/D2 вычищены (SECURITY.md); цель `plans/ponytail-audit.md` исчезла вместе с `plans/` (F2); 5 целей в исторических записях `CHANGELOG.md` оставлены осознанно — см. F6.
- D6 [info] scripts/__pycache__/ — серверный артефакт, в git нет. — ✅ подтверждено в basket D: `git ls-files` = 0, каталог покрыт `.gitignore` (`**/__pycache__/`), удалять из репозитория нечего.

### 3.2 Чисто (не удалять)
Все 108 скриптов имеют production-вызовы; 782 bash-функции без мёртвых; python-агенты чистые; 165 эндпоинтов живые; env-ключи читаются; 5 systemd units и плейсхолдеры шаблонов — живые.

## 4. Кросс-сигнал (связка frontend ↔ backend)

- GET /users/{user_id}/config-access (backend/app/routers/users.py:2207) ↔ frontend/src/api/settings.ts:57.
- PUT /users/{user_id}/config-access (backend/app/routers/users.py:2219) ↔ frontend/src/api/settings.ts:61.
- DELETE /api/me/plan-configs/{index} (backend/app/routers/me.py:78) ↔ frontend/src/tg-mini/api.ts:165 (+ backend/tests/test_tg_mini_me_configs.py:260).

Админка ушла на provisioning-флоу; сервис app/services/config_access.py НЕ мёртв.

## 5. Рекомендации — статус чистки

1. Backend: ✅ 7 импортов (6 удалено + 1 noqa re-export), ✅ 5 legacy-алиасов, ✅ 3 эндпоинта + цепочка portal-readiness (с регрессионным тестом), ✅ 49 мёртвых символов (3 намеренных сохранены), ✅ 65 констант (по факту 66) — basket C закрыт (§7.3).
2. Frontend: ✅ noUnusedLocals/noUnusedParameters, ✅ 15 экспортов (вкл. 5 интерфейсов), ✅ 45 CSS-селекторов, ✅ 82 из 92 лишних export (вкл. 2 мёртвых — basket C), ✅ дубль UserProvisionSummary, ✅ две formatRelative, ✅ 9 test-only export, ✅ мёртвые ветки/union-значения/`SIDEBAR_NAV.pinned/.footer` — basket D (§7.5); 38 пустых catch оставлены как намеренные.
3. Infra: ✅ adminpanelaz-http.conf.template (D1), ✅ generate-mtls-certs.sh (D2), ✅ --with-daemon (D3), ✅ D4, ✅ D6 подтверждён, ✅ F2–F5, ✅ F6 (5 исторических CHANGELOG-целей оставлены) — basket D (§7.5).
4. Вне охвата: ✅ props-поля (66) и неиспользуемые параметры (25), ✅ мёртвые поля `node_transport.py`, ✅ решение по `noc_report until` (не баг); ✅ frontend-ветки внутри функций, ✅ docs/plans/deploy (F2–F5) — basket D (§7.5).

## 6. Сводка pass 2 (новые находки)

| Область | Находка |
|---|---|
| Backend: мёртвые ветки | 0 (недостижимого кода нет) |
| Backend: неиспользуемые параметры | 25 реальных (основная находка pass 2) |
| Backend: мёртвые поля моделей | 2 поля `node_transport.py` (`display_name`, `id`) + 1 неиспользуемая настройка |
| Frontend: props «не читается» | 66 (16 без default ⇒ ветки мертвы) |
| Frontend: неиспользуемые параметры | 0 (tsc чист, 16 намеренных `_`) |
| Frontend: мёртвые ветки | 3 одинаковых `?:`, 5 недостижимых default, 1 case=default, 38 пустых catch, 2 union-значения, 2 мёртвых поля |
| Infra: мёртвые файлы | F1 (tmp), F2 (plans/), F3/F4 (superpowers-орфаны), F5 (архив superpowers), F6 (битые ссылки) |

Сырые артефакты (вне репозитория): /tmp/deadcode-audit/{exports2,exports4,css3,frontend-props2,frontend-branches,frontend-deep}.mjs|.json (frontend); /tmp/dca/{transdead,pydead,routes,envkeys,srcused,docsgraph,linkcheck3}.py (infra).

## 7. Статус чистки (фаза 2): baskets A, B, C, D

Отчёт — снимок HEAD 8295cbf3; ниже — что удалено в baskets A/B/C/D. §7.4 (хвост) закрыт в basket D, детали и проверки — §7.5.
Проверки после правок: backend — `ruff check backend/` (чисто) и полный `pytest` (1718 passed); frontend — `npm run typecheck`, `npm run lint`, `npm run build:all` (basket C); installer — `bash -n` + `scripts/test-install-restarts-services.sh`, `scripts/test-install-publish-modes.sh` (basket A; в basket C installer не менялся). Все зелёные на момент обновления.

### 7.1 Сделано — basket A (мёртвый код)

| Пункт | Статус |
|---|---|
| §1.2 — 7 неиспользуемых импортов (F401) | ✅ 6 удалено; 1 (`_set_setting` в `tg_mini/helpers.py`) — обязательный re-export, помечен `# noqa: F401`; ruff чист |
| §1.5 — 5 legacy-алиасов | ✅ удалены (`noc_report.py` ×4, `node_status_notify.py` ×1) |
| §2.2 — 15 мёртвых экспортов (вкл. 5 интерфейсов в `types.ts`) | ✅ удалены; дубль `UserProvisionSummary` сведён к каноническому `types.ts` |
| §2.3 — CSS | ✅ 45 селекторов: 4 в `styles/index.css` + 41 в `tg-mini.css` (классы + `@keyframes tg-mini-pulse-dot`) |
| §3.1 D1 | ✅ `deploy/nginx/adminpanelaz-http.conf.template` удалён |
| §3.1 D2 | ✅ `scripts/generate-mtls-certs.sh` удалён, ссылки в доках вычищены |
| §3.1 D3 | ✅ `--with-daemon` удалён полностью (`install.sh`, `install-wizard.sh`, `install-ui.sh`, тесты); теперь жёсткая ошибка «Неизвестный аргумент» |
| P2-3 F1 | ✅ осиротевший `.tmp` рядом с отчётом отсутствует |

### 7.2 Сделано — basket B (безопасные дедупликации)

- ✅ 25 неиспользуемых параметров backend (+2 каскадных: `_webhook_url_for_upgrade(db)`, `pending_deletion_conflict(db)`) — §P2-1; ruff/pytest зелёные.
- ✅ 66 props, передававшихся но не читавшихся — §P2-2 (42 файла, значения заинлайнены).
- ✅ `formatRelative` дедуплицирован: единственная реализация `lib/datetime.ts:115`, `components/notifications/time.ts` удалён — §2.5.
- ✅ 80 из 92 избыточных экспортов сняты в basket B; ещё 2 мёртвых — в basket C (§7.3). 9 экспортов с импортами только из тестов закрыты в basket D (§7.5); дубль `UserProvisionSummary` сведён к каноническому `types.ts` в basket A.

### 7.3 Сделано — basket C (финальная чистка)

1. ✅ **3 эндпоинта без потребителя + мёртвая цепочка** (§1.3): удалены `POST /api/alert-rules/evaluate` (+ `AlertRuleEvaluateResult`/`AlertRuleEvaluateResponse`), `POST /api/security/portal-readiness-check`, `POST /api/security/portal-readiness-prepare` (+ общий `_post_portal_readiness`); цепочка `background_tasks.task_portal_readiness` (типы 97-98/128-129/178-181), `services/portal_readiness.py`, `scripts/nginx-portal-readiness.sh`, а также `scripts/test-nginx-portal-readiness.sh` (единственный потребитель удалённого скрипта, авто-подхват CI). Заодно убраны мёртвые guard-строки в `settings_vpn_network.py`/`site_diagnostics.py`, обновлён `docs/PROJECT_MAP.md`. Регрессия: `backend/tests/test_dead_endpoints_removed.py` (5 тестов — OpenAPI, 404/405, живые соседние маршруты, отсутствие task-типов и модуля).
2. ✅ **49 мёртвых символов** (§1.4) удалены; 3 намеренных сохранены: `_TelegramJwksClient.fetch_data`, `clear_all_for_tests`, `reset_bot_api_sync_client_for_tests`.
3. ✅ **65 неиспользуемых констант** (§1.6) удалено; по факту 66: 17 словарей/синглтонов + 48 i18n-имён + `SETTINGS_SECTION_LABELS`.
4. ✅ **Мёртвые поля моделей** (P2-1): `node_transport.py` `display_name`/`id` удалены; `TrafficHaContext.aggregation_mode` оставлено с пометкой-комментарием — удаление изменило бы JSON-контракт ради поля без потребителей.
5. ✅ **2 полностью мёртвых frontend-экспорта** (§2.4): `lib/vpnTypes.ts:49 protocolFullLabel`, `types.ts:933 TgMiniAwg2TopTraffic` удалены.
6. ✅ **Кандидат-баг `noc_report`** закрыт как «не баг»: верхняя граница намеренно не фильтруется в SQL, пересечение с `[since, until)` обрезается в `_session_active_interval`, строки после `until` на метрики не влияют. Решение зафиксировано docstring в `noc_report.py:119`.

### 7.4 Закрыто хвостовой чисткой — basket D

Пункты, остававшиеся вне baskets A–C, закрыты в basket D; детали — §7.5.

- ✅ Frontend мёртвые ветки/поля (§P2-2): 3 одинаковых `?:`, 5 недостижимых default, 1 case=default, 2 union-значения, `SIDEBAR_NAV.pinned/.footer` удалены. 38 пустых catch оставлены осознанно — намеренный best-effort (не мёртвый код).
- ✅ 9 экспортов с импортами только из тестов (§2.4) сняты с публичного API; тесты переведены на публичные пути или удалены вместе с проверявшимся символом.
- ✅ Docs/infra: D4 (комментарии про legacy start.sh units), D6 (`__pycache__` вне git — подтверждено), F2 (`plans/`), F3/F4 (орфаны `docs/superpowers/`), F5 (архив `superpowers/`, 66 → 1 файл), F6 (6 битых целей: 1 разрешена удалением `plans/`, 5 — исторические записи `CHANGELOG.md`).
- §2.6 — ложные срабатывания, не трогать.

### 7.5 Сделано — basket D (хвостовая чистка §7.4)

Код не менялся за рамками пунктов ниже; поведение панели сохранено. Frontend-правки — в `release/2.27.2` (basket D), infra-правки — коммит `4603d84c`.

| Пункт | Что сделано |
|---|---|
| §P2-2 мёртвые ветки | 3 одинаковых `?:` — `SecretsRotationWizard`, `publishWizardUi:288`, `tg-mini/pages/Configs:500`; 5 недостижимых `default` — `SecretsRotationWizard:128/147`, `ui/BackgroundTaskProgress:20`, `lib/closedAccess:74`, `pages/SettingsPage:268`; `case 'config_download'`=`default` — `lib/actionLogDetails:397`; union-значения — `FieldLayout` (`antizapretConfigSchema:15`, осталось `fieldLayout?: "grid"`) и `BulkAction 'block_perm'` (`ConfigCardsSection:103`); `SIDEBAR_NAV.pinned/.footer` — экспорт сужен до `Pick<SidebarNav, 'groups'>`, рантайм-навигация по-прежнему вычисляет `pinned`/`footer` для Layout |
| §P2-2 38 пустых catch | Оставлены осознанно: best-effort очистка/лог/фолбэк без изменения поведения — это не мёртвая ветка. Удаление потребовало бы менять обработку ошибок |
| §2.4 9 test-only экспортов | Сняты с публичного API (остались приватными): `api/http.ts` — `unwrapErrorPayload`, `isNodeAgentAuthFailureDetail`, `REFRESH_TIMEOUT_MS`; `routing/providerFilters.ts` — `FilterableProvider`; `routing/utils.ts` — `statusMeta`, `SERVER_UNAVAILABLE_MESSAGE`; `lib/configCardUtils.ts` — `openvpnTransportFromClient`; `tg-mini/api.ts` — `setTgToken`, `refreshTgSession`. Тесты переведены на публичные пути (`statusBadgeVariant`, `buildClientConnectionMap`/`isConfigConnected`, `refreshTgSessionFromInitData`); `api/httpErrorPayload.test.ts` удалён — он проверял только приватный `unwrapErrorPayload` |
| §3.1 D4 | Из `scripts/refresh-systemd-units.sh` и `scripts/adminpanel-menu.sh` сняты комментарии про legacy `start.sh` units (только комментарии, −2 строки) |
| §3.1 D6 | `scripts/__pycache__/` — серверный артефакт вне репозитория: в git не отслеживается, покрыт `.gitignore` |
| P2-3 F2 | `plans/` (5 файлов, 76K, 0 ссылок) удалён; бэкап вне репо |
| P2-3 F3/F4/F5 | Удалены 14 орфан-планов + `README.md`, 4 орфан-спеки 2.26.6 + `specs/INDEX.md` и остальной архив superpowers. Итог: 66 → 1 файл — оставлен живой `docs/superpowers/specs/2026-11-24-frontend-artifact-per-commit-design.md` (`status: approved`, `target_release: 2.28.x`), он не часть архива 2.26.6 |
| P2-3 F6 | Удаление `plans/` разрешило цель `plans/ponytail-audit.md`; 5 целей в исторических записях `CHANGELOG.md` (`Backlog-otkryto.md`, `Etapy-prompty.md`, `Idei.md`, `install-easy-wizard.sh`, `install-smoke-test.sh`) оставлены — история не переписывалась |

Удалённые gitignored-каталоги сохранены вне репо: `/tmp/deadcode-cleanup-backup-2.27.2/{plans,docs-superpowers}.tar.gz`; они же входят в приватный Gitea agent-sync снимок (`Claymore/AdminPanelAZ-agent`).

Проверки после последней правки basket D:
- frontend — `npm run typecheck`, `npm run lint`, `npm run build:all`, `vitest` — зелёные;
- infra — `bash -n scripts/refresh-systemd-units.sh scripts/adminpanel-menu.sh`, `pytest backend/tests/test_systemd_refresh.py` (9 passed), `git diff --check`;
- ссылки — повторный linkcheck: остались только 5 исторических записей `CHANGELOG.md`; путь `plans/ponytail-audit.md` больше не битый;
- согласованность отчёта с деревом — grep по путям, упомянутым в §7.4/§7.5: существующие файлы на месте, удалённые отсутствуют.
