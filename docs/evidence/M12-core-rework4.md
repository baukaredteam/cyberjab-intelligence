# M12 H-03 REWORK round 4 — общий матчер чувствительных пар + Bearer-JSON false positive

- **База реворка:** `m12-03-core @ 5f3eaad5e82cff62fd3653403cedadbd66dd2840` (история не переписана).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **`main` / `m12-integration`:** не тронуты (`main = f0d87f3`, `m12-integration = f58331e`), merge не выполнялся.
- **Вход:** `docs/evidence/M12-core-rework3-verify.md` (Verifier round 4 BLOCKED: P1 camelCase-ключи с
  префиксом; P2 ложный 422 `"Bearer"` в JSON; P3 advisory).
- **Файлы Verifier** (`backend/tests/probes/m12_core_verify_probe.py`, `M12-core-rework3-verify.md`)
  не изменялись.

## Изменённые файлы

- `backend/app/modules/copilot/redaction.py` — общий матчер пар «чувствительный идентификатор → значение»,
  Bearer-JSON фикс, пропуск legacy-хелперов для литеральных `null`/пустых значений.
- `backend/tests/test_m12_core.py` — регресс-тесты (277 → 332 теста).
- `docs/evidence/M12-core-rework4.md` — этот файл.

## Как устроен общий матчер (`redaction.py`)

1. **`_identifier_words(raw)`** — режет идентификатор на слова: по не-алфанумерике (snake/kebab/пробелы)
   и по camelCase/PascalCase-границам (`dbPassword` → `db password`, `oauthClientSecret` →
   `oauth client secret`, `myAccessToken` → `my access token`); кириллические слова — целиком в casefold.
2. **`_is_sensitive_identifier(raw)`** — один источник для bare и quoted вариантов:
   - RU: слово точно равно `пароль/пароля/…`, `токен/…`, `секрет/…`, `ключ/…` (регулярка с падежными
     окончаниями; `ключевой` не матчится);
   - исключения-продолжения (не секрет): `type`, `policy`, `budget`, `count`, `length`, `expiry`,
     `expires`, `expiration`, `rotation`, `field(s)`, `enabled`, `required`, `name(s)`, `limit(s)`,
     `ttl`, `age`, `size`, `timeout`, `header`, `format`, `scheme`, `mode`, `algorithm`, `hint(s)`,
     `strength`, `rule(s)`, `regex`, `pattern`, `list(s)`, `less`, `max`, `min` — поэтому benign
     `tokenType`, `token_type`, `tokenCount`, `maxTokens`, `tokenBudget`, `passwordField`,
     `accessTokenType`, `authScheme`, `expiresIn` не считаются секретом;
   - сильный суффикс (последнее слово/склеенный идентификатор): `password`, `passwd`, `pwd`,
     `secret`, `token`, `credential(s)`, `auth`, `authorization`, `bearer`, `cookie` — покрывает
     `dbPassword`, `userPassword`, `adminPassword`, `jwtSecret`, `webhookSecret`, `appSecret`,
     `consumerSecret`, `oauthClientSecret`, `myAccessToken`, `accessToken`, `refreshToken`,
     `clientSecret`, `secretKey`, `dbpassword` и т.п.;
   - `key` — только составные: `stem` перед `key` заканчивается на один из префиксов
     `api|access|secret|private|public|signing|encryption|master|session|client|service|account|
     storage|webhook|ssh|gpg|jwt|hmac|oauth` → `signingKey`, `encryptionKey`, `apiKey`, `privateKey`,
     `secretKey`, `sessionKey`, `oauthKey`; при этом `monkey: banana` — benign;
   - содержит сегмент `password|passwd|pwd|secret|credential(s)` (кроме исключений выше) —
     `secretValue`, `passwordHash` и т.п.
3. **`_key_before(text, sep_index)`** — для каждого `:`/`=` берёт идентификатор слева: обёрнутый
   в `"…"`, `'…'`, `“…”`, `«…»`, `„…“`, `[…]`, `‘…’`, `‹…›` (внутренние пробелы trim) или bare-токен
   до 100 символов из букв/цифр/`_ - .`/пробел/таб. Один и тот же `_is_sensitive_identifier` для обоих.
4. **`_value_looks_secret(text, index)`** — справа от разделителя: пропуск пробелов/переводов строк;
   значение в кавычках/ёлочках/лапках/скобках любой длины (включая переводы строк) либо unquoted-токен
   до пробела/`,;}]`)`/кавычки; пустое/пробельное значение и литералы `null|none|true|false`
   (case-insensitive) — НЕ секрет.
5. **Экранирование:** `_variants` дополнительно проверяет копию с `\"`→`"` и `\'`→`'`
   (`{\"dbPassword\": \"hunter2\"}`, `\"password\":\"hunter2\"`).
6. **Literal-null P3:** `_without_literal_values` удаляет значения-литералы (`null|none|true|false`)
   и пустые кавычки перед legacy-проверками `contains_secret_material`/`_mask_text`, поэтому
   `apiKey = null`, `api_key = null`, `password = null`, `token = null`, `password = ""` больше не 422
   (для известных field_onboarding ключей маскируются в `***` — без отказа; `contains_secret` = False).
   Регулярка ограничена (ключ ≤80) и имеет быстрый pre-check — без O(n²) на длинных строках.
7. **P2 Bearer-JSON:** `_BEARER_CANDIDATE` требует после `\bbearer\b` либо разделитель, либо
   пробел (`(?:\s*[:=]\s*|\s+)`), поэтому закрывающая кавычка `"Bearer"` в JSON не начинает матч;
   quoted-значение после Bearer считается токеном только при наличии хотя бы одного алфанумерического
   символа внутри. `{"tokenType": "Bearer", "expiresIn": 3600}`, `{"token_type": "Bearer", "expires_in": 3600}`,
   `{"scheme": "Bearer", "format": "JWT"}`, `{"authScheme": "Bearer", "header": "Authorization"}` — OK;
   `Bearer "abc123"`, `Bearer «…»`, `Bearer '…'`, `bearer abc123`, `Bearer eyJ…`, `Authorization: Bearer …`
   — по-прежнему 422; `bearer\nabc123` — 422.

## TDD RED → GREEN (фактические exit codes)

- **RED** (тесты добавлены, `redaction.py` не исправлен):
  `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 1**:
  `27 failed, 304 passed, 1 warning in 3.04s` (15 camelCase/prefix-пар + `\"dbPassword\"` + benign
  Bearer-JSON (4), literal-null (6)).
- **GREEN:**
  - `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 0**:
    `332 passed, 1 warning in 0.85s` (warning — внешний `StarletteDeprecationWarning`).
  - `uv run --directory backend python tests/probes/m12_core_verify_probe.py` → **exit 0**:
    `TOTAL CHECKS=1195 FAILURES=0`, `ALL PROBES PASSED`.

## Проверки (фактические exit codes)

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `332 passed, 1 warning in 0.85s` |
| G2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` не FAIL |
| G3 | `uv run --directory backend python <m12-03-rw4-mini.py>` (свой мини-скрипт, все 3 kind) | **0** | `MINI CHECKS=430 FAILURES=0` (P1-примеры → 422, benign → OK без изменений, P2-JSON → OK, literal-null → без 422) |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G7 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| G8 | `git diff --exit-code f58331e..HEAD -- <замороженные: field_onboarding.py, importing.py, hunting/review_service.py, modules/agents, modules/harness, 0047_copilot_schema.py>` | **0** | пустой diff |
| G9 | `git diff --exit-code 5f3eaad -- backend/tests/probes/m12_core_verify_probe.py docs/evidence/M12-core-rework3-verify.md` | **0** | файлы Verifier не изменялись |
| G10 | `DENYLIST_TERMS=<синтетический canary> node scripts/denylist-scan.mjs --require-all backend/app/modules/copilot backend/tests/test_m12_core.py` | **0** | `DENYLIST PASS: 0 hits; 1 term(s) across 10 text file(s).` |

Производительность `contains_secret` на 8k-входах (локально): `bearer `×1140 — 4.5 мс;
`api`+8000 пробелов — 4.9 мс; `"`×8000 — 4.6 мс; `a=b;`×2000 — 40.9 мс; `ab:cd `×1300 — 33.3 мс;
`a`×8000 — 1.7 мс; `password=null;`×500 — 11.7 мс; `\"password\"`-повторы — 0.1 мс. Квадратичной
деградации нет.

## Остаточные риски

- `Bearer OAuth2` (цифра в значении) по-прежнему 422 — принятый компромисс с обязательным `bearer abc123`.
- Короткие чисто строчные токены после `Bearer` (`bearer abcdef`) не ловятся; `bearer token`/
  `bearer authentication` benign.
- Двойное экранирование `\\\"password\\\"` не нормализуется (только `\"`/`\'`); формы без `:`/`=`
  (`password -> hunter2`, `password is hunter2`) вне пар по дизайну H-01 §5.4.
- Эвристика `_NON_SENSITIVE_SUFFIXES`/`_KEY_PREFIXES` — закрытые списки: нестандартные имена
  (`mything = secret`) не ловятся; новый префикс `*key` вне списка не считается ключом (кроме
  суффиксов `*Password/*Secret/*Token`, которые ловятся всегда).
- `available_actions(..., is_owner=True)` не менялся (совместимость с неизменяемой пробой Verifier);
  H-04/H-05 обязаны передавать `is_owner` явно.
- `OBSERVATION duplicate ordering` (`agents.py:66-67`) — не FAIL, вне этого реворка.
- `scripts/test.ps1 -DbTests -E2E`, remote CI, CLEAN/Verifier/Reviewer — вне этого реворка.
