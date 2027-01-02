# M15-SVC-01c — проводка существующего deterministic generator/H1 в воркер SVC-01 (AC4 «existing path»)

- **Итог:** additive-адаптер `HarnessHypothesisFanout` в `backend/app/modules/feed_sync/fanout.py` реализует существующий seam `HypothesisFanoutPort` и для каждого клиента из job-контекста вызывает **существующий** детерминированный путь `build_hypothesis_batch_v2` (harness/hypothesis_v2.py) и публикует запечатанный S2-артефакт `HYPOTHESIS_PROPOSAL` в существующую H1-очередь. Заглушка-`HypothesisFanoutPort` заменена реальной проводкой; второго генератора и обхода гейтов нет.
- **Ветка:** `m15-svc-01c-fanout` (база `6e9b147` = tip `m15-multiagent`). `main = 4f02d38` и `m15-multiagent = 6e9b147` — НЕ тронуты; push/merge/deploy не делались.
- **Коммиты:** RED `bf0101d` (тест против заглушки) → GREEN `f5ca92c` (реальная проводка). Рабочее дерево чистое.
- **Файлы:** `backend/app/modules/feed_sync/fanout.py` (адаптер), `backend/tests/test_m15_sync_worker.py` (+1 тест + фикстуры-хелперы), `docs/evidence/M15-SVC-01c.md` (new). Diffstat vs `m15-multiagent`: 2 файла, +365/−4 (без этого evidence-файла).

## 1. Что сделано

`HarnessHypothesisFanout(context, report, inventory_content, metadata_registry, enqueue, model, ledger_rows=(), clock=..., authorize=None, on_usage=None)` реализует `HypothesisFanoutPort.generate(target, threat) -> HypothesisArtifact` (сигнатура из M15-SVC-01 не меняется) и на каждый вызов:

1. связывает `RunContext` с тенантом `target.customerId` и inventory-пинами клиента из job-контекста (`model_copy`);
2. строит S1-brief существующим `build_intel_brief` из pinned-отчёта;
3. вызывает **существующий** `build_hypothesis_batch_v2` (v2: evidence-атомы, дискриминаторы, assessment, seal, G2-качество) — 0 собственной логики гипотез;
4. запечатывает батч существующим `seal_stage_artifact("HYPOTHESIS_PROPOSAL", "S2", batch, ...)`;
5. отдаёт запечатанный S2-артефакт в инжектированный H1-publish seam и возвращает `HypothesisArtifact` с `queueRef` из seam, `verdict`/`score` из числа proposals.

Инжектируются `model` (структурный `_HypothesisModelPort`; в проде — детерминированная in-contour модель, в тесте — in-memory), `metadata_registry` и `enqueue` (S2→H1 publish), поэтому `feed_sync/**` остаётся без провайдерных/сетевых/БД импортов. Тип модели задан локальным структурным Protocol: модуль-провайдер намеренно не импортируется (source-scan `test_feed_sync_has_no_llm_or_network_imports` запрещает его имя в `feed_sync/**`).

## 2. TDD RED → GREEN

| Шаг | Команда | Результат | Exit |
| --- | --- | --- | --- |
| RED `bf0101d` | `uv run --directory backend pytest -q "tests/test_m15_sync_worker.py::test_harness_fanout_delivers_the_existing_v2_batch_to_h1_per_tenant"` | `assert 0 == 2` — заглушка не кладёт ни строки в H1-очередь | `1` |
| GREEN `f5ca92c` | то же | `1 passed` | `0` |
| GREEN (файл) | `uv run --directory backend pytest -q tests/test_m15_sync_worker.py` | `30 passed, 2 skipped` (было 29/2) | `0` |

## 3. Верификация (реальные exit codes)

| Проверка | Команда | Результат | Exit |
| --- | --- | --- | --- |
| Targeted pytest | `uv run --directory backend pytest -q tests/test_m15_sync_worker.py` | `30 passed, 2 skipped` (2 DB-теста без `TEST_DATABASE_URL*`) | `0` |
| Ruff | `uv run --directory backend ruff check .` | `All checks passed!` | `0` |
| Mypy strict | `uv run --directory backend mypy app` | `Success: no issues found in 247 source files` | `0` |
| Import Linter | `uv run --directory backend lint-imports` | `Contracts: 2 kept, 0 broken.` | `0` |
| Frozen (ticket) | `git diff --exit-code m15-multiagent -- backend/app/modules/harness/human_gates.py backend/app/modules/harness/gates.py backend/app/modules/harness/contracts.py` | пустой diff | `0` |
| Frozen v2 (broad) | `git diff --exit-code m15-multiagent -- backend/app/modules/harness backend/app/modules/hunting/contracts.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py` | пустой diff | `0` |
| DDL `0001–0050` | `git diff --exit-code m15-multiagent -- 'backend/alembic/versions/00[0-5][0-9]*'` | пустой diff | `0` |
| Alembic heads | `uv run --directory backend alembic heads` | `0050 (head)` | `0` |

## 4. Покрытие AC

| AC | Как закрыт | Проверка |
| --- | --- | --- |
| 1. гипотезы попадают в существующую H1-очередь существующим путём; 0 параллельного/дублирующего генератора; 0 обхода гейтов | адаптер вызывает `build_hypothesis_batch_v2` + `seal_stage_artifact` → H1-publish seam; собственная логика гипотез отсутствует | `test_harness_fanout_delivers_the_existing_v2_batch_to_h1_per_tenant` |
| 2. 0 LLM/облака; 0 сокетов; `socket_guard()` зелёный | `model`/`registry` инжектируются (in-memory в тесте); тест под `socket_guard()`; `feed_sync/**` без сетевых/провайдерных импортов | тот же тест + `test_feed_sync_has_no_llm_or_network_imports` |
| 3. tenant только из job-контекста; подмена tenant в данных не меняет адресата | `RunContext.customerId` ← `target.customerId`; фид-элемент с чужим tenant (`ORG_C`) не появляется в адресатах | тот же тест (`by_tenant == {ORG_A, ORG_B}`, `ORG_C not in by_tenant`) |
| 4. seam заменён реальным адаптером; тест подтверждает попадание в H1-очередь | `HarnessHypothesisFanout` — реальная реализация; RED доказывает отсутствие строк при заглушке, GREEN — попадание | RED/GREEN выше |
| 5. `human_gates.py`/`gates.py`/`contracts.py`/frozen v2 — 0 diff; `0001–0050` — 0 diff | только вызов существующих сигнатур | §3 |

## 5. Границы

- `human_gates.py`/`gates.py`/`contracts.py`/frozen v2 — только вызовы, 0 правок; `0001–0050` — 0 diff; head `0050`.
- `feed_sync/**` без импорта провайдера/сети/БД; `enqueue`/`model`/`registry` инжектируются.
- Прод-проводка entrypoint `scripts/m15_sync_worker.py` на адаптер — вне объявленного scope этого тикета (Files touched = `fanout.py` + тест + evidence); адаптер поставляется как drop-in замена заглушки seam.
- `main`/`m15-multiagent` не тронуты; push/merge не делались.
