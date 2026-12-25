# M12 H-03 — RE-VERIFY (round 6) после rework5: нормализация слов, whole-word суффиксы, экранированные разделители

- **Вердикт:** **BLOCKED** — P0 = 0, **P1 = 1** (регрессия rework5: all-lowercase «склеенные» ключи
  `dbpassword=hunter2`, `{"dbpassword": "hunter2"}`, `jwtsecret=…`, `appsecret=…`, `userpassword=…`,
  `mytoken=…` и др. снова проходят `screen_content` сырыми во всех 3 kind), P2 = 1 (ложный 422 на
  `{"tokens": 5}` / `prompt_tokens`/`completion_tokens`), P3 = 3 advisory. P1-2 (все 26 форм), P2-1
  (экранированные разделители), benign-список Reviewer и RU-пары подтверждены закрытыми; гейты зелёные.
- **База проверки:** `m12-03-core @ e4fcb9015f3d804a878e7397bf504259a17c8395` (= `origin/m12-03-core`);
  дельта rework5 `1a9189c..e4fcb90` (`00b0545` fix+tests, `e4fcb90` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`,
  `m12-integration = origin/m12-integration = f58331e` — не тронуты; merge не выполнялся.
  Файлы Reviewer/Verifier (`tests/probes/m12_core_verify_probe.py`, `M12-H-03-rereview.md`,
  `M12-H-03-review.md`, `M12-core-rework4-verify.md`) не изменены
  (`git diff --exit-code 1a9189c..HEAD -- <4 файла>` → **0**). В этом коммите — только
  `docs/evidence/M12-core-rework5-verify.md`; код не правился.

## Независимые команды и фактические exit codes

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Вывод |
| --- | --- | --- | --- |
| V1 | `python tests/probes/m12_core_verify_probe.py` (моя проба, без правок) | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` осталась (не FAIL) |
| V2 | `pytest -q tests/test_m12_core.py` | **0** | `386 passed, 1 warning in 0.99s` (внешний `StarletteDeprecationWarning`) |
| V3 | `ruff check .` | **0** | `All checks passed!` |
| V4 | `mypy app` | **0** | `Success: no issues found in 202 source files` |
| V5 | `lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (202 files, 753 deps) |
| V6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| V7 | `rg -n 'integrations' backend/app/modules/copilot` | **0** | только `policy.py:19 ... cloud_model_config import kill_switch_enabled` |
| V8 | `git diff --exit-code f58331e..HEAD -- <замороженные: 0043–0047, cloud_model_adapter.py, vault_writer.py, relevance/engine.py, modules/{agents,hunting,harness}, customers/{field_onboarding,importing}.py, analyst_api/{onboarding,harness,hunt,hunt_generation,hunting}_routes.py, SessionsPage.tsx, client.ts, core, openapi.json, generated.ts>` | **0** | пустой diff |
| V9 | `git diff --name-only 1a9189c..HEAD` | **0** | только `redaction.py`, `test_m12_core.py`, `evidence/M12-core-rework5.md` |
| V10 | Внешний скрипт round 4 (`m12_rework3_verify_extra.py`, без изменений; 3 kind) | **1** | `ROUND4 CHECKS=512 FAILURES=3` — только `apiKey = null` → `apiKey=***` (не 422, маскировка; скрипт ждал `out == text`); 58×3 секретных форм → 422, P2/P3-проверки PASS |
| V11 | Внешний скрипт round 5 (`m12_rework5_verify_extra.py`, без изменений; 3 kind) | **1** | `ROUND5 CHECKS=627 FAILURES=3` — только `{"tokens": 5}` теперь 422 (новый ложный 422, см. P2); 87×3 секретов → 422, 112 benign — прочие PASS |
| V12 | Новый внешний скрипт round 6 (`m12_rework6_verify_extra.py`, вне репозитория; 3 kind) | **0** | `ROUND6 CHECKS=735 FAILURES=0`: 102 секретные формы × 3 → 422; 14 RU-пар × 3 → 422; 129 benign × 3 → приняты и не изменены (`out == text`) |
| V13 | Целевой P1-пробник (24 all-lowercase glued формы × 3 kind) | **0** (скрипт отработал) | все 24 → `PASSED_RAW × 3` (см. P1) |

## Подтверждено закрытым

- **P1-2 (мн.ч./цифровые суффиксы) — закрыт** (`redaction.py:215-245`): во всех 3 kind → 422
  `COPILOT_SECRET_REJECTED`: `{"passwords": "hunter2"}`, `{"tokens": "abc123def456"}`,
  `{"secrets": "abc123def456"}`, `{"apiKeys": ["abc123def456"]}`, `{"accessTokens": …}`,
  `{"refreshTokens": …}`, `{"clientSecrets": …}`, `{"signingKeys": …}`, `{"encryptionKeys": …}`,
  `{"jwtSecrets": …}`, `{"webhookSecrets": …}`, `{"privateKeys": …}`, `{"password1": …}`,
  `password1=hunter2`, `{"Password1": "Hunter2!"}`, `{"dbPassword1": …}`, `{"token1": …}`,
  `{"secret1": …}`, `{"apiKey1": …}`, `{"passwds": …}`, `{"pwds": …}`,
  `{"accessTokens1": …}`, `{"refreshTokens2": …}`, `{"clientSecrets3": …}`, `{"signingKeys1": …}`,
  `{"encryptionKeys2": …}`, `{"passwords": ["abc123def456"]}`, `{"tokens": ["abc123def456"]}`,
  плюс свои: `apiKeys=[abc123def456]`, `accessTokens: …`, `{"oauthClientSecrets": …}`,
  `{"clientSecret2": …}`, `passwords: hunter2`, `credentials=abc123def456`,
  `{"credentials": ["abc123def456"]}`, `tokens=abc123def456`, `{"secrets2": …}`,
  `{"api_keys": [...]}`, `{"access_tokens": …}`, `{"refresh_tokens": …}`, `{"client_secrets": …}`,
  `{"signing_keys": …}`, `{"encryption_keys": …}`, `{"jwt_secrets": …}`, `{"webhook_secrets": …}`,
  `{"private_keys": …}`, `Passwords = hunter2`, `PASSWORDS: hunter2`, `{"password12": …}`,
  `{"token99": …}`, `{"secret007": …}`, `{"apiKey10": …}`, `{"dbPassword42": …}`,
  `apiKeys = ['x', 'y']`, `tokens: ['x']`, `passwd2`, `token2`, `totallySecret`.
- **P2-1 (экранированные разделители) — закрыт** (`redaction.py:390-398`): во всех 3 kind → 422:
  `password\=hunter2`, `password\: hunter2`, `password\=\"hunter2\"`, `password\ =\ hunter2`,
  `apiKey\=abc123`, `dbPassword\:hunter2`, а также свои `token\=abc123`, `apiKey\: abc123`,
  `{"password"\:\ "hunter2"}`, `passwords\=hunter2`, `apiKeys\: abc123`, `password\=\=hunter2`,
  `dbPassword \: \ hunter2`.
- **Benign-список Reviewer — OK и `out == input` во всех 3 kind (129 фраз):** `oauth: google`,
  `OAuth: Authorization Code`, `{"maxToken": 50}`, `{"publicKey": "ssh-rsa AAAA"}`,
  `{"secretSanta": "Bob"}`, `{"secretExpiresAt": 1790000000}`, `{"passwordExpiresAt": 1790000000}`,
  `{"passwordChangedAt": 1790000000}`, `tokenExpiresAt`, `tokenCount`, `apiKeyCount`,
  `authentication: required`, `tokenType`, `tokenBudget`, `passwordPolicy`, `passwordField`,
  `accessTokenType`, `{"accessToken": null}`, `{"tokenType": "Bearer", "expiresIn": 3600}`,
  `password policy`, `token budget`, `секрет фирмы`, `ключ доступа выдан`, `ключ: значение`,
  `Пароль: обязателен`, `пароль: забыли`, а также прежние benign-контроли (112 из round 5 минус
  `{"tokens": 5}` — см. P2) и `{"tokenUsage": 5}`, `tokens used: 5`, `ключа: значение`,
  `пароль: забыт`, `пароль: не указан`.
- **RU-пары → 422 во всех 3 kind (14 форм):** `пароль: hunter2`, `пароль = секрет`, `ТОКЕН: abc`,
  `ключ: abc`, `{"пароль": "секрет"}`, `ПАРОЛЬ = секрет`, `пароли: hunter2`, `токены: abc`,
  `секреты: abc`, `ключи: abc`, `пароля: hunter2`, `ключа: abc`, `секрета: abc`, `токена: abc`.
- **Особые проверки (все подтверждены):** `screen_content('{"password": "***"}')` → 422
  `COPILOT_SECRET_REJECTED` (все 3 kind); `Bearer OAuth2` → 422; `authorization: «redacted 8 chars»` →
  422; `Bearer abcdef` → OK (benign-конфликт); `redis: PING` → OK; `postgres://user:pass@…` → маскируется
  (`postgres://user: ***`, не 422); `{"password": "***"}` — оценка в P3-1.
- **Без регрессий:** прежние core-формы (`password=hunter2`, `PASSWORD = …`, `api_key=…`, `api-key: …`,
  `api key = …`, `'password': 'hunter2'`, `sk-…`, `vault://`, `Bearer abc123`, `Bearer "abc123"`,
  `Bearer «redacted 16 chars»`, `bearer\nabc123`, `Authorization: Bearer abc123`,
  `{"accessToken": "eyJ…"}`, `{"dbPassword": "hunter2"}`, `{"jwtSecret": …}`, `{"appSecret": …}`,
  `{"signingKey": …}`, `oauthClientSecret=…`, `myAccessToken=…`, `servicePassword=…`,
  `jwtSecretKey=…`, `hmacKey=…`, `{\"dbPassword\": \"hunter2\"}`) → 422; literal-null/empty
  (`apiKey = null`, `password = null`, `{"apiKey": null}` и т.п.) — без 422; `available_actions(...,
  is_owner=True)`, P2/P3-контрактные проверки round 4 — PASS (V10).

## Issues

### P1 (BLOCKER) — регрессия: all-lowercase «склеенные» ключи снова проходят сырыми

**Файлы/строки:** `backend/app/modules/copilot/redaction.py:155-173` (`_GLUED_WORDS` — только 17
захардкоженных склеенных имён: `apikey`, `accesskey`, `secretkey`, `privatekey`, `signingkey`,
`encryptionkey`, `decryptionkey`, `sessionkey`, `authkey`, `appkey`, `clientsecret`, `accesstoken`,
`refreshtoken`, `authtoken`, `idtoken`, `bearertoken`, `webhooksecret`), `:198-212`
(`_identifier_words` режет только по не-алфанумерике и camelCase/PascalCase-границам; слово
`dbpassword` остаётся одним токеном), `:215-231` (`_normalize_word` нормализует слово целиком),
`:248-266` (`_is_sensitive_words` проверяет только точное членство `last in _STRONG_SUFFIXES`).
В rework4 (`5771ae3`) проверка была `compact.endswith(suffix)` по `_STRONG_SUFFIXES`, поэтому
`dbpassword=hunter2` / `jwtsecret=…` / `mytoken=…` отклонялись; после перехода на whole-word
(`00b0545`) они перестали ловиться — регрессия.

**Точное воспроизведение (все 3 kind: `user`/`assistant`/`suggestion` → `PASSED_RAW`, без 422):**

```text
'{"dbpassword": "hunter2"}'         -> PASSED_RAW × 3
'dbpassword=hunter2'                -> PASSED_RAW × 3
'{"userpassword": "hunter2"}'       -> PASSED_RAW × 3
'{"adminpassword": "hunter2"}'      -> PASSED_RAW × 3
'{"servicepassword": "hunter2"}'    -> PASSED_RAW × 3
'{"rootpassword": "hunter2"}'       -> PASSED_RAW × 3
'{"mypassword": "hunter2"}' / 'mypassword=hunter2' -> PASSED_RAW × 3
'{"jwtsecret": "s3cr3tvalue"}' / 'jwtsecret=abc123def456' -> PASSED_RAW × 3
'{"appsecret": "abc123def456"}' / 'appsecret=abc123def456' -> PASSED_RAW × 3
'{"consumersecret": "abc123def456"}' -> PASSED_RAW × 3
'{"signingsecret": "abc123def456"}'  -> PASSED_RAW × 3
'{"mytoken": "abc123def456"}' / 'mytoken=abc123def456' -> PASSED_RAW × 3
'{"mysecret": "abc123def456"}'       -> PASSED_RAW × 3
'{"oauthclientsecret": "abc123def456"}' -> PASSED_RAW × 3
'{"myaccesstoken": "abc123def456"}'  -> PASSED_RAW × 3
'{"dbpass": "hunter2"}' / 'dbpass=hunter2' -> PASSED_RAW × 3
'{"jwtsecrets": "abc123def456"}'     -> PASSED_RAW × 3
```

(для контракта: `{"dbPassword": "hunter2"}`, `clientsecret=…`, `accesstoken=…`, `{"apiKeys": [...]}` →
422; `{"dbpassword": …}` — нет). Это стандартные all-lowercase ключи из `.properties`/env-конфигов,
логов и сниппетов (`dbpassword=…`, `jwtsecret=…`, `appsecret=…`, `userpassword=…`, `mytoken=…`), т.е.
конкретные реалистичные пары ключ→значение; секрет сохраняется сырым в `copilot.messages.content` /
`suggestions.body` (нарушение §0.7 / OQ-06 / H-01 §5.4 «пары пароль/токен/ключ»). Benign-конфликта нет:
`oauth: google`, `OAuth: Authorization Code`, `{"maxToken": 50}`, `{"publicKey": …}`,
`{"secretSanta": …}`, `tokenCount`, `apiKeyCount` должны остаться OK. **Не чинил — зона Engineer.**
Направление фикса: после нормализации дополнительно считать секретом слово, оканчивающееся на
сильный суффикс `password|passwd|pwd|secret|token|credential|cookie|bearer` при наличии непустого
префикса длиной ≥2 (исключая `oauth`/`authorization`/`authentication` и benign-продолжения),
и/или расширить `_GLUED_WORDS`/сегментацию строчных склеенных слов; регресс-тесты на
`dbpassword`, `jwtsecret`, `appsecret`, `userpassword`, `mytoken`, `myaccesstoken`, `jwtsecrets`.

### P2 (advisory, не блокер) — новый ложный 422 на `{"tokens": 5}` / счётчики токенов

`{"tokens": 5}`, `tokens: 5`, `{"prompt_tokens": 5, "completion_tokens": 5}`,
`{"prompt_tokens": 5, "completion_tokens": 10, "total_tokens": 15}` → 422 `COPILOT_SECRET_REJECTED`
во всех 3 kind (раньше `{"tokens": 5}` проходил — V11). Причина: `tokens` нормализуется в `token`
(`redaction.py:215-231`) и становится strong-суффиксом (`:256-257`), а числовое значение `5`
считается непустым секретом; контекст счётчика (`prompt_tokens`/`completion_tokens`/`tokens: 5`)
не распознаётся (в `_COUNT_PREFIXES` нет `prompt`/`completion`/`input`/`output`/`usage`). Не блокер:
реальные benign-контроли брифа проходят; но для аналитики/LLM-usage JSON стоит добавить
счётные контексты или не считать чисто числовое значение секретом для `*tokens`.

### P3 (advisory, не блокеры)

1. **`screen_content('{"password": "***"}')` → 422** (`redaction.py:309-314,354-361,401-414`):
   уже замаскированный текст с секретным ключом повторно отклоняется. Оценка: **не блокер** —
   `screen_content` — write-time гейт для сырого пользовательского/ассистентского контента; сырое
   сообщение с секретом не сохраняется (422), поэтому его маскированная версия в БД не попадает, а
   PII-маскированный текст без секретных ключей идемпотентен (проверено пробой). H-04/H-05 обязаны
   вызывать `screen_content` один раз на входе и не экранировать повторно уже сохранённый контент;
   опционально можно считать `***` литералом-плейсхолдером.
2. **Остаточные имена-синонимы вне согласованного набора:** проходят сырыми `{"dbPass": …}`,
   `{"tokenValue": …}`, `{"apiKeyValue": …}`, `{"accessTokenValue": …}`, `{"wrappingKey": …}`,
   `{"dataKey": …}`, `{"kmsKey": …}`, `{"passphrase": …}`, `{"pass": …}`, `{"salt": …}`,
   `{"pepper": …}`, `{"accessKeyId": "AKIA…"}`, `{"pw": …}`, `’password’: ’hunter2’`,
   `password -> hunter2`, `password is hunter2` (по дизайну H-01 §5.4; `decryptionKey`, `passwd2`,
   `token2`, `totallySecret` теперь ловятся). `authorization: required` по-прежнему 422; `Bearer OAuth2`
   → 422, короткие `Bearer abcdef` проходят; `available_actions(..., is_owner=True)` default не менялся
   (H-04/H-05 — явный серверный `is_owner`); `OBSERVATION duplicate ordering` без изменений.

## Что не проверялось

- Реальный Postgres/definer-проекции, HTTP/OpenAPI/generated.ts, UI, purge CLI, полный гейт
  `scripts/test.ps1 -DbTests -E2E`, remote CI — вне среза H-03/rework5.
- Сеть — только socket-spy + AST-скан (без реального внешнего трафика).
- Произвольные имена полей вне эвристик — по дизайну H-01 §5.4 не гарантируются; P1 выше — про
  стандартные all-lowercase склеенные ключи `*password/*secret/*token`, которые ловились в rework4.
