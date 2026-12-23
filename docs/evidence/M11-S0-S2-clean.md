# M11 H-04 — CLEAN (deslop)

- **Ветка:** `m11-04-s0-s2`
- **Worktree:** `C:\Users\b.tole\.openmausbot\task-workspaces\bfb7074c-20cb-4619-ae4a-3680e5518017\baf4f68a-e9e0-4887-9308-ca2a15c9bc1c\cyberjab-m11-04`
- **База:** `origin/m11-integration @ afa7e96eca05547eb41e2dd2dce8fe8db2f1c0ae`.
- **SHA до:** `aec79ffad073c82a0e2eac67e163f260a62cb469`.
- **SHA после:** этот коммит (`refactor(M11-H-04): strip narration comments (CLEAN)`) поверх `aec79ff`.
- **Область:** только docstring'и и комментарии в новом диффе H-04 и evidence. Код, контракты, сигнатуры, коды/сообщения ошибок, assertions, OpenAPI/`generated.ts`, миграции/SQL, замороженные файлы (`0043`–`0045`, `cloud_model_adapter.py`, `vault_writer.py`) и `main`/`m11-integration`/другие ветки не менялись. Push, merge и deploy не выполнялись.

## Что удалено / переписано

| Файл | Удалено / переписано | Причина |
| --- | --- | --- |
| `backend/app/modules/harness/gates.py` | `G1-G5 are typed skeletons for later stages.` в docstring модуля; `until their stage tickets land` в docstring `GateNotImplementedError` | Тикет/история в описании; смысл (G3–G5 — типизированные заглушки без реализованных оценщиков) сохранён |
| `backend/app/modules/harness/stages/card_composition.py` | `M10`, `H-04 composes…`, `H-05 passes…` в docstring модуля; `M10` в docstring `compose_hunt_card` | Ссылки на тикеты/историю; инварианты (verified proposal, review view `PROPOSED`, self-review → 403, без нового lifecycle) сохранены |
| `backend/app/modules/harness/stages/hypothesis.py` | `existing M10 helper` в docstring модуля | Ссылка на тикет; описание bounded 4-полевого запроса и in-contour заглушки сохранено |
| `backend/tests/test_m11_s0_s2.py` | `M11 H-04`, `M10`, `0045` в docstring модуля; 4 баннера-секции (`Pure helpers and fakes`, `Pure tests: G1, G2 and contracts`, `Pure tests: S2 stage egress, few-shot, budgets and determinism`, `Database/HTTP tests`); пересказывающий комментарий перед replay-проверкой S2 | Навигационный шум, тикет/история и пересказ следующего блока; assertions не тронуты |

Оставлены как высокосигнальные «why»-комментарии: `Unified lock order: advisory(run) first, then the run row FOR UPDATE.` в `orchestrator.py`, контракт `artifact_type -> (contract model, owning stage)` в `artifact_store.py`, `A technique named only in a sentence longer than MAX_QUOTE is not verifiable.` в тесте, а также docstring'и инвариантов tenant scope, pin-проверок, 4-полевого egress, lock order и self-review 403.

Мёртвого кода, недостижимых веток, неиспользуемых импортов/переменных и дублирующих docstring'ов в новом диффе не найдено (`StageBudgetStopped`, реэкспортированный из `stages/hypothesis.py`, используется тестом).

## Diffstat чистки (без evidence)

```
 backend/app/modules/harness/gates.py               |  4 ++--
 .../app/modules/harness/stages/card_composition.py | 11 +++++-----
 backend/app/modules/harness/stages/hypothesis.py   |  2 +-
 backend/tests/test_m11_s0_s2.py                    | 29 ++++----------------
 4 files changed, 13 insertions(+), 33 deletions(-)
```

## Проверки (после чистки, последовательно на `cyberjab_test`)

```text
uv run --directory backend pytest -q tests/test_m11_s0_s2.py tests/test_m11_core.py tests/test_0045_harness_schema.py
  63 passed, 1 warning in 28.55s                                EXIT=0
uv run --directory backend ruff check .         All checks passed! EXIT=0
uv run --directory backend mypy app             Success: no issues found in 187 source files; EXIT=0
uv run --directory backend lint-imports         Contracts: 2 kept, 0 broken; EXIT=0
git diff --exit-code aec79ff -- contracts apps/analyst-web/src/api/generated.ts backend/alembic backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py
                                                пусто                            EXIT=0
git diff --check                                пусто                            EXIT=0
```

- **DB-следы после прогонов** (`cyberjab_test`): `harness.runs=0, artifacts=0, run_events=0, gate_results=0`, `alembic_version=0045`, `pg_locks(advisory)=0`.
- **AST zero behavior change:** Python AST без module/class/function docstring'ов совпадает с `aec79ff` для `gates.py`, `stages/card_composition.py`, `stages/hypothesis.py` и `tests/test_m11_s0_s2.py` (`AST_EQ`).

## Не проверялось

- Remote CI, полный `scripts/test.ps1 -DbTests -E2E`, vitest, Playwright, Verifier и Reviewer не запускались.
- Живые LLM / Threadlinqs / QRadar / Vault не вызывались.
