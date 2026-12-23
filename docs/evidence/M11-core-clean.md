# M11 H-03 — CLEAN (deslop)

- **Ветка:** `m11-03-core`
- **Worktree:** `cyberjab-m11-03`
- **База:** `1074973cc928bbc7801299a1ce9185fcd46dbf3c` (`m11-integration`); `main = b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd` не тронут.
- **SHA до:** `90b43dc7ffc2be6f81a3e38a6834b3f0d4355e57`
- **SHA после:** этот коммит (`refactor(M11-H-03): strip narration comments (CLEAN)`) поверх `90b43dc`.
- **Область:** только комментарии/docstring'и, мёртвые недостижимые ветки в `policy_gate.py` и evidence. Контракты, имена полей, валидаторы, коды/сообщения ошибок, сигнатуры, OpenAPI, `generated.ts`, SQL/DDL, `0043`–`0045` и assertions тестов не менялись. Push, merge и deploy не выполнялись.

## Что удалено / переписано

| Файл | Удалено / переписано | Причина |
| --- | --- | --- |
| `backend/app/modules/harness/__init__.py` | метка `M11` в docstring | Мета-ссылка тикета |
| `backend/app/modules/harness/gates.py` | `H-03` в docstring модуля и `evaluate_gate` | Мета-ссылка тикета; описание G0/каркаса G1–G5 сохранено |
| `backend/app/modules/harness/artifact_store.py` | `H-04+ adds its contracts here` в комментарии к `_CONTRACTS`; `0045` в docstring `ArtifactStore` | Мета-ссылка на будущий тикет и ревизию схемы |
| `backend/app/modules/harness/policy_gate.py` | ссылки `H-01 design §6 / spec §3.6`, `in H-03`, `(OQ-13)`; секционные метки `# READ`, `# PROPOSE`; две недостижимые ветки в `_decide` (`HUMAN_ONLY_TOOLS_V1`/`EXTERNAL_EXECUTE_TOOLS_V1` после ранних `tool_class == … → DENY`) | Мета-ссылки и мёртвый код; «why»-комментарии про `GENERATE`, `HUMAN_ONLY`, `EXTERNAL_EXECUTE` и audit-строку сохранены |
| `backend/app/modules/harness/run_service.py` | `0045` в docstring модуля | Ревизия схемы; инварианты проекций/definer'ов и производных бюджетных счётчиков сохранены |
| `backend/app/modules/harness/orchestrator.py` | `(H-03)` в docstring | Мета-ссылка тикета |
| `backend/app/interfaces/analyst_api/harness_routes.py` | `M11` и `(H-03)` в docstring | Мета-ссылки тикетов |
| `backend/app/interfaces/analyst_api/router.py` | комментарий `# M11 H-03: harness run/advance/timeline routes are additive…` | История тикета; `router.include_router(harness_router)` самодостаточен |
| `backend/tests/test_m11_core.py` | `M11 H-03` в docstring модуля; баннеры `# --- Pure contract tests / Database / HTTP fixtures / Database / HTTP tests ---`; 8 пересказывающих комментариев-нарраций перед assertions | Навигационный шум и пересказ следующего кода; assertions не тронуты |

Оставлены как высокосигнальные «why»-комментарии: `pydantic.ValidationError, kept as a safe refusal`, `GENERATE (allowlisted adapter only; no model call exists yet)`, `HUMAN_ONLY`/`EXTERNAL_EXECUTE` политика, «терминальный/чужой run не принимает run event, governance-аудит всё равно пишется», «чужой tenant-probe не пишет в таймлайн tenant A», «сессия ограничена tenant A».

Мёртвого кода сверх двух недостижимых веток `_decide`, неиспользуемых импортов/переменных и дублирующих docstring'ов не найдено.

## Diffstat чистки

```
 backend/app/interfaces/analyst_api/harness_routes.py |  2 +-
 backend/app/interfaces/analyst_api/router.py         |  2 --
 backend/app/modules/harness/__init__.py              |  2 +-
 backend/app/modules/harness/artifact_store.py        |  4 ++--
 backend/app/modules/harness/gates.py                 |  9 ++++----
 backend/app/modules/harness/orchestrator.py          |  2 +-
 backend/app/modules/harness/policy_gate.py           | 12 +++--------
 backend/app/modules/harness/run_service.py           |  4 ++--
 backend/tests/test_m11_core.py                       | 25 +---------------------
 docs/evidence/M11-core-clean.md                      | добавлен
 9 files changed, 15 insertions(+), 47 deletions(-) (+ evidence)
```

## Проверки (после чистки)

Выполнены на `cyberjab_test` (head `0045`); `cyberjab_m5b_test` не использовался.

```text
uv run --directory backend pytest -q tests/test_m11_core.py tests/test_0045_harness_schema.py
  30 passed, 1 warning in 17.79s                              EXIT=0
uv run --directory backend pytest -q tests/test_openapi_contract.py tests/test_analyst_contract_has_no_operator_surface.py tests/test_m10_ui_contract.py tests/test_m6r4d_contract.py tests/test_m7d_contract.py tests/test_m8e_contract.py tests/test_m9_06_wiring.py
  41 passed, 1 warning in 12.52s                              EXIT=0
uv run --directory backend ruff check .          All checks passed!            EXIT=0
uv run --directory backend mypy app               Success: no issues found in 181 source files; EXIT=0
uv run --directory backend lint-imports           Contracts: 2 kept, 0 broken; EXIT=0
git diff --check                                               EXIT=0
git diff --exit-code 90b43dc -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts
                                                               EXIT=0 (пусто)
git diff --exit-code 90b43dc -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/alembic/versions/0045_harness_schema.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py docs/evidence/M11-core.md
                                                               EXIT=0 (пусто)
```

## Проверка zero behavior change

- Python AST (без module/class/function docstring'ов) всех изменённых модулей и теста совпадает с `90b43dc`, кроме `policy_gate.py`.
- В `policy_gate.py` AST-диф — только удаление двух недостижимых `if`-веток (`request.tool in HUMAN_ONLY_TOOLS_V1` / `EXTERNAL_EXECUTE_TOOLS_V1`): ранние проверки `tool_class == "HUMAN_ONLY"` и `tool_class == "EXTERNAL_EXECUTE"` (классы выводятся из того же `TOOL_CLASSES_V1`) уже возвращают те же `DENY`/reason_code; все ветки покрыты `tests/test_m11_core.py` (`30 passed`).
- Строковые литералы, сигнатуры, схемы и SQL не менялись; `contracts/analyst/openapi.json` и `apps/analyst-web/src/api/generated.ts` без diff относительно `90b43dc`.
- `main` (`b52a1cc`) и `m11-integration` (`1074973`) не тронуты; `m11-03-core` содержит коммит поверх `90b43dc`.

## Не проверялось

- Remote CI, полный `scripts/test.ps1 -DbTests -E2E`, vitest, Playwright, Verifier и Reviewer не запускались.
- Живые LLM / Threadlinqs / QRadar / Vault не вызывались.
