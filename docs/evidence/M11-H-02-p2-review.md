# M11 H-02 — re-review дельты закрытия P2 (`2f223f5..bb6378a`)

- **Вердикт: PASS** — **P0 = 0, P1 = 0**; все три P2 прошлого ревью (**P2-1, P2-2, P2-3**) **закрыты**, регрессий и новых дыр не найдено. Открытых P2 нет; отложенные P3 (P3-1…P3-4 из `M11-H-02-review.md`) остаются advisory и в scope этого rework не входили.
- **Ветка:** `m11-02-0045` @ `bb6378a871126d4e08ccf7391fc9919bde4a51a0` (`d23154e` fix → `4d9933e` evidence → `bb6378a` verify evidence) поверх `2f223f5` (прошлый review PASS).
- **База:** `main` @ `b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` — не тронут; push/merge/deploy не выполнялись.
- **Дельта к ревью:** `git diff 2f223f5..bb6378a` — 7 файлов, +345/−27: `backend/alembic/versions/0045_harness_schema.py` (+24), `backend/tests/test_0045_harness_schema.py`, `backend/tests/sql/0045_harness_{seed,probe,cleanup}.sql`, `docs/evidence/M11-H-02-p2.md`, `docs/evidence/M11-H-02-p2-verify.md`.
- **БД:** disposable `cyberjab_test` @ `0045 (head)` с новыми телами функций (`harness run is terminal` — 2 функции, `r.report_revision_id = p_report_revision_id` — 1 функция). После всех проб: `harness.*` пуст, синтетика Reviewer удалена, все пользовательские триггеры `tgenabled='O'`.
- **Дата:** 2026-12-23. Код не правился; создан только этот файл.

## 1. Что именно изменилось в 0045 (и почему это закрывает P2)

| P2 | Где (`0045_harness_schema.py`) | Новая логика | Оценка |
| --- | --- | --- | --- |
| P2-1 | `append_artifact`, `:704-719` (новая строка `:714`) | в проверку `intelligence.authorized_latest_report(...)` добавлено `AND r.report_revision_id = p_report_revision_id` | Закрыто: pin обязан совпасть и с отчётом, и с digest, и с id авторизованной последней ревизии. Легальный сценарий (свой отчёт + своя ревизия) не сужен: `authorized_latest_report` и раньше возвращал только последнюю ревизию (`ORDER BY revision_no DESC LIMIT 1`), а `uq_report_revisions_digest (report_id, content_digest)` исключает две ревизии одного отчёта с одним digest — значит прежняя digest-проверка уже требовала именно последнюю ревизию; новая id-проверка лишь исключает строку другого отчёта/тенанта с тем же digest. |
| P2-2 | `append_gate_result`, `:855-864` (advisory lock `:852-854`) | условие `IF p_outcome IN ('ACCEPT','REJECT') AND EXISTS (...)` заменено на `IF EXISTS (...)` для любых исходов в ветке `H1/H2/H3` | Закрыто: при наличии финального `ACCEPT/REJECT` по `(customer_id, artifact_id, gate)` любая новая H-строка, включая `REQUEST_CHANGES`, получает `serialization_failure` (40001). До финала `REQUEST_CHANGES` (в т.ч. несколько раундов) и финал после них по-прежнему разрешены. Проверка выполняется под блокировкой строки run (`FOR UPDATE`) и продублирована partial unique `uq_harness_human_final_decision`. |
| P2-3 | `append_run_event` `:594-607`; `append_gate_result` `:788-800` | обе функции читают `r.status` из `harness.runs ... FOR UPDATE`; нет строки → `42501`; статус `COMPLETED/CANCELLED/FAILED/NO_GO` → `check_violation` (23514, «harness run is terminal») | Закрыто: события и gate_results на терминальном run отклоняются; `append_artifact` уже отклонял их (`:686-689`). `cancel_run` пишет `CANCELLED`-событие прямым INSERT после установки статуса, `create_run` — прямой INSERT `RUN_CREATED`, поэтому оба легальных пути не затронуты. |

**Порядок блокировок/дедлоки:** `append_run_event` теперь берёт `runs FOR UPDATE`, затем `next_run_event_seq` повторно лочи́т ту же строку в той же транзакции (реентерабельно) — порядок «run → (insert)» сохранён; `append_gate_result` — «run → artifact → advisory»; `cas_artifact_status` — только artifact и run не берёт; `append_artifact`/`cas_run_state`/`cancel_run` — только run. Инверсии «artifact → run» нет, цикл ожидания невозможен. TOCTOU «проверили RUNNING → кто-то отменил» исключён: блокировка строки run удерживается от чтения статуса до конца транзакции.

## 2. Проверено Reviewer (собственные прогоны на `bb6378a`, `cyberjab_test` @ 0045)

### 2.1. Статика
| Проверка | Результат |
| --- | --- |
| `git diff --exit-code b52a1cc..bb6378a -- 0043 0044 cloud_model_adapter.py vault_writer.py apps/analyst-web/src/api/generated.ts contracts/analyst/openapi.json` | exit **0** (пусто) |
| Stale-pin скан `0044` по `backend/tests`, `scripts`, `.github/workflows` | exit **1**, 0 совпадений |
| `git diff --stat 2f223f5..bb6378a` | только 0045, тест 0045, 3 SQL-пробы, 2 evidence-дока; замороженные файлы и head-pins не тронуты |
| `git status --short` | чисто до/после прогонов; `HEAD = bb6378a…`, `main = b52a1cc…` |
| `uv run --directory backend ruff check .` | exit **0**, `All checks passed!` |

### 2.2. Отдельные пробы на три фикса (`cyberjab_app`, одна tx с `ROLLBACK`; `…\Temp\2\opencode\m11-h02-review\probe_review_p2.sql`): exit **0**, `ALL REVIEWER H-02 P2 PROBES PASSED`
- **P2-1 (4 негатива / 4 позитива / 1 pinless):**
  - `report A1 + ревизия report B (другой тенант) с тем же digest a*64` → `42501`;
  - `report A1 + ревизия report A2 (тот же тенант, другой отчёт, тот же digest a*64)` → `42501`;
  - `report A2 + ревизия report A1` → `42501`; `report A1 + ревизия B с digest b` → `42501`;
  - позитивы: `report A1 + своя ревизия A1` → ok; `report A2 + своя ревизия A2` (тот же digest) → ok; дочерняя ревизия с теми же пинами → ok; артефакт без пинов → ok; ровно 5 строк в `authorized_artifacts`.
- **P2-2:**
  - `H1 REQUEST_CHANGES` ×2 до финала → ok; затем `H1 ACCEPT` → ok;
  - после финала `H1 REQUEST_CHANGES`, `H1 REJECT`, повторный `H1 ACCEPT` → все `40001`; в проекции ровно 3 строки `(artifact, H1)` = 2×RC + 1×ACCEPT (отклонённые попытки строк не оставили);
  - `H3 REJECT` первым финалом закрывает артефакт: последующий `H3 REQUEST_CHANGES` → `40001`;
  - per-gate семантика цела: `H2 ACCEPT` на том же артефакте проходит (другой gate — отдельное решение, как и в проекте `uq_harness_human_final_decision`); нечеловеческие `G1 PASS` по-прежнему повторяемы; всего 7 строк в `authorized_gate_results`.
- **P2-3:**
  - `RUNNING`: `append_run_event` (seq 2) и `append_gate_result G0 PASS` → ok;
  - `WAITING_HUMAN` (после `cas_run_state`): `append_run_event` (seq 3) и `G5 PASS` → ok; `next_run_event_seq` работает;
  - терминальные `COMPLETED` (CAS), `FAILED` (CAS), `NO_GO` (CAS), `CANCELLED` (`cancel_run`): `append_run_event` → `23514`, `append_gate_result` → `23514`, `append_artifact` → `23514` (4 статуса × 3 функции = 12 отказов);
  - `cancel_run` по-прежнему пишет gapless `CANCELLED`-событие (seq 2) в проекции;
  - несуществующий run → `42501` для event и gate; tenant B на run A → `42501` для обеих функций.

### 2.3. Регрессия: полный набор прошлого ревью (`probe_review.sql`, тот же `cyberjab_app`, rollback) — exit **0**, `ALL REVIEWER H-02 APP PROBES PASSED`
- Все прежние проверки (привилегии/0 грантов, 6 проекций с NULL/`{}`/чужим массивом, create_run/events, artifacts, gates, CAS/cancel, tenant B, прямой DML с CAS-флагами, P3-01 substring) — PASS.
- Прежние «наблюдения» (дефекты) теперь отвергаются: `pin-cross-report` → `42501 report revision is not authorized for this tenant`; `request_changes-after-accept` → `40001 a final human decision already exists`; `event-on-cancelled-run` и `gate-on-cancelled-run` → `23514 harness run is terminal`.
- Прежние легальные сценарии не сломаны: self-review `42501`, `created_by NULL` fail-closed, digest/revision CAS, `H1→S2…S4`, `ACCEPTED→SUPERSEDED` только с child, `cancel_run`, P3-01 exact-substring.

### 2.4. Конкурентные пробы (`concurrency_review.py`, два соединения, свои фикстуры, затем уборка) — exit **0**
- gapless seq: второй append блокируется на `FOR UPDATE`; после rollback первого получает `seq=2`, события `[1,2]` без дыры;
- два финальных H1-решения: второй блокируется, после commit первого → `40001`, в `gate_results` ровно 1 финальная строка;
- дубль `create_run`: блокируется на уникальном индексе, после commit возвращает существующий id, `created=false`, одна строка;
- вывод: новая предварительная блокировка `runs FOR UPDATE` в `append_run_event` не изменила корректность сериализации и не создала дедлок.

### 2.5. Тесты и гейт
- `TEST_DATABASE_URL=…cyberjab_app@localhost/cyberjab_test`, `TEST_DATABASE_URL_MIGRATOR=…cyberjab_migrator@…`; `uv run --directory backend pytest -q tests/test_0045_harness_schema.py` → **13 passed, 1 warning in 7.14s**, exit **0** (включая новые P2-1/P2-2/P2-3 кейсы и downgrade→upgrade 0045→0044→0045: после прогона БД снова @ 0045 с новыми телами функций, `harness.*` пуст, триггеры `O`).
- Тесты/пробы Engineer и Verifier не вакуумны: `test_0045_harness_schema.py` проверяет `42501` на ревизию другого отчёта, `40001` на `REQUEST_CHANGES` после финала (на двух артефактах), `23514` на event/gate для cancelled run, счётчики строк/аудита; SQL-проба 0045 покрывает те же три кейса; seed/cleanup расширены третьим отчётом `105103/105203/105303` и убирают его.
- **Evidence Verifier** (`docs/evidence/M11-H-02-p2-verify.md`): полный `scripts/test.ps1 -DbTests -E2E` на `cyberjab_test` @ 0045 → exit **0** (SQL-пробы 18/18 PASS, pytest 1149, vitest 85, Playwright 15, лог `…\Temp\2\opencode\m11-h02-p2-gate.log`); независимые пробы P2: 42501/40001/23514, легальные сценарии в RUNNING/WAITING_HUMAN, downgrade/upgrade OK. Reviewer полный гейт **не перезапускал**; независимо подтвердил ключевую часть (13/13 pytest, полный набор своих SQL-проб, конкурентные пробы, статику).

## 3. /interrogate по дельте
- **Обход P2-1 через NULL/пустой digest?** `p_report_id IS NOT NULL` требует и `report_revision_id`, и `report_digest` непустыми (`:705-708`); при `p_report_id NULL` пины не проверяются (их нет), а composite FK `(report_revision_id, report_digest)` с MATCH SIMPLE при NULL не срабатывает; при `report_id` заданном — `authorized_latest_report` + id-сверка. `p_report_revision_id` без отчёта отвергается веткой `ELSIF ... THEN check_violation` (`:720-723`).
- **Обход P2-2 через другой gate/artifact/NULL?** Уникальность и проверка скоупированы по `(customer_id, artifact_id, gate)`; H-гейт без `artifact_id` отвергается раньше (`:819-823`), чужой artifact/run → `42501`, `decided_by` обязан быть вызывающим, автор ≠ решающий. Другой gate — независимое решение по проекту; подмена gate меняет смысл решения и фиксируется в аудите/строке гейта. Гонка двух финалов закрыта блокировкой run + повторной EXISTS-проверкой + partial unique (подтверждено конкурентной пробой).
- **Обход P2-3 через другой статус/прямой путь?** Белый список нетерминальных — `RUNNING`, `WAITING_HUMAN` (все статусы из CHECK `ck_harness_runs_status`: `COMPLETED, CANCELLED, FAILED, NO_GO` — терминальные). Прямых INSERT в `run_events`/`gate_results` у `cyberjab_app` нет (0 грантов, проверено); `create_run`/`cancel_run` пишут события внутри definer-функций напрямую и работают. Конкурентная отмена во время append невозможна до commit: обе функции держат `runs FOR UPDATE`.
- **Что должны знать H-03/H-04:** (1) оркестратор обязан писать `RUN_FINISHED`/`ARTIFACT_APPENDED`/итоговые gate_results **до** перевода run в терминальный статус (либо в той же транзакции до `cas_run_state`/`cancel_run`), после терминала новые события/гейты отвергаются; (2) `REQUEST_CHANGES` — не финальное решение: несколько раундов до финала разрешены, после `ACCEPT/REJECT` — только новый артефакт с новым `(artifact_id, digest)`; (3) `H1 ACCEPT` и `H2 ACCEPT` на одном артефакте — независимые строки (разные gate), согласованность стадий/типов — на стороне H-03 (P3-1 остаётся).
- **Регрессии легальных сценариев:** не найдено (см. §2.2–2.4).

## 4. Остаточные пункты (не блокируют)
- **P3-1…P3-4** из `docs/evidence/M11-H-02-review.md` — без изменений, отложены в H-03/H-04/0046 (RBAC REVIEWER и `gate ↔ artifact_type`, `FORBIDDEN_KEYS` в `body`/`trigger_ref`, RR-идемпотентность `create_run`, сортировка/лишний индекс).
- **P3-5 (новое, advisory):** `append_run_event` теперь дважды берёт `FOR UPDATE` на строку run (сам и внутри `next_run_event_seq`) — лишний ре-лок в той же транзакции, безопасно; при желании можно вызывать внутреннюю логику seq без повторного SELECT. Не дефект.

## 5. Что не проверялось
- Повторный полный `scripts/test.ps1 -DbTests -E2E` Reviewer'ом (см. §2.5, опора на exit 0 Verifier и его лог); remote CI, push, merge, deploy.
- Живые QRadar/Threadlinqs/LLM/Vault (P-4, вне scope H-02); S0–S7/UI/OpenAPI/H-03…H-09 ещё не реализованы.
- Отдельный ручной `alembic downgrade 0044` Reviewer не запускал: downgrade/upgrade прогнан в `test_0045_harness_schema.py` (exit 0) и подтверждён Verifier.
