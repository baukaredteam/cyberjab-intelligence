# M12 H-03 REWORK round 5 — нормализация слов (мн.ч./цифры), whole-word суффиксы, benign-исключения, экранированные разделители

- **База реворка:** `m12-03-core @ 1a9189c23904dc97bccb656eb063160bda05ef43` (история не переписана).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **`main` / `m12-integration`:** не тронуты (`main = f0d87f3`, `m12-integration = f58331e`), merge не выполнялся.
- **Вход:** `docs/evidence/M12-H-03-rereview.md` (Reviewer BLOCK: P1-2 мн.ч./цифровые суффиксы; P2-1
  экранированные разделители; P2-2 ложные 422).
- **Файлы Reviewer/Verifier** (`m12_core_verify_probe.py`, `M12-H-03-rereview.md`, `M12-H-03-review.md`)
  не изменялись (`git diff --exit-code 1a9189c -- ...` → **0**).

## Изменённые файлы

- `backend/app/modules/copilot/redaction.py` — нормализация слов, whole-word сильные суффиксы,
  benign-исключения, экранированные разделители.
- `backend/tests/test_m12_core.py` — регресс-тесты (332 → 386 тестов).
- `docs/evidence/M12-core-rework5.md` — этот файл.

## Что изменено в `redaction.py`

1. **Нормализация слов (`_normalize_word` + `_normalized_words`):**
   - срез хвостовых цифр: `password1`→`password`, `Password1`→`password`, `dbPassword1`→`db password`,
     `token1`→`token`, `secret1`→`secret`, `apiKey1`→`api key`, `accessToken1`→`access token`,
     `clientSecret1`→`client secret`;
   - простые мн.ч.: `ies→y`, `es→∅`, `s→∅` (кандидаты проверяются по словарю терминов):
     `passwords`→`password`, `tokens`→`token`, `secrets`→`secret`, `apiKeys`→`api key`,
     `accessTokens`→`access token`, `refreshTokens`→`refresh token`, `clientSecrets`→`client secret`,
     `signingKeys`→`signing key`, `encryptionKeys`→`encryption key`, `jwtSecrets`→`jwt secret`,
     `webhookSecrets`→`webhook secret`, `privateKeys`→`private key`, `passwds`→`passwd`, `pwds`→`pwd`,
     `credentials`→`credential`, `keys`→`key`;
   - camelCase/PascalCase разбивается на слова (`dbPassword` → `db password`), `OAuth`/`OAuth2`
     сохраняются как `oauth` (не распадаются на `o`+`auth`); glued-слова (`apikey`, `accesskey`,
     `secretkey`, `clientsecret`, `accesstoken`, …) разворачиваются в пару слов.
2. **Whole-word сильные суффиксы (`_is_sensitive_words`):**
   - сильное слово матчится только целым нормализованным словом последнего сегмента/токена:
     `password`, `passwd`, `pwd`, `secret`, `token`, `credential`, `auth`, `authorization`, `bearer`,
     `cookie`; убран `compact.endswith` → `oauth: google`, `OAuth: Authorization Code`,
     `authentication: required` больше не 422;
   - `key` — только составной (`key` последний и предыдущее слово из `_KEY_PREFIXES`); `public` убран
     из префиксов (`publicKey` benign), добавлены `auth`, `app`, `decryption`;
   - счётные префиксы `max|min|total|count|num|number` перед последним словом → benign
     (`maxToken`, `maxTokens`, `numberOfTokens`), `tokenCount`/`apiKeyCount` — через
     `_NON_SENSITIVE_SUFFIXES` (`count`);
   - суффиксы-продолжения пополнены метаданными `at`, `expiresat`, `changedat`, `updatedat`,
     `createdat`, а также `headers`, `algo`, `hint`, `list(s)` → `tokenExpiresAt`, `secretExpiresAt`,
     `passwordExpiresAt`, `passwordChangedAt`, `passwordPolicy`, `passwordField`, `passwordLength`,
     `tokenBudget`, `tokenType`, `accessTokenType`, `apiKeyHeader`, `apiKeyRotation` — benign;
   - `contains`-правило для `password|passwd|pwd|secret|credential` сужено: срабатывает только если
     после секретного слова идут лишь допустимые последователи (`hash/value(s)/digest/text/data/
     id(s)/raw/plain/content`), иначе benign → `secretSanta: Bob` benign, `passwordHash`/`secretValue`
     по-прежнему секрет.
3. **RU-пары (`_RU_SENSITIVE` + `_ru_value_looks_secret`):**
   - RU-слово по-прежнему целое (`пароль/пароля/…`, `токен/…`, `секрет/…`, `ключ/…`, добавлены
     `паролей`, `ключей`); для RU-ключа unquoted-значение считается секретом, если оно в кавычках,
     содержит цифру/символ, ASCII-алфавитно-цифровое (`abc`, `abcdef`, `hunter2`) или входит в
     RU-словарь секретных значений (`секрет`, `пароль`, `токен`, `ключ`).
     Поэтому `ключ: значение`, `Пароль: обязателен`, `пароль: забыли` — benign, а `ключ: abc`,
     `пароль: hunter2`, `пароль = секрет`, `ТОКЕН: abc`, `{"пароль": "секрет"}` — 422 (проба
     Verifier с `ключ: abc` проходит).
4. **Экранированные разделители (`_variants`, P2-1):**
   - проверочная копия снимает `\"`→`"`, `\'`→`'`, `\=`→`=`, `\:`→`:` и `\` перед пробелом
     (`re.sub(r"\\(?=\s)", "", ...)`): `password\=hunter2`, `password\: hunter2`, `password\=\"hunter2\"`,
     `password\ =\ hunter2`, `apiKey\=abc123`, `dbPassword\:hunter2` → 422.

## TDD RED → GREEN (фактические exit codes)

- **RED** (новые тесты добавлены; для прогона временно возвращён `redaction.py` из `1a9189c`):
  `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 1**:
  `43 failed, 343 passed, 1 warning in 4.08s` (мн.ч./цифровые суффиксы, экранированные разделители,
  benign `oauth:`/`maxToken`/`publicKey`/`secretSanta`/`*At`/`ключ: значение`/`Пароль: обязателен`).
- **GREEN:**
  - `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 0**:
    `386 passed, 1 warning in 0.89s` (warning — внешний `StarletteDeprecationWarning`).
  - `uv run --directory backend python tests/probes/m12_core_verify_probe.py` → **exit 0**:
    `TOTAL CHECKS=1195 FAILURES=0`, `ALL PROBES PASSED`.

## Проверки (фактические exit codes)

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `386 passed, 1 warning in 0.89s` |
| G2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED` |
| G3 | `uv run --directory backend python <m12-03-rw5-mini.py>` (свой мини-скрипт, все 3 kind) | **0** | `MINI CHECKS=251 FAILURES=0`: 26 P1-2 форм + 6 P2-1 + 13 регресс-секретов → 422; benign (Reviewer-список + прежние) → `output == input` во всех 3 kind; literal-null → без 422; перф ≤ 25 мс |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G7 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| G8 | `git diff --exit-code f58331e..HEAD -- <замороженные: field_onboarding.py, importing.py, hunting/review_service.py, modules/agents, modules/harness, 0047_copilot_schema.py>` | **0** | пустой diff |
| G9 | `git diff --exit-code 1a9189c -- backend/tests/probes/m12_core_verify_probe.py docs/evidence/M12-H-03-rereview.md docs/evidence/M12-H-03-review.md` | **0** | файлы Reviewer/Verifier не изменялись |
| G10 | `DENYLIST_TERMS=<синтетический canary> node scripts/denylist-scan.mjs --require-all backend/app/modules/copilot backend/tests/test_m12_core.py` | **0** | `DENYLIST PASS: 0 hits; 1 term(s) across 10 text file(s).` |

Перф `contains_secret` на 8k-входах (мини-скрипт): `bearer `×1140 — 4.5 мс; `api`+пробелы — 4.6 мс;
`"`×8000 — 4.8 мс; `a=b;`×2000 — 24.6 мс; `ab:cd `×1300 — 24.6 мс; `a`×8000 — 1.7 мс;
`password=null;`×500 — 7.6 мс; `{"maxToken": 50},`×500 — 12.1 мс. Все ≤ ~25 мс (лимит брифа ~50 мс).

## Benign-статус (все 3 kind, `output == input`)

`oauth: google`, `OAuth: Authorization Code`, `{"maxToken": 50}`, `{"publicKey": "ssh-rsa AAAA"}`,
`{"publicKeyFingerprint": …}`, `{"secretSanta": "Bob"}`, `{"secretExpiresAt": …}`,
`{"passwordExpiresAt": …}`, `{"passwordChangedAt": …}`, `{"tokenExpiresAt": …}`, `secretExpiresAt`,
`passwordExpiresAt`, `tokenExpiresAt`, `tokenCount`, `apiKeyCount`, `{"passwordPolicy": "strict"}`,
`{"passwordLength": 12}`, `{"apiKeyHeader": "X-API-Key"}`, `authentication: required`,
`ключ: значение`, `Пароль: обязателен`, `пароль: забыли`, а также прежние `password policy`,
`token budget`, `{"accessToken": null}`, `{"tokenType": "Bearer", "expiresIn": 3600}`,
`{"token_type": "Bearer", "expires_in": 3600}`, `{"scheme": "Bearer", "format": "JWT"}`, `секрет фирмы`,
`ключ доступа выдан`, `access token rotation`, `monkey: banana`, `«ключевой момент: важен»` — OK.
`apiKey = null`, `api_key = null`, `password = null`, `token = null`, `password = ""`,
`{"password": ""}`, `{"apiKey": null}` — без 422 (`contains_secret == False`; известные
field_onboarding-ключи маскируются в `***`).

## Остаточные риски

- `Bearer OAuth2` (цифра в значении) по-прежнему 422 — принятый компромисс с обязательным `bearer abc123`.
- `authorization: required` остаётся 422 (`authorization` — сильный ключ; нужен для probe-кейсов
  `authorization: Bearer …`); `Note: token: budget` и прочие английские `token: <слово>` — 422
  (английское значение-слово не фильтруется, чтобы сохранить `passwd=x`/`pwd=x`/`token: abcdef`).
- Синонимы/обфускации вне согласованного набора H-01 §5.4: `passphrase`, `salt`, `pw`, `dbPass`,
  `tokenValue`, `accessKeyId`, `password -> …`, полноширинные `：`/`＝`, zero-width, markdown-обёртки —
  не ловятся (P3 advisory прошлых раундов).
- `screen_content('{"password": "***"}')` → 422 (повторный прогон уже замаскированного текста не
  поддерживается; H-04 не должен повторно вызывать `screen_content`).
- `available_actions(..., is_owner=True)` default не менялся (совместимость с неизменяемой пробой
  Verifier); H-04/H-05 обязаны передавать `is_owner` явно.
- `OBSERVATION duplicate ordering` (`agents.py`) — не FAIL, вне реворка.
- `scripts/test.ps1 -DbTests -E2E`, remote CI, CLEAN/Verifier/Reviewer — вне этого реворка.
