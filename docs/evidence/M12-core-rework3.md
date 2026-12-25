# M12 H-03 REWORK round 3 — P1-1 (camelCase/экранированные пары) + P2-1…P2-4 + дешёвые P3

- **База реворка:** `m12-03-core @ aec52e909ca7b344d0d191bc41b02518c4fe4732` (история не переписана).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **`main` / `m12-integration`:** не тронуты (`main = f0d87f3`, `m12-integration = f58331e`), merge не выполнялся.
- **Вход:** `docs/evidence/M12-H-03-review.md` (Reviewer BLOCK: P1×1, P2×4, P3×10).
- **Файлы Verifier/Reviewer** (`backend/tests/probes/m12_core_verify_probe.py`,
  `docs/evidence/M12-H-03-review.md`, `docs/evidence/M12-core-final-verify.md`) не изменялись.

## Изменённые файлы

- `backend/app/modules/copilot/redaction.py` — P1-1, P3-6 (частично), P3-7.
- `backend/app/modules/copilot/intents.py` — P2-1.
- `backend/app/modules/copilot/contracts.py` — P2-2, P2-3, P3-3, P3-4.
- `backend/app/modules/copilot/templates.py` — P2-4.
- `backend/app/modules/copilot/policy.py` — P3-1 (`spent()`).
- `backend/tests/test_m12_core.py` — регресс-тесты (230 → 277 тестов).
- `docs/evidence/M12-core-rework3.md` — этот файл.

## Что изменено по пунктам

### P1-1 (blocker) — `redaction.py`
1. `_JOIN = r"(?:\s|[_-])*"` — составные ключи допускают zero/many разделителей и camelCase:
   `accessToken`, `refreshToken`, `clientSecret`, `authToken`, `sessionToken`, `secretKey`,
   `apiKey`, `privateKey`, `idToken`, `bearerToken`, `access_token`, `refresh_token`, `client_secret`,
   `session_key`, `api  key`, `api-key`, `apiKey` (все через один источник `_SECRET_KEY`).
2. `_KEY_WRAPPED` для `_SECRET_KEY_QUOTED`: прямые `"…"`, `'…'`, типографские `“…”`, `«…»`,
   `„…“`, квадратные `[…]`; значения — `"…"`, `'…'`, `«…»`, `“…”`, `„…“` (до 10000 символов)
   или unquoted-токен до 512.
3. Экранированный JSON: `_variants(text)` даёт копию с `\"` → `"` и `\'` → `'`; `contains_secret`
   проверяет обе формы (`{\"password\": \"hunter2\"}`, `\"password\":\"hunter2\"`).
4. Benign-контроль `{"accessToken": null}`: после разделителя `_NOT_LITERAL` исключает
   `null|none|true|false` (как unquoted-значения); `{"accessToken": null}`, `{"refreshToken": null}`
   остаются OK; `access token rotation`, `секрет фирмы`, `password policy` — OK.
5. P3-7: `_BEARER_CANDIDATE` допускает `\s*` между `Bearer` и токеном (`Bearer\nabc123`,
   `Bearer\r\n9f8e…` отклоняются).
6. P3-6 (частично): смешанный регистр считается токеном только при длине ≥12 → `Bearer OAuth`,
   `Bearer OpenID`, `Bearer AuthToken`, `Bearer IDToken`, `Bearer GraphQL`, `Bearer gRPC`,
   `Bearer Keycloak` больше не отклоняются. `Bearer OAuth2` (цифра 2) по-прежнему отклоняется —
   компромисс с обязательным `bearer abc123`; зафиксировано в рисках.

### P2-1 — `intents.py`
`_TECHNIQUE_RE`: lookahead `(?![0-9.])` → `(?![0-9]|\.[0-9])`. `T1059.001.` в конце предложения,
`?`, `,`, `)` извлекаются; `T1059.0012`, `T1059.001.2`, `T12345` — по-прежнему
`NEEDS_CONTEXT`/`technique_id=None`.

### P2-2 — `contracts.py`
`TitleText` дополнен `AfterValidator(_nonblank_title)`: `if not value.strip(): raise ValueError`.
`CopilotSessionCreateIn(title="   ")`, `CopilotSessionPatchIn(title=" ")`, `title="\t\n"` →
`ValidationError` (422), а не 500 на CHECK `ck_copilot_sessions_title`.

### P2-3 — `contracts.py`
`build_context_ref(kind="CLIENT")` возвращает digest `None` (без прикрепления sha);
`CopilotContextRef` для `CLIENT` отклоняет любой `digest` (единое представление, `context_digest IS NULL`
как в `0047`). Для не-CLIENT — digest обязателен и сверяется как раньше. Тесты `_ctx("CLIENT")` и
`test_full_pure_slice_makes_zero_egress_attempts` согласованы (`digest is None`).

### P2-4 — `templates.py`
Добавлен `_fit_limit(text)` с явным детерминированным маркером `\n… (ответ усечён)` и лимитом
`MAX_ASSISTANT_CONTENT = 8000` (импорт из `contracts`). Применён ко всем публичным рендерам
(`explain_relevance_response`, `recommend_fields_response`, `simplify_aql_response`,
`generate_hypothesis_response`, `object_status_response`, `draft_field_mapping_response`,
`draft_note_response`, `tool_denied_response`, `with_agent_attribution`, `unknown_response`,
`needs_context_response`). На максимумах контракта (32 фактора × explanation 1000 + evidence 200/300;
60 полей) рендер ≤ 8000 и проходит `screen_content(..., kind="assistant")`.

### P3
- **P3-1 `policy.py::CopilotMessageBudget.spent`:** результат клампится к `le`-границам
  (`usedToolCalls ≤ 10_000`, `elapsedMs ≤ 600_000`), `duration_ms` отрицательный → 0.
- **P3-3 `contracts.py::_bounded_result_ref`:** `float` с `not math.isfinite` (NaN/±Inf) →
  `ValueError`; `CopilotSuggestionOut(resultRef={"x": nan/inf})` → `ValidationError`.
- **P3-4 `contracts.py::CopilotMessageOut`:** `model_validator` ограничивает `role == "user"` до
  `MAX_USER_CONTENT = 4000`; assistant по-прежнему до 8000.
- **P3-2 `available_actions(..., is_owner)` — НЕ изменён (осознанно):** сделать `is_owner` обязательным
  или default `False` нельзя без нарушения неизменяемой пробы Verifier: `m12_core_verify_probe.py:423-439`
  вызывает `CopilotPolicy.available_actions(("ANALYST",), ..., "PROPOSED")` без `is_owner` и ожидает
  `["APPLY","DISCARD"]`; при `default False`/обязательном параметре проба даёт FAILURES>0. Кроме того,
  H-04 ticket вызывает `CopilotPolicy.available_actions(roles, target_kind, status)` без `is_owner`.
  В `test_m12_core.py` все вызовы теперь передают `is_owner=True` явно; H-04/H-05 должны передавать
  `is_owner` явно (владелец сессии из `Identity.user_id`).

## TDD RED → GREEN (фактические exit codes)

- **RED** (тесты добавлены, код ещё не исправлен):
  `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 1**:
  `36 failed, 241 passed, 1 warning in 3.40s` (camelCase/экранированные/типографские пары, `Bearer` с
  переводом строки, `Bearer OAuth` и др. benign, `T1059.001.`, пробельный title, CLIENT digest,
  шаблоны >8000, `spent()` за границами, NaN resultRef, user content 4001).
- **GREEN:**
  - `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 0**:
    `277 passed, 1 warning in 0.77s` (warning — внешний `StarletteDeprecationWarning`).
  - `uv run --directory backend python tests/probes/m12_core_verify_probe.py` → **exit 0**:
    `TOTAL CHECKS=1195 FAILURES=0`, `ALL PROBES PASSED` (проба Verifier без правок).

## Проверки (фактические exit codes)

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `277 passed, 1 warning in 0.77s` |
| G2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` не FAIL |
| G3 | `uv run --directory backend python <m12-03-rw3-mini.py>` (свой мини-скрипт) | **0** | `MINI CHECKS=327 FAILURES=0` (P1-1 формы все 3 kind, benign все 3 kind, P2/P3 кейсы) |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G7 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| G8 | `git diff --exit-code f58331e..HEAD -- <замороженные: field_onboarding.py, importing.py, hunting/review_service.py, modules/agents, modules/harness, 0047_copilot_schema.py>` | **0** | пустой diff |
| G9 | `git diff --exit-code aec52e9 -- backend/tests/probes/m12_core_verify_probe.py docs/evidence/M12-H-03-review.md docs/evidence/M12-core-final-verify.md` | **0** | файлы Verifier/Reviewer не изменялись |
| G10 | `DENYLIST_TERMS=<синтетический canary> node scripts/denylist-scan.mjs --require-all backend/app/modules/copilot backend/tests/test_m12_core.py` | **0** | `DENYLIST PASS: 0 hits; 1 term(s) across 10 text file(s).` |

Производительность (проверено локально на 8k-входах после P1-1): худшее ~14 мс
(`"` × 8000 — 13.9 мс; `api` + 8000 пробелов — 10.3 мс; `secret` + 8000 пробелов — 9.7 мс;
`\"password\"`-повторы — 8.5 мс; `bearer ` × 1140 — 5.5 мс) — ReDoS/квадратичной деградации нет.

## Остаточные риски

- **P3-2 (`available_actions` fail-closed):** не изменён из-за несовместимости с неизменяемой пробой
  Verifier и сигнатурой H-04 ticket (см. выше); все тесты H-03 передают `is_owner` явно. H-04/H-05
  обязаны передавать `is_owner` от серверной проверки владельца.
- **P3-6:** `Bearer OAuth2` (содержит цифру) всё ещё даёт 422; приемлемый компромисс ради
  обязательного `bearer abc123`. Короткие чисто строчные токены (`Bearer abcdef`) по-прежнему не
  ловятся (задокументировано в `M12-core-rework2.md`).
- **P1-1:** camelCase-ключи ловятся как отдельные ключи после кавычки/разделителя/пробела; суффикс
  внутри произвольного идентификатора (`myAccessToken=...`) блокируется lookbehind (не входил в
  обязательные формы). Экранирование нормализуется только `\"`/`\'`; двойное экранирование
  `\\\"` не покрыто.
- **P2-4:** усечение шаблонов детерминированно, с явным маркером `… (ответ усечён)`, но обрезает
  текст по символу (без учёта границ строк); для `recommend_fields_response` UUID инвентаря при
  прохождении через `screen_content` маскируется (`***`) — допустимо, текст ответа остаётся ≤8000.
- `OBSERVATION duplicate ordering` пробы Verifier (`A-v2` vs `B-v1`) — не FAIL, вне P1/P2/P3;
  поведение `(version, createdAt, id)` не менялось.
- `scripts/test.ps1 -DbTests -E2E`, remote CI, CLEAN/Verifier/Reviewer — вне этого реворка.
