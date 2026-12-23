# M10-clean — /unslop накопленного диффа M10-01…08

- **Статус:** РЕАЛИЗОВАНО в изолированной ветке. `m9-integration @ 4772030` и `main @ c16fe47` не тронуты; merge, push и deploy не выполнялись.
- **База:** `4738b6315b8db2abbf530a7fca90df8e0e9c7e61` (`m10-08-demo`, вершина M10).
- **Ветка:** `m10-clean`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-clean`.
- **Диапазон очистки:** `4772030..4738b63`.
- **Коммит очистки:** `d9dc5c33caf02314350fc2af2b7072cc0577f54c`.

## 1. Что убрано

| Файл | Удалено | Причина |
| --- | --- | --- |
| `backend/app/modules/hunting/contracts.py` | ссылка на `M10-tickets section 2.3` в module docstring | Мета-ссылка на тикет; инварианты контракта сохранены |
| `backend/app/modules/hunting/evidence_verifier.py` | `(M10-04, ...)` в module docstring | Мета-ссылка на тикет; A-3 и инвариант verbatim-цитат сохранены |
| `backend/app/modules/hunting/few_shot.py` | `(M10-06)`, `M10-04` в docstring адаптера | Мета-ссылка на тикет; A-4 и контурный few-shot сохранены |
| `backend/app/modules/hunting/generation_service.py` | перечень тикетов M10-03…07 в module docstring | Пересказ истории; авторизация до чтения и запрет выполнения AQL сохранены |
| `backend/app/modules/hunting/hunt_card_generator.py` | `(M10-04)`, `(M10-06)`, `M10-05` в docstrings | Мета-ссылки на тикеты; data policy и verified-quotes сохранены |
| `backend/app/modules/hunting/relevance_gate.py` | `decision_for()` и его экспорт в `__all__`; `(M10-03)` в docstrings | Мёртвый код без вызовов и тестов; контракт гейта не изменён |
| `backend/app/modules/hunting/log_onboarding.py` | `(M10-02)`, баннеры `# --- persistence helpers/service API ---` | Мета-ссылка и навигационные баннеры |
| `backend/app/modules/hunting/review_service.py` | `(M10-06)`, `M10-04` в docstrings | Мета-ссылки; human gate/CAS/self-review сохранены |
| `backend/app/modules/hunting/sigma_aql.py` | `M10-05`, баннеры `# --- Sigma parsing/Splunk subset/notes ---` | Мета-ссылка и навигационные баннеры |
| `backend/app/modules/hunting/aql_static_check.py` | `(M10-05)` | Мета-ссылка на тикет |
| `backend/app/modules/agents/hypothesis_bridge.py` | баннер `# --- M10-04 ... ---`, `M10-04` в docstring | Мета-ссылки; запрет `from-feed` и авторизация сохранены |
| `backend/app/interfaces/analyst_api/hunt_routes.py` | `M10`/`M10-07` в module docstring | Мета-ссылки |
| `backend/app/interfaces/analyst_api/hunt_generation_routes.py` | `M10-08`, `M10` в module docstring | Мета-ссылки |
| `backend/app/interfaces/analyst_api/onboarding_routes.py` | баннер `# --- M10-02 ... ---` | Навигационный шум |
| `backend/app/interfaces/analyst_api/router.py` | комментарий про M10-06/07; M10-08 переписан в инвариант порядка маршрутов | Мета-шум; причина порядка `/generate` до `/{hypothesis_id}` сохранена |
| `backend/app/integrations/mcp_source/config.py` | `M10-05` в комментарии | Мета-ссылка; смысл словаря полей сохранён |
| `backend/app/modules/customers/field_onboarding.py` | M7-B/M10-ссылки в комментарии | Переписан как инвариант: legacy defaults vs строгая маскировка hunt |
| `apps/analyst-web/src/features/hunt-hypotheses/OnboardingPage.tsx` | M10/M7-B в JSDoc | Сокращён до описания назначения |
| `apps/analyst-web/src/features/hunt-hypotheses/api.ts` | `/** Shared M10 DTO aliases ... */` | Избыточный комментарий |
| `apps/analyst-web/src/styles.css` | баннер `/* --- M10-07 ... --- */` | Навигационный шум |
| `backend/tests/test_m10_demo.py` | шаги 1–7, пояснения к блоку, баннеры | Пересказ хода теста |
| `backend/tests/test_m10_hunt_card.py` | баннеры, пересказ идемпотентности | Шум; комментарий про B+3 и ADR-009 сохранён |
| `backend/tests/test_m10_log_onboarding.py` | баннеры и пересказывающие комментарии | Шум; assertions не тронуты |
| `backend/tests/test_m10_relevance_gate.py` | баннеры и пересказ идемпотентности | Шум; assertions не тронуты |
| `backend/tests/test_m10_review.py` | баннеры и пересказывающие комментарии | Шум; assertions не тронуты |
| `backend/tests/test_m10_sigma_aql.py` | баннеры секций | Шум; assertions не тронуты |
| `backend/tests/test_0044_m10_schema.py` | баннеры, `M10-tickets`, пересказ трёх assertions | Шум; security-комментарии и composite-FK инвариант сохранены |
| `backend/tests/test_m10_ui_contract.py` | `M10-xx` в module docstring | Мета-ссылки; инвариант frozen DTO сохранён |

Итог: 28 файлов, **+49 / −250** (включая схлопывание лишних пустых строк после удалённых баннеров). Docstrings HTTP-хендлеров и Pydantic-моделей (они входят в `description` OpenAPI) не изменялись.

## 2. Что сохранено как high-signal

- Data policy: модель видит только 4 allowlisted-поля `CloudHypothesisRequest`, тела репорта и few-shot в облако не уходят; denylist/egress-инварианты.
- RLS/SECURITY DEFINER: tenant-scoped проекции 0044, composite FK `(customer_id, report_id)`, `search_path`, append-only и downgrade guard.
- Human gate: `PROPOSED`-only, `author != reviewer`, CAS по `expectedRevisionId`, self-review 403, append-only feedback/audit.
- Verified-цитаты: locator и точная подстрока в коде, `verified: Literal[True]`, без FTS/ранжирования.
- Forbidden patterns: закрытый AQL-парсер без выполнения запроса, запрет `from-feed`, запрет вызовов QRadar/SIEM.
- Head-pin `0042/0043/0044`, причины аддитивности, assumptions A-3/A-4/A-5/A-6/A-11 — не тронуты.
- `0044_m10_hunt_hypotheses.py`, SQL-пробы 0027–0044, `scripts/test.ps1`, `scripts/m3-e2e-prepare.mjs`, `contracts/`, `generated.ts` — не тронуты.

## 3. Гейты (exit codes)

```text
scripts/test.ps1 -DbTests -E2E
  SQL-пробы 0027–0044 ............... PASS (включая 0044 HUNT HYPOTHESIS CHECKS)
  pytest ........................... 1135 passed, 1 warning (538.86s); EXIT=0
  vitest ........................... 18 files / 85 tests passed; EXIT=0
  Playwright ....................... 15 passed (1.9m); EXIT=0
  итог скрипта ..................... All requested test suites passed.; EXIT=0

uv run ruff check app tests ........ All checks passed!; EXIT=0
uv run mypy app .................... Success: no issues found in 172 source files; EXIT=0
uv run lint-imports ................ Contracts: 2 kept, 0 broken; EXIT=0
pnpm --dir apps/analyst-web build .. tsc --noEmit + vite build; EXIT=0
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts   EXIT=0
uv run python export_openapi.py (backend)
git diff --exit-code -- contracts/analyst/openapi.json          EXIT=0
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json \
  contracts/operator/openapi.json apps/analyst-web/dist backend/app backend/tests apps/analyst-web/src
  DENYLIST PASS: 0 hits; 3 term(s) across 405 text file(s).      EXIT=0
git diff --check .................. EXIT=0
```

Детерминизм: `generated.ts` и `contracts/analyst/openapi.json` после регенерации байт-стабильны (`git diff --exit-code` = 0). Реальный приватный denylist в worktree отсутствует; использованы 3 синтетических canary-термина через `DENYLIST_TERMS`, как в предыдущих M10-evidence.

## 4. Проверка zero behavior change

- Изменены только комментарии, module/internal docstrings (не входящие в OpenAPI), и удалена неиспользуемая `decision_for` из `relevance_gate.py` (0 вызовов в коде и тестах).
- Тестовые assertions, сигнатуры, DDL, SQL-пробы, `contracts/` и `generated.ts` не менялись.
- `git diff 4738b63..d9dc5c3 -- backend/alembic backend/tests/sql contracts scripts apps/analyst-web/src/api/generated.ts` пуст.

## 5. Не проверялось

- Живой Vault, провайдер LLM, Threadlinqs и QRadar не вызывались.
- Merge в `m9-integration`/`main`, push и deploy не выполнялись — нужен отдельный письменный GO владельца.
