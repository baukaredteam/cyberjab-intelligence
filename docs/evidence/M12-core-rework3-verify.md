# M12 H-03 — RE-VERIFY (round 4) после rework3: P1-1 camelCase/экранированные пары, P2-1…4, P3

- **Вердикт:** **BLOCKED** — P0 = 0, P1 = 1 (реалистичный обход: camelCase-ключи с префиксом —
  `{"dbPassword": "hunter2"}`, `{"jwtSecret": …}`, `{"appSecret": …}`, `{"consumerSecret": …}`,
  `{"signingKey": …}`, `{"encryptionKey": …}`, `oauthClientSecret=…`, `myAccessToken=…` — проходят
  `screen_content` сырыми, во всех 3 kind), P2 = 1 (ложный 422 на легитимном JSON
  `{"tokenType": "Bearer", "expiresIn": 3600}`), P3 = 4 advisory. Все заявленные формы из
  `M12-H-03-review.md` §P1-1 и P2-1…4/P3-фиксы подтверждены закрытыми; гейты зелёные.
- **База проверки:** `m12-03-core @ b1f6fa7b3ac1c3435cb2669b7483c360cc0c56e2` (= `origin/m12-03-core`);
  дельта rework3 `aec52e9..b1f6fa7` (`0be0336` fix+tests, `b1f6fa7` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`,
  `m12-integration = origin/m12-integration = f58331e` — не тронуты; merge не выполнялся.
  Файлы Verifier/Reviewer (`tests/probes/m12_core_verify_probe.py`, `M12-H-03-review.md`,
  `M12-core-final-verify.md`) не изменены (`git diff --exit-code aec52e9..HEAD -- <3 файла>` → **0**).
  В этом коммите — только `docs/evidence/M12-core-rework3-verify.md`; код не правился.

## Независимые команды и фактические exit codes

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Вывод |
| --- | --- | --- | --- |
| V1 | `python tests/probes/m12_core_verify_probe.py` (моя проба, без правок) | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` осталась (не FAIL) |
| V2 | `pytest -q tests/test_m12_core.py` | **0** | `277 passed, 1 warning in 0.75s` (внешний `StarletteDeprecationWarning`) |
| V3 | `ruff check .` | **0** | `All checks passed!` |
| V4 | `mypy app` | **0** | `Success: no issues found in 202 source files` |
| V5 | `lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (202 files, 753 deps) |
| V6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| V7 | `rg -n 'integrations' backend/app/modules/copilot` | **0** | только `policy.py:19 ... cloud_model_config import kill_switch_enabled` |
| V8 | `git diff --exit-code f58331e..HEAD -- <замороженные: 0043–0047, cloud_model_adapter.py, vault_writer.py, relevance/engine.py, modules/{agents,hunting,harness}, customers/{field_onboarding,importing}.py, analyst_api/{onboarding,harness,hunt,hunt_generation,hunting}_routes.py, SessionsPage.tsx, client.ts, core, openapi.json, generated.ts>` | **0** | пустой diff |
| V9 | `git diff --name-only aec52e9..HEAD` | **0** | `contracts.py`, `intents.py`, `policy.py`, `redaction.py`, `templates.py`, `test_m12_core.py`, `evidence/M12-core-rework3.md` — только copilot-слой/тесты/evidence |
| V10 | Внешний ad-hoc скрипт round 4 (`m12_rework3_verify_extra.py`, вне репозитория; все 3 kind) | **1** | `ROUND4 CHECKS=512 FAILURES=6`: 0 FAIL в 58×3 обязательных секретных формах, 0 FAIL в P2-1…4/P3-проверках; 6 FAIL — только в моих дополнительных benign-кейсах: 3× `apiKey = null` (P3-2 ниже) и 3× `{"tokenType": "Bearer", "expiresIn": 3600, "expiresAt": …}` (P2 ниже) |
| V11 | Целевой P1-пробник (15 camelCase-форм × 3 kind, вывод ниже) | **0** (скрипт отработал) | все 15 форм → `PASSED_RAW` во всех 3 kind (см. P1) |

## Подтверждено закрытым (по `M12-H-03-review.md`)

- **P1-1 (перечисленные формы) — закрыт.** Во всех 3 kind → 422 `COPILOT_SECRET_REJECTED` (canary не
  эхом, статус/код верные):
  `{"accessToken": "eyJ…"}`, `{"refreshToken": "9f8e…"}`, `{"clientSecret": "s3cr3t…"}`,
  `{"authToken": "abc123def456"}`, `{"sessionToken": …}`, `{"secretKey": …}`, `{"idToken": …}`,
  `{"bearerToken": …}`, `{"apiKey": …}`, `{"privateKey": …}`, `{"sessionKey": …}`, `{"accessKey": …}`,
  `accessToken=…`, `refreshToken: …`, `clientSecret=…`, `authToken=…`, `sessionToken: …`, `secretKey=…`,
  `idToken: …`, `bearerToken=…`, `apiKey=…`, `privateKey: …`, `accessToken  =  …`,
  `{"access_token": …}`, `client_secret: …`, `refresh_token=…`, `{\"password\": \"hunter2\"}`,
  `\"password\":\"hunter2\"`, `{\"accessToken\": \"eyJabc123\"}`, `\"clientSecret\": \"s3cr3t\"`,
  `“password”: “hunter2”`, `«password»: «hunter2»`, `„password“: „hunter2“`, `[password] = hunter2`,
  `[password]: hunter2`, `“пароль”: “секрет”`, `«пароль»: «секрет»`, `[пароль]: секрет`,
  `“accessToken”: “abc123def456”`, `«clientSecret»: «c3…»`, `[accessToken]: …` (всего 58 форм × 3 kind).
- **Benign-контроли — проходят и не изменяются (3 kind):** `{"accessToken": null}`,
  `{"refreshToken": null}`, `access token rotation`, `access token expired`, `refresh token policy`,
  `refresh token expired`, `секрет фирмы`, `password policy`, `client secret rotation`,
  `id token validation`, `session token expiry`, `secret key management`, `api key rotation policy`,
  `token budget`, `secret sauce`, `vault room`, `sk-`, `task-1234`, `ключ доступа выдан`,
  `парольная политика`, `токен обновлён`, `секрет раскрыт`, `authorization module`,
  `bearer of good news`, `bearer token`, `bearer authentication`,
  `{"expiresIn": 3600, "tokenType": "Bearer"}`, `{"accessToken": true}`, `{"accessToken": false}`,
  `{"refreshToken": false}`, `{"access_token": null}`, `accessToken: null`, `refreshToken = null`,
  `{"accessToken": ""}`, `{"refreshToken": ""}`, `{"tokenCount": 5}`, `{"maxTokens": 4096}`,
  `{"tokenBudget": 1000}`, `{"passwordField": "name"}`, `{"accessTokenType": "Bearer"}`,
  `{"tokenType": "Bearer"}` (когда `"Bearer"` — последняя строка; с последующей строкой в кавычках —
  **падает**, см. P2),
  `Bearer OAuth`, `Bearer OpenID`, `Bearer AuthToken`, `Bearer IDToken`, `Bearer GraphQL`, `Bearer gRPC`,
  `Bearer Keycloak`, `Bearer JWT`, `Bearer $TOKEN`, `Bearer <token>`, `OAuth 2.0 bearer tokens`,
  `java script basics`, `«сессионный токен»`, `«ключ шифрования»`, `Строка 1\nСтрока 2\tконец`,
  `bearer\nof good news`, `Покажи статус run`, `Note: status: OPEN`.
- **P2-1 (техника с точкой) — исправлен** (`intents.py:38`): `Какие поля под T1059.001.` (`.` в конце,
  `?`, `,`, `)`, `...`, пробел после точки, нижний регистр) → `RECOMMEND_FIELDS`, `technique_id=T1059.001`
  в `CLIENT` и `REPORT`; `T1059.0012`, `T1059.001.2`, `T12345` → `technique_id=None`
  (`NEEDS_CONTEXT` в CLIENT / `RECOMMEND_FIELDS` без техники в REPORT).
- **P2-2 (пробельный title) — исправлен** (`contracts.py:78-90`): `CopilotSessionCreateIn(title=...)` и
  `CopilotSessionPatchIn(title=...)` на `"   "`, `"\t\n"`, `" "`, `"\u00a0"`, `" \t \n "` → `ValidationError`;
  `CopilotSessionOut(title="   ")` → `ValidationError`; непустые `"  ok  "`, `" ok "`, 120 символов —
  приняты, 121 — отклонён.
- **P2-3 (CLIENT digest) — исправлен** (`contracts.py:180-215,243-245`):
  `build_context_ref(kind="CLIENT").digest is None`, default `CopilotSessionCreateIn().context.digest is None`;
  `CopilotContextRef(kind="CLIENT", digest=D1)` → `ValidationError`; CLIENT без digest/`digest=None` — ок;
  REPORT/HUNT_HYPOTHESIS/HARNESS_RUN/FIELD_ONBOARDING — digest есть, 64 hex, равен `expected_digest()`,
  неверный digest отклоняется.
- **P2-4 (шаблоны на максимумах) — исправлен** (`templates.py:10-18` и рендеры): 32 фактора ×
  полные поля (`factor` 64, `evidenceField` 200, `evidenceValue` 300, `explanation` 1000) → рендер ≤ 8000
  (усечён, оканчивается `\n… (ответ усечён)`), `screen_content(kind="assistant")` проходит;
  60 полей инвентаря × 200/64/200/200 → ≤ 8000 с маркером, `screen_content` проходит; все публичные
  рендеры (`simplify_*`, `generate_*`, `object_status`, `draft_*`, `tool_denied`, `with_agent_attribution`,
  `needs_context`, `unknown`) на 9000-символьных входах → ≤ 8000 с маркером; малые ответы не усекаются
  (`SUFFIX` отсутствует, `screen_content` возвращает тот же текст); усечённый ответ проходит
  `CopilotMessageOut(role="assistant")`.
- **P3-фиксы:** `spent()` клампится к `le` (`usedToolCalls ≤ 10_000`, `elapsedMs ≤ 600_000`),
  отрицательный `duration_ms` → 0 к elapsed, исходный объект не мутируется, результат валиден;
  `resultRef` с `NaN`/`Inf`/`-Inf` (включая вложенные) → `ValidationError`, конечные `float`/int/bool/None
  проходят и дампятся с `allow_nan=False`; `CopilotMessageOut(role="user")` 4000 ок / 4001 и 5000 →
  `ValidationError`, `role="assistant"` 8000 ок / 8001 → отказ; `Bearer\nabc123`, `Bearer\r\n9f8e…`,
  `bearer\n9f8e…`, `Bearer\neyJ…` → 422 (было P3-7); `Bearer OAuth/OpenID/AuthToken/IDToken/GraphQL/gRPC/
  Keycloak/JWT` — приняты без изменений; `Bearer OAuth2` — по-прежнему 422 (подтверждено).
- **P3-2 (`available_actions(..., is_owner=True)`):** сигнатура не изменена (`is_owner` default `True`),
  3-аргументный вызов по-прежнему возвращает `["APPLY","DISCARD"]` — моя проба не ломается (V1);
  `is_owner=False` явно → `[]` для всех 4 chat-ролей. Остаётся P3 advisory для H-04/H-05: apply-пути
  обязаны передавать серверный `is_owner` (владение сессией из `Identity.user_id`), не полагаться на
  дефолт.

## Issues

### P1 (BLOCKER) — camelCase-ключи с префиксом (`dbPassword`, `jwtSecret`, `appSecret`, …) проходят сырыми

**Файлы/строки:** `backend/app/modules/copilot/redaction.py:25-34` (`_SECRET_KEY` — закрытый список
составных имён: нет `app*/consumer*/signing*/encryption*/jwt*/webhook*/user*/admin*/db*`), `:48-55`
(`_SECRET_KEY_QUOTED` с lookbehind `(?<![A-Za-zА-Яа-яЁё0-9])` на `:49` блокирует ключ как суффикс
camelCase-идентификатора), `:56-60` (`_SECRET_KEY_BARE`, тот же lookbehind на `:57`). Frozen-хелперы
также слепы: `hunting/review_service.py:62` и `customers/field_onboarding.py:224-231` используют `\b`,
который не срабатывает на границе `bP` в `dbPassword`.

**Точное воспроизведение (все 3 kind: `user`/`assistant`/`suggestion` → `PASSED_RAW`, без 422):**

```text
'{"dbPassword": "hunter2"}'          -> PASSED_RAW × 3
'dbPassword=hunter2'                 -> PASSED_RAW × 3
'{"userPassword": "hunter2"}'        -> PASSED_RAW × 3
'{"adminPassword": "hunter2"}'       -> PASSED_RAW × 3
'{"jwtSecret": "s3cr3tvalue"}'       -> PASSED_RAW × 3
'jwtSecret: s3cr3tvalue'             -> PASSED_RAW × 3
'{"webhookSecret": "whsec_abc123"}'  -> PASSED_RAW × 3
'{"appSecret": "abc123def456"}'      -> PASSED_RAW × 3
'{"consumerSecret": "abc123def456"}' -> PASSED_RAW × 3
'{"signingKey": "abc123def456"}'     -> PASSED_RAW × 3
'{"encryptionKey": "abc123def456"}'  -> PASSED_RAW × 3
'{"oauthClientSecret": "abc123def456"}' / 'oauthClientSecret=abc123def456' -> PASSED_RAW × 3
'{"myAccessToken": "abc123def456"}' / 'myAccessToken=abc123def456'         -> PASSED_RAW × 3
```

(для контраста `{"accessToken": "abc123def456"}` и `db_password=hunter2` → 422; `{"dbPassword": …}` —
нет). Это те же реалистичные пары ключ→значение, что и P1-1 Reviewer: `dbPassword`/`userPassword`/
`adminPassword` в конфигах БД, `jwtSecret`/`webhookSecret`/`appSecret`/`consumerSecret` в OAuth/JWT-
конфигах, `signingKey`/`encryptionKey` в ключах подписи/шифрования; часть — прямо из списка брифа
(`appSecret`, `consumerSecret`, `signingKey`, `encryptionKey`, «что применимо»). Секрет сохраняется
сырым в `copilot.messages.content`/`suggestions.body` — нарушение §0.7 / OQ-06 / H-03 «пары
ключ→значение». Benign-конфликта у этих имён нет: `tokenCount`, `maxTokens`, `tokenBudget`,
`passwordField`, `accessTokenType`, `secret sauce`, `api key rotation policy` и др. должны остаться
разрешёнными. **Не чинил — зона Engineer.** Направление фикса: матчить ключевые слова как суффикс
camelCase-/word-идентификатора (нормализация camelCase → слова перед проверкой, либо снятие
lookbehind для суффиксов `password|passwd|pwd|secret|token|key` с проверкой benign-
идентификаторов вроде `tokenCount`/`maxTokens`/`passwordField`), плюс обобщить `(?:…)?(?:secret|key)`
для `app*/consumer*/signing*/encryption*/jwt*/webhook*`.

### P2 (не блокер вердикта, но реальный ложный 422) — `"Bearer"` как значение JSON + следующая строка в кавычках

`{"tokenType": "Bearer", "expiresIn": 3600}`, `{"token_type": "Bearer", "expires_in": 3600}`,
`{"scheme": "Bearer", "format": "JWT"}`, `{"authScheme": "Bearer", "header": "Authorization"}` →
422 `COPILOT_SECRET_REJECTED` во всех 3 kind. Пример из брифа
`{"expiresIn": 3600, "tokenType": "Bearer"}` проходит только потому, что `"Bearer"` — последняя
строка; стоит переставить ключи — 422. Причина: `_BEARER_CANDIDATE` (`redaction.py:61-66`) после
`Bearer` может начать quoted-альтернативу с **закрывающей** кавычки значения `"Bearer"` и захватить
`", "` (закрывающая кавычка + запятая + открывающая кавычка следующего ключа) как «значение в
кавычках»; `_looks_like_bearer_token` (`:78-80`) считает любую непустую строку в кавычках токеном.
Фикс: для quoted-значения требовать хотя бы один буквенно-цифровой символ внутри (или не начинать
quoted-матч с кавычки, закрывающей значение), сохранив `Bearer «redacted 16 chars»` → 422.

### P3 (advisory, не блокеры)

1. **`apiKey = null` / `api_key = null` / `password = null` / `token = null` → 422** (а
   `{"apiKey": null}`, `{"accessToken": null}`, `{"refreshToken": null}` — OK): `_NOT_LITERAL`
   (`redaction.py:47`) не применяется, потому что раньше срабатывает frozen
   `contains_secret_material` (`hunting/review_service.py:62`). Непоследовательная benign-обработка
   null-значений у ключей из старого списка; не блокер.
2. **Экзотические обёртки/экранирования** (не входили в обязательный список): `‘password’: ‘hunter2’`
   (одинарные типографские), `[ password ]: hunter2` (пробелы в скобках), `‹password›: hunter2`,
   двойное экранирование `\\\"password\\\"` — проходят; `password -> hunter2`, `password is hunter2` —
   по дизайну вне пар с `:`/`=`.
3. **`Bearer OAuth2` всё ещё 422** (`redaction.py:78-93`, цифра в значении): подтверждено, принятый
   компромисс с обязательным `bearer abc123`; `Bearer OAuth/OpenID/AuthToken/IDToken/GraphQL/gRPC/
   Keycloak` теперь проходят (P3-6 частично закрыт).
4. **`available_actions(..., is_owner=True)`** остаётся fail-open дефолтом (P3-2 не менялся):
   H-04/H-05 обязаны передавать серверный `is_owner`; моя проба (3-аргументный вызов) не ломается.
   `OBSERVATION duplicate ordering` (`agents.py:66-67`) без изменений.

## Что не проверялось

- Реальный Postgres/definer-проекции, HTTP/OpenAPI/generated.ts, UI, purge CLI, полный гейт
  `scripts/test.ps1 -DbTests -E2E`, remote CI — вне среза H-03/rework3.
- Сеть — только socket-spy + AST-скан (без реального внешнего трафика).
- Секреты с полностью произвольными именами полей (`mything=secret`) — по дизайну H-01 §5.4 не
  покрываются; P1 выше — про стандартные camelCase-имена паролей/секретов/ключей, а не произвольные.
