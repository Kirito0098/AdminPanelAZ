# Участие в разработке AdminPanelAZ

Гайд для тех, кто помогает с панелью: договорённости по коду и команды проверок.

Пользовательские инструкции (для админов VPN): [`docs/README.md`](docs/README.md).
Карта кода: [`docs/PROJECT_MAP.md`](docs/PROJECT_MAP.md).
Безопасность: [`SECURITY.md`](SECURITY.md).

---

## Договорённости по коду

1. **Границы хоста:** не трогать `/root/antizapret` и живой VPN runtime без явной задачи. VPN-операции — через **LocalAdapter / RemoteAdapter** (`node_adapter`), а не хардкод путей контроллера.
2. **Документация:** пользовательские тексты — простой русский в `docs/` и `docs/nastrojki/`. Новые/переименованные страницы и секции настроек — обновить соответствующий user-doc и таблицы в [`docs/PROJECT_MAP.md`](docs/PROJECT_MAP.md).
3. **API:** тонкие роутеры, логика в `backend/app/services/`; фронт ходит в API через `frontend/src/api/client.ts`.
4. **Фичи:** учитывать feature toggles и активный узел (`FeatureModulesContext`, `NodeContext`).
5. **Секреты:** `.env`, ключи, `*.pem`, GeoIP `*.mmdb` — только локально.
6. **Проверки:** как в CI — ruff, bandit, eslint (advisory), shellcheck `-S warning` для `install.sh` и `scripts/*.sh`.
7. **Ключ NodeSource:** `install.sh` принимает ключ репозитория NodeSource только с отпечатком `NODESOURCE_KEY_FINGERPRINT`. Если NodeSource сменит ключ, установка Node.js остановится с ошибкой «Ключ NodeSource не совпал». Тогда сверить новый отпечаток с [инструкцией NodeSource](https://github.com/nodesource/distributions) и обновить `NODESOURCE_KEY_FINGERPRINT` в `install.sh` и `NODESOURCE_FPR` в `scripts/test-install-nodejs-lts.sh`.
8. **Ветки релиза и Dependabot:** изменения идут в `release/X.Y.Z`, в `main` — одним PR, когда релиз готов. Создав новую `release/X.Y.Z`, первым коммитом в ней переключите `target-branch` в `.github/dependabot.yml` на эту ветку. Dependabot читает файл только из `main`, поэтому новое значение заработает после merge этой ветки в `main`; до этого его PR в старую ветку релиза закрывайте без merge.

Security-критичные зоны (auth, middleware, public download, telegram webhook, rate limit) — правки с отдельным ревью безопасности.

---

## Быстрый старт для разработчика

1. Клон репозитория, Python/Node как в README / `install.sh` (или локальный venv + `frontend` npm).
2. Прогоны перед PR:

   | Что | Команда |
   | --- | --- |
   | Линт бэкенда | `backend/.venv/bin/ruff check backend/` |
   | Один тест-файл | `cd backend && .venv/bin/python -m pytest tests/<файл>` |
   | Срез без тяжёлых | `cd backend && .venv/bin/python -m pytest -m "not slow"` |
   | Весь бэкенд | `cd backend && .venv/bin/python -m pytest` |
   | Фронтенд | `cd frontend && npm run typecheck && npm run lint` |
   | Сборка UI | `cd frontend && npm run build:all` |
   | Проверка бандла | `cd frontend && npm run check:bundle` |

3. PR: понятное описание, зелёный CI. Крупные изменения — отдельными reviewable коммитами, ветка — активная `release/X.Y.Z`.

Вопросы и идеи по продукту: [Fider](https://claymore0098.fider.io/). Баги безопасности — см. [`SECURITY.md`](SECURITY.md).
