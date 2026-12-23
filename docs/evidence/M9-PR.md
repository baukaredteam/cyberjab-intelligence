# M9 — PR package: Agent Control Layer (M9-02..06)

- **PR:** [#30](https://github.com/baukaredteam/cyberjab-intelligence/pull/30) — `OPEN`, base `main` ← head `m9-integration`, **не смержен** (`merged=false`).
- **Ветка:** `m9-integration` запушена в `origin` (голова кода — `6e9fe3836580fbf8928a696fb86f943ec8a16006`; поверх — только docs-коммит с этим файлом).
- **SHA интеграционной ветки:** `6e9fe3836580fbf8928a696fb86f943ec8a16006` (код) + docs-коммит `docs(M9): add PR package and integration evidence` поверх; точный HEAD — `git rev-parse origin/m9-integration` / `head.sha` в PR #30.
- **Base:** `main` @ `c16fe477044c9fb777f4630e84876658399d3947` — не тронут (`origin/main` совпадает; worktree `main` чист). Merge и deploy не выполнялись.
- **Авторизация:** GitHub-креденшел пользователя `baukaredteam` из системного git credential store (не из Vault); токен не записан в файлы, артефакты или логи.
- **Проверки упаковки:** ветка создана от `6e9fe38` в изолированном worktree `...\4fcf92a5-dceb-41ab-92a7-95082114be5c\cyberjab-m9-integration`; `git status` чист; 18 линейных коммитов, 0 merge-коммитов; `c16fe47` — предок `6e9fe38`; все фиксы цепочки (`e75f148`, `f529c9a`, `00c727d`, `4f3dc64` и др.) — предки `6e9fe38`; ключевые фиксы присутствуют в дереве (`_NoRedirectHandler`, `apply_identity_scope`, `app.allow_m9_drop`, `AgentPool`, `key_ref_for_run`); `git diff --check c16fe47..6e9fe38` = 0; в диффе нет `test-results/`, `*.log`, `*.png`, `.env`, `__pycache__`, `*.pyc`; stale head-pins `0042` не найдены (`HEAD_REVISION = "0043"`); docs-коммит меняет только `docs/evidence/M9-PR.md`.
- **Точные команды владельцу:**
  - открыть PR: <https://github.com/baukaredteam/cyberjab-intelligence/pull/30>;
  - посмотреть метаданные/дифф: `gh pr view 30 --repo baukaredteam/cyberjab-intelligence`, `gh pr diff 30 --repo baukaredteam/cyberjab-intelligence`;
  - локально: `git fetch origin && git log --oneline c16fe47..origin/m9-integration`;
  - **merge — только после отдельного письменного GO владельца (не выполнялось):** `gh pr merge 30 --repo baukaredteam/cyberjab-intelligence --merge` (или `git merge --no-ff origin/m9-integration` в main-чекауте);
  - rollback до мержа (не выполнялось, только по решению владельца): закрыть PR #30 и/или `git push origin --delete m9-integration`.
- **Тело PR** (как опубликовано в #30) — ниже, разделы 1–8.

---

# M9: Agent Control Layer — 0043, роли, сессии/ключи, пул, per-call мост, UI/OpenAPI (M9-02..06)

- **Base:** `main` @ `c16fe477044c9fb777f4630e84876658399d3947`
- **Head кода:** `6e9fe3836580fbf8928a696fb86f943ec8a16006` (`m9-06-pooled-fix`), ветка `m9-integration`, 18 линейных коммитов (0 merge-коммитов), 77 файлов, `+11331 / −247`; поверх — только docs-коммит с `docs/evidence/M9-PR.md`.
- **Статус:** PR открыт, **не смержен**. `main` не тронут; merge и deploy — только по отдельному письменному GO владельца.

---

## 1. Контекст / проблема

M9 добавляет **Agent Control Layer** поверх M7-C Agent Studio (иммутабельные версии определений, воркеры, append-only `agent_runs`) и M8-D cloud-моста гипотез:

- **0043** — `agents.agent_sessions` (append-only спутник run 1:1), `agents.analyst_keys` (только `vault://`-ref), `agents.agent_enabled` (отдельная таблица, без ALTER иммутабельных определений), RLS `ENABLE + FORCE`, 6 `SECURITY DEFINER`-функций, расширение role-CHECK до 6 ролей, downgrade guard `app.allow_m9_drop`.
- **Роли** — `intel_ingest_triager`, `field_onboarding`, `hypothesis_generator`, `hunt_planner`, `log_parser`, `field_mapper`; явная карта `ROLE_TOOLS`; role-aware `validate_tool_allowlist(values, role)`; 403 на трёх слоях (definitional / structured / runtime); `PUT/PATCH/DELETE` definition → 403; `enabled` читает/переключает только REVIEWER.
- **Сессии / ключи / VaultWriter** — `VaultWriter` порт + `HttpVaultWriter` (KV v2, HTTPS-only, allowlist хоста, без редиректов, ≤3 bounded attempts, ошибки только ref+status) и узкий ingress `AnalystKeyIn` (`SecretStr`); в БД/аудите/ответах/DOM только `vault://`-ref и константная маска; сессия пишется в одном savepoint с run через keyword-only hook `on_persisted` (default `None`), чтение — через `agents.authorized_sessions` с фильтром `app.current_user_id()`.
- **Пул** — in-process `AgentPool` (`asyncio.Queue` + `Semaphore` + `asyncio.to_thread`) в FastAPI lifespan; `POST /agents/runs/pooled` на своей DB-сессии воркера пула с `apply_identity_scope` перед `request_run` (transaction-local `set_config`).
- **Per-call мост** — `api_key_ref` живёт в объекте `CloudModelAdapter` один запуск; `select_hypothesis_model(..., api_key_ref=None)` → 403, `CLOUD_MODEL_API_KEY_REF` не fallback; `build_analyst_hypothesis_model` и `HypothesisBridge(model_factory=...)`; нет ключа → 403 до чтения отчёта; в облако уходят ровно `organizationName`, `logSourceTypes`, `fieldNames`, `techniqueId`; `SqlTenantReportReader` — единственный читатель отчёта; human gate `PROPOSED → ACCEPT/REJECT` сохранён.
- **UI / OpenAPI** — листы **Agents** (`/agents-registry`) и **Sessions** (`/sessions`), secure card ключа (`AnalystKeyCard`), публикация enabled / analyst-keys / sessions / pooled / from-feed в OpenAPI; контракт строго аддитивен, `generated.ts` byte-stable; `AgentStudioPage` не изменён.

---

## 2. Состав M9 по тикетам

| Тикет | Ключевые коммиты | Что вошло | Evidence в ветке |
| --- | --- | --- | --- |
| **M9-02** — DDL 0043, RLS, гранты, head-pins | `d1af1de` | `backend/alembic/versions/0043_m9_agent_control.py`: `agent_sessions`, `analyst_keys`, `agent_enabled`; RLS `ENABLE+FORCE` + migrator-политики, `REVOKE ALL` у `cyberjab_app`; `authorized_sessions`, `insert_session_for_run`, `authorized_analyst_keys`, `upsert_analyst_key`, `authorized_agent_enabled`, `set_agent_enabled`; CHECK `vault://` и 64-hex; триггер иммутабельности сессий; role-CHECK на 6 ролей; downgrade guard `app.allow_m9_drop=true`; head-pins `0042 → 0043`; SQL-пробы 0043 | `docs/evidence/M9-0043.md` |
| **M9-03** — роли и `enabled` | `4c490f9`, `b5c93dc` | 6 ролей в `AgentRole`/`AGENT_ROLE_NAMES`, `ROLE_TOOLS`, `validate_tool_allowlist(values, role)`, 3 слоя 403, `enabled`-сервис и роуты, `PUT/PATCH/DELETE` → 403; `authorized_latest_report` только `hypothesis_generator`, `read_raw_log` только `log_parser`, `propose_field_mapping` только `field_mapper` | `docs/evidence/M9-role-tools.md` |
| **M9-04** — sessions, keys, VaultWriter, пул | `094e97d`, `3ceff98` | `VaultWriter`/`HttpVaultWriter`/`InMemoryVaultWriter`; `analyst_keys.py` (write/rotate/get/`key_ref_for_run`, аудит `{apiKeyRef, keyMask}`); `sessions.py` (`AgentSessionOut`, `record_run_session`, list/get); `agent_pool.py` (`Queue`+`Semaphore`+`to_thread`, старт/стоп в lifespan); аддитивный keyword-only hook `api_key_ref`/`on_persisted` в `runs.request_run`; writer из env, неполный конфиг → `None` → 503 fail closed | `docs/evidence/M9-sessions-keys.md` |
| **M9-05** — per-call ключ, fail closed | `8285aeb`, `7c3e472` | `api_key_ref` в `CloudModelAdapter`/`select_hypothesis_model`; `build_analyst_hypothesis_model` с `SqlCloudAuditSink(actor_id=identity.user_id)`; `HypothesisBridge` создаёт модель/ref до чтения отчёта; outbound-safe allowlist 4 полей; 14 тестов `test_m9_egress.py` (A/B изоляция, fail closed, egress-spy, tenant gate, human gate) | `docs/evidence/M9-egress-spy.md` |
| **M9-06** — UI, OpenAPI, живая проводка, pooled/from-feed | `06f86eb`, `ee78064`, `f529c9a`, `00c727d`, `faebae0`, `4f3dc64`, `6e9fe38` | `AgentsPage`, `SessionsPage`, `AnalystKeyCard`, `agents-api.ts`, маршруты `/agents-registry` и `/sessions`; публикация 8 путей / 10 операций в OpenAPI; `POST /agents/runs/pooled` и `POST /agents/hypotheses/from-feed`; `apply_identity_scope` в pooled-воркере (P1 B4); `0042` seed принимает head `0043`; E2E `m9-06-ui.spec.ts` | `docs/evidence/M9-UI.md`, `M9-gate-fix.md`, `M9-06-clean.md`, `M9-pooled-fix.md` |
| **Rework / clean** | `98bba7d`, `7069745`, `e75f148`, `a046f7b` | Отказ от усыновления чужого/legacy run (409 вместо 500/вставки), запрет Vault-редиректов (3xx non-retryable, токен не уходит на `Location`), выравнивание 6 ролей в `generated.ts`; unslop комментариев/dead no-op | `docs/evidence/M9-rework.md`, `M9-clean.md` |

---

## 3. Все коммиты ветки (18, линейно `c16fe47..6e9fe38`)

| # | SHA | Сообщение |
| --- | --- | --- |
| 1 | `d1af1de` | `feat(M9-02): 0043 agent control schema, RLS, head pins and SQL probes` |
| 2 | `4c490f9` | `feat(M9-03): six roles, role-scoped tools and the enabled toggle` |
| 3 | `b5c93dc` | `docs(M9-03): role/tool enforcement evidence` |
| 4 | `094e97d` | `feat(M9-04): per-analyst sessions, Vault-backed keys and the agent pool` |
| 5 | `3ceff98` | `docs(M9-04): sessions, analyst keys and VaultWriter evidence` |
| 6 | `8285aeb` | `feat(M9-05): per-call analyst key bridge, fail closed` |
| 7 | `7c3e472` | `docs(M9-05): egress spy and fail-closed evidence` |
| 8 | `98bba7d` | `refactor(M9-clean): unslop M9-02..05 comments and a dead no-op` |
| 9 | `7069745` | `docs(M9-clean): evidence with gate exit codes and SHA` |
| 10 | `e75f148` | `fix(M9-rework): refuse foreign run adoption and Vault redirects` |
| 11 | `a046f7b` | `docs(M9-rework): evidence with gate exit codes and SHA` |
| 12 | `06f86eb` | `feat(M9-06): Agents and Sessions UI, live pool and hypothesis bridge` |
| 13 | `ee78064` | `docs(M9-06): evidence with gate exit codes and SHA` |
| 14 | `f529c9a` | `fix(M9-gate): 0042 seed accepts head 0043 in the head-pin` |
| 15 | `00c727d` | `refactor(M9-06-clean): drop ticket-history comments and test meta docstring` |
| 16 | `faebae0` | `docs(M9-06-clean): evidence with gate exit codes and SHA` |
| 17 | `4f3dc64` | `fix(M9-06): set the caller RLS scope on the pooled run session` |
| 18 | `6e9fe38` | `docs(M9-pooled-fix): evidence with RED/GREEN and gate exit codes` |

Поверх `6e9fe38` в `m9-integration` — только docs-коммит(ы) с `docs/evidence/M9-PR.md` (код и тесты не изменены).

---

## 4. Verification Evidence (на `6e9fe38`)

### 4.1 Финальный локальный гейт

```text
scripts/test.ps1 -DbTests -E2E
  prepare disposable DB ......... PREPARE_EXIT=0, alembic current = 0043 (head)
  SQL-пробы 0027–0043 ........... 16/16 PASS ("ALL 0027..0043 ... CHECKS PASSED")
    0043 ......................... "ALL 0043 AGENT CONTROL CHECKS PASSED"
  pytest ........................ 970 passed, 1 warning in 520.30s
  vitest ........................ 15 files / 69 tests passed
  Playwright .................... 7 passed (1.3m), включая e2e/m9-06-ui.spec.ts
  итог .......................... "All requested test suites passed."
  GATE_EXIT=0
```

Источник: `M9-final-verify.md` (финальный отчёт Verifier для `6e9fe38`; файл лежит в worktree Verifier `...\1bcdb921-b9ad-4dcd-a1a7-6c955a58e46d\cyberjab-m9-final-verify\docs\evidence\M9-final-verify.md` — untracked, в ветку не входит).

### 4.2 Контракт, стабильность генерации, статика

```text
openapi-diff-verify.py (база c16fe47):
  REMOVED_OPS=0, ADDED_OPS=10, CHANGED_OPS=0, REMOVED_SCHEMAS=0,
  BREAKING_SCHEMA_CHANGES=0, ADDITIVE_SCHEMA_CHANGES=4, ADDED_SCHEMAS=7
  VERDICT=ADDITIVE
export_openapi.py x2: openapi.json байт-стабилен (нормализация CRLF->LF == blob HEAD; git diff = 0)
generate:api x2: generated.ts SHA-256 8CEBA4EA…868A без изменений; git diff --exit-code = 0
ruff check app tests: All checks passed!; mypy app: Success (160 files); lint-imports: 2 kept, 0 broken
pnpm --dir apps/analyst-web build: built; denylist-scan: DENYLIST PASS: 0 hits
```

### 4.3 Живой API/UI probe (свежая БД head 0043, свои uvicorn+vite)

```text
PROBE_EXIT=0 — 1 passed (12.9s); steps 14/14 passed
targeted pytest (egress + keys + pooled + wiring + 0043 schema): 53 passed; EXIT=0
```

- **B1:** чужая сессия/legacy run → 409 fail-closed без усыновления; replay владельца → та же сессия; `user_id`/`api_key_ref` не меняются; 500 нет.
- **B2:** Vault 3xx не следует на `Location`; `X-Vault-Token` не покидает allowlisted host; одна попытка, non-retryable.
- **B3:** `generated.ts` byte-stable; union ролей = 6.
- **B4:** `POST /agents/runs/pooled` — 4 параллельных запроса → `201×4`, все `completed`, 4 уникальных run id; replay → тот же id; чужой tenant → 404, `foreign_runs=0`; forged `customer_ids` SQL-проба → 0 строк.
- Нет ключа → 403 до чтения отчёта/feed; два аналитика — разные per-call refs (`keys=2, refs=2`), `vault://` в ответах нет; `GET /analyst-keys/me` → только `{apiKeyRefPresent, keyMask, customerId, userId}`.
- Egress-spy: тело ровно из 4 allowlisted полей (`fieldNames`, `logSourceTypes`, `organizationName`, `techniqueId`), detectors = `{}`.
- Human gate: `PROPOSED → ACCEPTED/REJECTED`, self-review (`AUTHOR`) → `ForbiddenError`.
- `enabled`: analyst toggle disabled/403, reviewer toggle enabled; secure card: raw key ушёл в тело один раз, `raw_key_in_dom=false`, `raw_key_in_web_storage=false`, `input_cleared=true`.

### 4.4 Независимое финальное ревью

`M9-final-review.md` (Reviewer, worktree `...\0553780e-ccfe-4cab-aaac-4a7660319b56\worktrees\m9-final-review`, ветка `m9-final-review` @ `6e9fe38`; файл untracked, в ветку не входит):

- **Axis 1 — Correctness & Architecture: PASS** (P0 = 0, P1 = 0); **Axis 2 — Security & Performance: PASS** (P0 = 0, P1 = 0).
- **Итог: PASS, merge рекомендован.** Независимо: целевой DB-backed pytest `142 passed`; `test_m8f_tenant_report_revision.py` `17 passed`; контрактный набор `48 passed`; SQL-пробы 0042/0043 PASS; конкурентная проба пула (6 потоков same-user и 6 mixed own+peer → все 201, 1 run/1 id); OpenAPI JSON diff аддитивен; `generated.ts` SHA совпал; vitest `15 files / 69 tests`; ruff/mypy — чисто.
- Оговорки Reviewer: полный `970`-прогон и Playwright на `6e9fe38` независимо не перезапускались (приняты evidence Verifier'а); живой Vault/провайдер/Threadlinqs не вызывались.

### 4.5 Проверки упаковки (`m9-integration`)

- Ветка создана от `6e9fe38` в изолированном worktree `...\4fcf92a5-dceb-41ab-92a7-95082114be5c\cyberjab-m9-integration`; `git status` чист; 18 линейных коммитов, 0 merge-коммитов, `c16fe47` — предок `6e9fe38`.
- `git diff --check c16fe47..6e9fe38` → 0; в диффе нет `test-results/`, `*.log`, `*.png`, `.env`, `__pycache__`, `*.pyc`; stale head-pins `0042` не найдены, `HEAD_REVISION = "0043"`.
- Ключевые фиксы присутствуют в дереве `6e9fe38`: `_NoRedirectHandler` (`vault_writer.py`), `apply_identity_scope` (`scope.py`), guard `app.allow_m9_drop` (`0043`), `AgentPool` (`agent_pool.py`), `key_ref_for_run` (`analyst_keys.py`).
- Поверх `6e9fe38` — только `docs/evidence/M9-PR.md`; полный гейт на docs-коммите не перезапускался (код идентичен проверенному `6e9fe38`). Remote CI на ветке не ожидался.

---

## 5. Миграция 0043

- `revision = "0043"`, `down_revision = "0042"`; head миграций `0043`; head-pins в тестах/`scripts/test.ps1`/`.github/workflows/ci.yml` обновлены на `0043`.
- Создаёт: `agents.agent_sessions`, `agents.analyst_keys`, `agents.agent_enabled`; RLS `ENABLE + FORCE` на всех трёх; политику migrator; `REVOKE ALL` у `cyberjab_app` + `EXECUTE` на 6 `SECURITY DEFINER`-функциях (`SET search_path = pg_catalog`); триггер иммутабельности `agent_sessions`; расширение `ck_agents_definitions_role` до 6 ролей (`log_parser`, `field_mapper`); `agent_definitions` по колонкам не изменяется, старые версии не переписываются.
- **Downgrade guard:** первый statement downgrade до любого DDL — при наличии строк в новых таблицах `alembic downgrade 0042` отказывает, пока не задано `app.allow_m9_drop=true`; текст ошибки требует письменного waiver владельца. С waiver: таблицы/функции/триггеры дропаются, 0037 role-CHECK восстанавливается как `NOT VALID`, `agent_runs` не трогается.
- **Caveat для реальной БД (M-2):** до апгрейда реальной БД нужен одноразовый аудит pre-M9 строк `role × tool_allowlist` вне `ROLE_TOOLS` (иначе definition станет 403 на чтении/decide/run); после waived downgrade + отката кода на 4 роли строки `log_parser`/`field_mapper` станут нечитаемыми — нужен runbook/очистка (L-7).

---

## 6. Rollback Plan

- **Ветка не смержена:** откат = закрыть PR/удалить ветку; `main` не затронут.
- **После мержа:** `git revert -m 1 <merge_sha>` атомарно снимает весь M9, затем при необходимости `alembic downgrade 0042`.
- **Downgrade `0043 → 0042`:** только по отдельному письменному waiver владельца и с `app.allow_m9_drop=true`; guard отказывает при наличии строк без waiver; с waiver данные новых таблиц теряются (экспорт/очистка — осознанное решение владельца).
- **Ловушки частичного revert (из финального ревью):**
  - не откатывать `f529c9a` (gate-fix) отдельно при head `0043` — `0042`-seed снова потребует ровно `0042`, SQL-гейт станет красным; откатывать вместе с `0043`;
  - не откатывать `e75f148` отдельно — повторно открывает B1 (усыновление/500), B2 (Vault redirect), B3 (дрейф ролей);
  - не откатывать `4f3dc64` отдельно — повторно открывает B4 (pooled 404);
  - `06f86eb` (M9-06 UI/публикация) обратим отдельно: страницы/роуты/публикация исчезают, `0043` и M9-02..05 остаются, `f529c9a` всё ещё нужен.
- **Деплой в этот PR не входит.** Reviewer: deploy — не раньше закрытия P2 **M-1** и **M-3** (или письменного waiver владельца); **M-2** — до апгрейда реальной БД; **M-4** — до включения live Vault-writer.

---

## 7. Открытые P2/P3 (merge не блокируют; требуют решения владельца)

### P2 (Medium)

1. **M-1 — `enabled` не гейтит запуск.** `POST /agents/runs`, `/agents/runs/pooled`, `/agents/sessions`, `/agents/hypotheses/from-feed` продолжают исполнять definition после `enabled=false`; флаг читает только сервис/роуты enabled. Fix: проверка `enabled` для `worker.definition_id` в `request_run` до executor'а и в hypothesis-роуте → `409 agent is disabled`; тест «disabled → run/proposal не создан». **Deploy: закрыть/waive до выката.**
2. **M-2 — pre-M9 re-check `роль × tool`.** `_out()`/`validated()` повторно проверяют сохранённую строку по `ROLE_TOOLS`; существующая pre-M9 definition с комбинацией вне новой карты (например `hunt_planner` + `propose_field_suggestion`) после upgrade станет нечитаемой (403 на read/decide/run), а definition иммутабельна. Fix: одноразовый аудит реальной БД `WHERE NOT (tool = ANY(ROLE_TOOLS[role]))` → 0 строк, либо деградировать `_out` до флага `invalid`. **До апгрейда реальной БД.**
3. **M-3 — keyless legacy `POST /agents/runs` и новый keyless `POST /agents/runs/pooled`.** Оба опубликованных run-роута создают run без ключа аналитика и без сессии (`api_key_ref` обязателен только при `on_persisted`); инвариант «нет ключа → 403 до run» держится только на `/agents/sessions` и `/hypotheses/from-feed`. Пока executor mock/InProcess — утечки нет; при реальном исполнителе это обход per-call ref. Fix: тот же 403 для analyst-пути на обоих роутах либо письменный legacy-preview waiver владельца со сроком. **Deploy: закрыть/waive до выката.**
4. **M-4 — неатомарность Vault + БД + аудит.** `vault.write` → `upsert_analyst_key` → аудит на отдельном соединении (коммитится до commit запроса): при сбое после записи в Vault секрет остаётся по детерминированному пути и/или аудит говорит `ANALYST_KEY_WRITTEN`; при отказе Vault — события нет. Fix: компенсирующий `vault.delete` при откате БД-шага; аудит «attempted» до commit и «written» после (outbox/2 события) либо в той же транзакции. **До включения live Vault-writer.**
5. **M-5 — hypothesis-роут без проверки роли/tool/`enabled` worker'а.** `POST /agents/hypotheses/from-feed` проверяет только существование worker'а и `definition_version`; worker, привязанный к `log_parser`/`field_mapper`, может прочитать отчёт через `SqlTenantReportReader` и сделать `PROPOSED`, обходя «только `hypothesis_generator` получает репорт» (ложная атрибуция `worker_id`). Fix: загрузить definition worker'а и требовать `role == "hypothesis_generator"` (или tool в allowlist) + `enabled`; иначе 403/409. **До публикации/использования роута.**

### P3 / Info

6. **L-1 — нет таймаута выполнения в `AgentPool`.** `submit` ждёт future без `wait_for`; `maxDurationSeconds` — только бюджет executor'а. Зависший executor держит worker, DB-соединение и очередь; при отмене ожидающего (`future.cancelled()`) уже запущенный `to_thread` не прерывается и коммитит run. Fix: `asyncio.wait_for` с задокументированным дедлайном/жёсткий timeout в executor'е.
7. **L-2 — Sessions без run-кнопки в UI.** `SessionsPage` в empty-state предлагает «Запустите агента на вкладке «Агенты»», но `AgentsPage` не содержит run-кнопки, и `POST /agents/sessions` не вызывается ни одним TS-клиентом; сессии создаются только через API. Fix: добавить run-кнопку в Agents или поправить текст.
8. **L-3 — `agent_enabled` без FK/проверки существования definition в БД.** `set_agent_enabled` проверяет только tenant; через API мусор не создать (приложение проверяет `_row`), но целостность БД — advisory. Fix: FK `(customer_id, definition_id)` или проверка в definer-функции.
9. **L-4 (P3/Info) — аудит ключа содержит `apiKeyRef`.** `{apiKeyRef, keyMask}`; ref — детерминированный не-секрет (`vault://cyberjab/customers/{cid}/analysts/{uid}/cloud-model-key`) и возвращается клиенту в `AnalystKeyWriteOut`, но в M9-tickets card 2.3 сказано «ref в аудит/`reason`/`payload` не пишется». Решение владельца: принять или убрать ref из payload.
10. **L-5 (P3) — VaultWriter, мелкие замечания.** `delete` бьёт в KV v2 `metadata` (уничтожает все версии) и не имеет вызывающего; `VaultWriteError(status=422)` из `validate_value` мапится в 503 (через HTTP недостижимо — DTO режет те же 8..512 и control chars); на `HTTPError` (включая 3xx) file-like `exc` не закрывается явно; path-regex допускает `..`-сегменты (ref всегда генерится сервером из UUID, не из ввода).
11. **L-6 (P3) — head-pin тест ловит только двойные кавычки.** `test_0043_m9_schema.py` ищет `EXPECTED_HEAD…"0042"`, `scripts/test.ps1` использует одинарные `'0043'`; фактических stale-пинов нет (grep только `0043`).
12. **L-7 (P3) — downgrade-тест не проверяет `convalidated=false`.** После waived downgrade строки `log_parser`/`field_mapper` выживают, но после отката Python на 4-role Literal станут нечитаемыми → нужен runbook/очистка.
13. **L-8 (P3) — `insert_session_for_run` валидирует run tenant-wide, не user-scoped.** API-путь безопасен: `record_run_session` вызывается только как `on_persisted` сразу после INSERT нового run, route при отсутствии своей сессии даёт 409; прямой вызов definer'а ролью `cyberjab_app` мог бы привязать сессию к legacy-run того же tenant'а — только defense-in-depth.
14. **Info:** E2E-канарейка синтетическая, но `playwright.config.ts` держит `trace: "on"` — настоящий ключ в E2E не использовать/выключать trace для спека. Роль `ANALYST` нигде не требуется: роуты проверяют `require_customer_access`; REVIEWER может писать свой ключ и запускать агентов (не эскалация, но если продукт задумывал run только для ANALYST — гейта нет).

---

## 8. Что осталось непроверенным / ограничения

- Живой Vault, LLM-провайдер и Threadlinqs не вызывались (нет GO/ключей): успешный путь `from-feed` до `PROPOSED` проверен на уровне bridge/egress-spy (in-memory spy + loopback), не в live-облаке; сетевой 3xx Vault-writer проверен на loopback-sink.
- Реальная продуктовая БД не аудировалась на pre-M9 cross-role строки (M-2).
- Remote CI на новой ветке `m9-integration` не ожидался; локальный гейт `scripts/test.ps1 -DbTests -E2E` на `6e9fe38` — exit 0 (данные §4.1–4.3).
- Полный гейт не перезапускался на docs-коммите поверх `6e9fe38`: изменён только `docs/evidence/M9-PR.md`.
- Merge и deploy не выполнялись и требуют отдельного письменного GO владельца.
