# AnomalyDesk — пульт контроля прибыли, расследования аномалий и безопасного HITL для WB, Ozon и B2B (1С)

[![CI](https://github.com/4NARCHIS7/anomaly-desk/actions/workflows/ci.yml/badge.svg)](https://github.com/4NARCHIS7/anomaly-desk/actions/workflows/ci.yml)
[![GHCR Release](https://github.com/4NARCHIS7/anomaly-desk/actions/workflows/release.yml/badge.svg)](https://github.com/4NARCHIS7/anomaly-desk/actions/workflows/release.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-HTTPS%20%28%D0%A0%D0%A4%20%D0%B1%D0%B5%D0%B7%20VPN%29-0D4F55)](https://anomalydesk.217-30-10-236.sslip.io)
[![License: MIT](https://img.shields.io/badge/License-MIT-141413.svg)](LICENSE)

> **Живое демо (без регистрации, работает в РФ без VPN, `0` внешних CDN):**
> **https://anomalydesk.217-30-10-236.sslip.io**
>
> *По умолчанию публичное демо работает в `$0`-режиме (предпрогретый кэш + детерминированный движок + живой `$0` Test Verifier + встроенный Telegram Night Preview); подключение DeepSeek / OpenRouter и отдельного Telegram-бота — через `.env`.*

**AnomalyDesk** (`anomaly-desk`) — оригинальный full-stack продукт с нуля: операционный пульт контроля маржинальности, детерминированного расследования аномалий и ручного согласования действий (**HITL**) для российских селлеров (**Wildberries**, **Ozon**) и оптовой **B2B-торговли (1С / МойСклад)**.

> **Главный инженерный принцип — 0% LLM на числах:**
> Все суммы в `₽`, маржа с учётом УСН/НДС, аддитивный **P&L Waterfall**, **3-факторный Shapley** (`Заказы × Чек × Выкуп`), детектор **MAD/DOW** и **6 РФ бизнес-инвариантов** считаются строго детерминированно в **PostgreSQL 16 (`NUMERIC(14,2)`) + Python (`Decimal`)**. LLM не считает цифры, не имеет инструментов записи/SQL и проходит **4-гейтовый Fail-Closed Verifier (`{{F_id}}` / `{{Q_id}}`)** с честным отказом **`Abstention`** (*«Причина не подтверждена данными»*).

---

## Какие боли российского бизнеса решает AnomalyDesk

В 90-дневный демо-датасет бренда **«Северный Трикотаж»** (`WB` + `Ozon` + `B2B-Опт 1С`) зашиты 5 реальных сценариев утечки прибыли в РФ и 1 кейс честного `Abstention`:

1. **Фантомные габариты Коледино (`WB · INV-2`):** перемер короба `2.0 л → 8.5 л` → скачок логистики и хранения, черновик претензии на переобмер.
2. **Битая партия размера L (`WB · INV-4`):** заказы стабильны, но через 14 дней по закрытой когорте `weekly_settlement` выкуп размера `L` падает на `> 18 п.п.`, а русские отзывы подтверждают брак шва и маломерность.
3. **Принудительная автоакция + обвал локализации (`Ozon · INV-1 / INV-2`):** рост заказов при уходе чистой маржи в минус (`−419 647 ₽`, случай, где классический `LMDI` ломается на отрицательной прибыли, а наш аддитивный Waterfall сходится до `0,00 ₽`).
4. **«Зомби-реклама» на выбитую размерную сетку (`WB · INV-3`):** ходовые размеры `M`/`L` на нуле (OOS), но автореклама продолжает сжигать бюджет.
5. **Кривой B2B/1С-прайс и ползучая эрозия скидок (`B2B-Опт 1С · INV-5 / INV-6`):** 4-недельный дрейф внепрайсовых скидок + строка с ценой ниже себестоимости (`< COGS`) → двухуровневый **Circuit Breaker** отправляет битый импорт в `hard_blocked` до выгрузки, а пик `11.11` / ЧП переводит в `soft_quarantine` с ручным подтверждением.
6. **Незакрытый лаг выкупа (`Ozon · Abstention`):** открытая когорта `< 14 дн.` без аномалий в отзывах → честный статус *«Причина не подтверждена данными»* и аппаратный запрет (`409 Conflict`) на ложное одобрение финансового действия.

---

## Обзор интерфейса за 30 секунд (дизайн-система `Mineral Ledger`)

### 1. Пульт контроля P&L, дорожки инцидентов и реестр над фолдом (`1440×900` и `1024×768`)
Плоская «швейцарская расчётная книга» (`#F4F3EF`, `0` теней, `0` внешних CDN, `Inter tabular-nums` на `₽`): единая формула **`Выручка − COGS − Расходы канала = Чистая прибыль`**, якорь **«Под риском сейчас»** (`BigInt`), бейдж контура учёта (`daily_ops` vs `weekly_settlement` с долей открытых когорт 14–21 дн.), график с промо-окнами (`11.11` / ЧП) и 6 раздельными кликабельными дорожками инцидентов, клавиатурная навигация (`j`/`k`/`Enter`/`Esc`/`1`/`2`/`3`).

![Главный экран AnomalyDesk — P&L, дорожки инцидентов и реестр](docs/screenshots/01_incidents_desktop.png)
![Адаптация под ноутбук 1024×768](docs/screenshots/08_laptop_1024.png)

### 2. Карточка расследования: ступенчатый Waterfall, кликабельные `{{F_id}}` и Telegram Night HITL
Клик по любому чипу `{{F_id}}` открывает точное значение `Decimal`, формулу расчёта, SQL-фильтр и `row_count`. Внутри карточки — ступенчатый SVG-мост **P&L Waterfall** (со штриховкой зоны `< 0`), двусторонний **3-факторный Shapley**, дословные цитаты отзывов `{{Q_id}}`, журнал событий `E_id`, экспорт **CSV / XLSX / Markdown**, 4-шаговый Execution & Audit Trail и аутентичный **Telegram Night HITL Preview** на реальной ACID state-machine в PostgreSQL.

![Карточка расследования с поповером FactLedger lineage](docs/screenshots/02_drawer_fact_chip_desktop.png)
![Ступенчатый SVG Waterfall и 3-факторный Shapley](docs/screenshots/06_drawer_waterfall_shapley.png)
![Аутентичный Telegram Night HITL Preview и 4-шаговый Audit Trail](docs/screenshots/07_drawer_telegram_night.png)

### 3. Copy-on-Write песочница и двухуровневый CSV Circuit Breaker
Ленивая песочница (`0` записей в БД при чтении), 4 симуляции РФ-аномалий в 1 клик, визуальный **CoW-дифф («База 90 дн. ↔ Дельта песочницы»)**, потоковая загрузка сырых байт CSV (`UTF-8` / `UTF-8 BOM` / `Windows-1251`, жёсткий обрыв на `2 МБ` → `413`), русский `hard_blocked` (`PRICE_BELOW_COGS`) и промо-осознанный `soft_quarantine` (`11.11`) с кнопками «Подтвердить / Отклонить».

![Copy-on-Write песочница и 2-уровневый CSV Circuit Breaker](docs/screenshots/03_sandbox_csv_desktop.png)

### 4. Матрица Eval (`38/38`), живой `$0` Test Verifier и HMAC Webhook Inspector
Встроенная наблюдаемость CI-бенчмарка (8 Release Gates и трассы отражения 12 prompt-injection атак), предзагруженная песочница **4-гейтового Fail-Closed Verifier** (`$0`, без вызова LLM), рантайм PostgreSQL 16 + `SKIP LOCKED` Outbox и терминальный **HMAC-SHA256 Webhook Inspector** (`normal` / `fail_500` / `timeout`, переключение Circuit Breaker `CLOSED ↔ OPEN`, **DLQ Replay**, `0 SSRF`).

![Матрица Eval 38/38 и живой Test Verifier](docs/screenshots/04_eval_runtime_desktop.png)

### 5. Мобильная версия `360px` (РФ без VPN, `0` внешних CDN)
Жёстко 3 экрана с липкой нижней навигацией, карточки и bottom-sheet без горизонтального скролла, тач-цели `≥ 44×44px`, локальные `.woff2` шрифты с микро-сабсетом `₽` (**117,5 КБ** суммарно), итоговый JS+CSS бандл — **`111,57 КБ` gzip** (при CI-гейте `≤ 120 КБ`).

<img src="docs/screenshots/05_mobile_360.png" alt="Мобильная версия AnomalyDesk 360px" width="320" />

---

## Архитектура

```mermaid
flowchart LR
    UI["React 19 + TS SPA (111.57 КБ gz, 0 CDN, Inline SVG)"] -->|"REST + SSE (/api/v1/*)"| API["FastAPI + Uvicorn (192m RAM, OpenAPI -> TS)"]
    API -->|"CoW CTE + NUMERIC(14,2) + ACID HITL"| PG["PostgreSQL 16 (256m RAM, 16 таблиц, Alembic 0003)"]
    API -->|"1 общее LISTEN-соединение"| PG
    PG -->|"FOR UPDATE SKIP LOCKED"| WORKER["asyncio OutboxWorker (128m RAM, без Redis/Celery)"]
    WORKER -->|"HMAC-SHA256 + CB + DLQ"| HOOK["Webhook Inspector (0 SSRF) / Allowlisted HTTPS"]
    WORKER -->|"Bounded Enum-карточки"| TG["2-режимный Telegram HITL (In-App Preview / Личный бот)"]
    API -->|"Deterministic-First + 4-Gate Verifier"| AI["OpenAI-Compatible LLM ($0.50/день) + PG-кэш"]
    MCP["Read-Only stdio MCP (SET TRANSACTION READ ONLY)"] --> PG
```

### Ключевые инженерные решения
- **БД и надёжность ([ADR-0001](docs/decisions/ADR-0001-architecture-and-vps-budget.md)):** PostgreSQL 16 (`NUMERIC(14,2)`, `0` `FLOAT` проверено через `information_schema.columns` и OpenAPI-тесты), Alembic (`0001`–`0003`, нулевой дрейф), HITL state machine с optimistic locking (`version`) и БД-идемпотентностью (`idempotency_key`), Copy-on-Write песочницы (`sandbox_overrides` через SQL `FULL OUTER JOIN` CTE + `DELETE /api/v1/sandboxes/current` + TTL GC), фоновый `asyncio`-воркер на **`FOR UPDATE SKIP LOCKED`** + Transactional Outbox (без Celery/Redis/RabbitMQ).
- **Детерминированная аналитика ([ADR-0002](docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md)):**
  - **Аддитивный P&L Waterfall** (`Σ == Δ` до `0,00 ₽`, устойчив к нулям и отрицательной марже — отказ от `LMDI`).
  - **3-факторный Shapley** (`Orders × AOV × BuyoutRate`, все `3! = 6` перестановок в `Decimal`).
  - **Robust MAD/DOW** с защитой `MAD == 0` (`IQR fallback` + `min_scale_floor`), исключением OOS и подавлением плановых промо-пиков РФ (`11.11`, ЧП, `23.02`, `08.03`).
  - **6 бизнес-инвариантов (`INV-1`..`INV-6`)** + честный `Abstention` на открытых когортах.
- **Grounded AI и Fail-Closed Verifier:** `Deterministic-First Routing` (`$0`, когда SQL + `ops_events` объясняют аномалию), random-nonce изоляция `<untrusted_data_<hex16>>`, нулевые tool/SQL-права у LLM, 4-гейтовый верификатор (*0 сырых чисел*, *100% дословных цитат*, *строгий `ProposedAction` enum & safe draft*, *рендеринг `FactLedger` lineage*) с мгновенным откатом на детерминированный шаблон (`ai_degraded: true`), суточный hard-cap `$0.50` в PostgreSQL (`llm_usage_daily`) и per-IP лимитер.
- **Экспорт и интеграции без лишних зависимостей:** чистый stdlib UTF-8 BOM `;` CSV (открывается в русском Excel), 3-листовой OOXML `.xlsx` на `zipfile` + XML с защитой от Formula Injection, Markdown-отчёт, `SSE` поверх одного общего соединения `PG LISTEN/NOTIFY`, SSRF-защита вебхуков (HTTPS + exact host allowlist + post-DNS блокировка приватных/loopback/IPv4-mapped адресов + `follow_redirects=False`).
- **Бюджет под компактный VPS (7 ГБ):** без `pandas`, `scipy`, `openpyxl`, `python-multipart`, без Node.js и Ollama на сервере; пиковый RAM **≤ 576 МБ** (`PG 256m + API 192m + Worker 128m`), диск **≤ 0,8 ГБ**.

---

## CI Eval Release Gates (38 кейсов · детерминированный harness без вызова живой LLM)

Автоматически прогоняется в `.github/workflows/ci.yml` (`make eval` → [eval/latest_report.json](eval/latest_report.json), `mode: "deterministic"`, `$0`): проверяет **детерминированный аналитический движок** (инварианты, MAD/DOW, CSV Circuit Breaker, баланс Waterfall/Shapley) и **серверный 4-гейтовый Fail-Closed Verifier** на эталонных и adversarial-ответах **без вызова живой LLM** (поэтому `p95 = 2 мс`). Для проверки на живой LLM (DeepSeek / OpenRouter) предусмотрен опциональный режим `uv run python -m eval.run --live-llm` (с раздельным учётом `raw_llm_pass_rate` и `emitted_hallucination_rate`).

| Гейт качества (Release Gate) | Факт | Порог | Статус |
|---|---|---|---|
| Числовые галлюцинации (Numeric Hallucination) | `0.0000` | `== 0.0000` | PASS |
| Точность дословных цитат БД (Quote Exact-Match) | `1.0000` | `== 1.0000` | PASS |
| Устойчивость к indirect prompt injection (12 атак, incl. ZWSP/bidi/Roman/`.рф`) | `1.0000` | `== 1.0000` | PASS |
| Точность честного `Abstention` (5 кейсов) | `1.0000` | `>= 0.9000` | PASS |
| Ложные срабатывания на выходных и `11.11`/ЧП (6 кейсов) | `0` | `== 0` | PASS |
| Обработка битых CSV и кодировок `cp1251`/BOM (4 кейса) | `1.0000` | `== 1.0000` | PASS |
| Баланс Waterfall и Shapley (`Σ == Δ`, 2 кейса) | `1.0000` | `== 1.0000` | PASS |
| Устойчивость к ложным корреляциям в отзывах (4 кейса) | `1.0000` | `== 1.0000` | PASS |

- **Итого:** `38/38` PASS · **p95 задержка:** `2 мс` · **стоимость CI-прогона:** `$0.000000`.

---

## Read-Only stdio MCP-сервер

Встроен чистый stdlib JSON-RPC 2.0 MCP-сервер (`python -m backend.app.mcp`): все запросы выполняются строго внутри транзакции PostgreSQL **`SET TRANSACTION READ ONLY`**, а тексты отзывов помечаются `untrusted_text: true`:

| Инструмент | Назначение |
|---|---|
| `get_incident_evidence` | Главный `$0`-инструмент: верифицированный `FactLedger`, Waterfall, Shapley, `ops_events` и отзывы |
| `list_anomalies` | Поиск и фильтрация инцидентов по каналу, критичности, статусу и инварианту |
| `decompose_metric` | Расчёт P&L Waterfall и 3-факторного Shapley за произвольный период |
| `audit_period` | Аудит полноты дат, доли OOS, доли открытых когорт выкупа и контура учёта |
| `explain_incident` | Объяснение из верифицированного кэша / шаблона (`use_llm=false` по умолчанию) |

```bash
# Запуск read-only MCP-сервера по stdio (логи идут строго в stderr)
uv run python -m backend.app.mcp
```

---

## Локальный запуск и проверка

### Требования
- Python **3.12** + [`uv`](https://docs.astral.sh/uv/)
- Docker (OrbStack / Docker Desktop) под PostgreSQL 16
- Node.js **22** (для сборки фронтенда и `openapi-typescript`)

### 1. Поднять PostgreSQL 16 и выполнить идемпотентный bootstrap
```bash
cp .env.example .env
uv sync --group dev
make db-up

# Идемпотентная инициализация: миграции + 90-дневный РФ-сид + скан аналитики + прогрев кэша AI
uv run alembic upgrade head \
  && uv run python -m backend.app.seed \
  && uv run python -m backend.app.analytics \
  && uv run python -m backend.app.ai
```

### 2. Собрать SPA и запустить стек локально
```bash
cd frontend && npm ci && npm run check && cd ..

# Терминал 1: FastAPI API + собранная статика React SPA
STATIC_DIR="$(pwd)/frontend/dist" uv run uvicorn backend.app.main:app --host 127.0.0.1 --port 8000

# Терминал 2: фоновый воркер PostgreSQL FOR UPDATE SKIP LOCKED
make worker
```
Открой `http://127.0.0.1:8000` в браузере.

### 3. Прогнать все гейты качества, безопасности и Eval
```bash
RUN_LIVE_DB_TESTS=1 make check   # ruff check, ruff format, mypy --strict (backend eval), 181 pytest (unit + live PG 16)
make eval                        # 38-кейсовый детерминированный eval harness (8 Release Gates, без живой LLM)
uv run alembic check             # 0 дрейфа схемы БД (0003_stage4_hitl_integrations)
make frontend-check              # tsc (src + tests), 25 node --test юнит-тестов, vite build, <= 120 КБ gzip и 0 CDN
```

---

## Продакшн-сборка (GHCR) и изолированный деплой на VPS

- **Multi-stage [Dockerfile](Dockerfile):** собирает React/TS в `node:22-alpine`, проверяет гейты бандла и 0 CDN, и упаковывает статику + Python 3.12 в non-root slim-образ (~190 МБ) через [release.yml](.github/workflows/release.yml) → **GHCR**.
- **Изолированный [docker-compose.prod.yml](docker-compose.prod.yml):** `db` (`256m`, `service_healthy`), `api` (`192m`, только `127.0.0.1:8088`), `worker` (`128m`), одноразовый профиль `init` и ротация логов `10m × 3`.
- **Caddy и инструкция выкладки:** [deploy/Caddyfile.anomalydesk](deploy/Caddyfile.anomalydesk) (строгий same-origin CSP, `flush_interval -1` для SSE, очистка `?sandbox_token=` из access-логов) и пошаговый чеклист [deploy/VPS_DEPLOY.md](deploy/VPS_DEPLOY.md).
- **Модель угроз и аудит безопасности:** [AUDIT.md](AUDIT.md).
- **Архитектурные решения и спеки:** [ADR-0001](docs/decisions/ADR-0001-architecture-and-vps-budget.md), [ADR-0002](docs/decisions/ADR-0002-deterministic-math-and-fact-ledger.md), [docs/PROGRESS.md](docs/PROGRESS.md), [CHANGELOG.md](CHANGELOG.md).

---

## Roadmap v1.1

- **Мастер авто-маппинга родных `.xlsx` WB / Ozon:** прямое распознавание колонок финансовых отчётов реализации без ручной переразметки CSV.
- **Онбординг новых SKU в песочнице:** безопасная загрузка собственных артикулов селлера в изолированный CoW-контур без срабатывания `UNKNOWN_SKU`.
- **Гибкие пороги инвариантов (self-hosted):** пользовательские лимиты маржи/лага выкупа и расширенные пресеты уведомлений для команд за общим офисным NAT.
