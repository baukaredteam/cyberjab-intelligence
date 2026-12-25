# M12 H-03 — RE-VERIFY (round 5) после rework4: общий матчер ключей + Bearer-JSON

- **Вердикт:** **READY** — P0 = 0, P1 = 0, P2 = 1 advisory (ложные 422 на часть benign-фраз
  из-за общего матчера), P3 = 3 advisory. Все формы из round-4 P1 и очевидные варианты с
  префиксами/суффиксами → 422 во всех 3 kind; benign-контроли из брифа → OK; Bearer-JSON false
  positive исправлен; literal-null больше не 422; гейты зелёные.
- **База проверки:** `m12-03-core @ 5771ae3a4270525260f9e441837cfdcda8047dd9` (= `origin/m12-03-core`);
  дельта rework4 `5f3eaad..5771ae3` (`6c52037` fix+tests, `5771ae3` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`,
  `m12-integration = origin/m12-integration = f58331e` — не тронуты; merge не выполнялся.
  Файлы Verifier/Reviewer (`tests/probes/m12_core_verify_probe.py`, `M12-core-*.md`,
  `M12-H-03-review.md`) не изменены (`git diff --exit-code 5f3eaad..HEAD -- <4 файла>` → **0**).
  В этом коммите — только `docs/evidence/M12-core-rework4-verify.md`; код не правился.

## Независимые команды и фактические exit codes

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Вывод |
| --- | --- | --- | --- |
| V1 | `python tests/probes/m12_core_verify_probe.py` (моя проба, без правок) | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` осталась (не FAIL) |
| V2 | `pytest -q tests/test_m12_core.py` | **0** | `332 passed, 1 warning in 0.88s` (внешний `StarletteDeprecationWarning`) |
| V3 | `ruff check .` | **0** | `All checks passed!` |
| V4 | `mypy app` | **0** | `Success: no issues found in 202 source files` |
| V5 | `lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (202 files, 753 deps) |
| V6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| V7 | `rg -n 'integrations' backend/app/modules/copilot` | **0** | только `policy.py:19 ... cloud_model_config import kill_switch_enabled` |
| V8 | `git diff --exit-code f58331e..HEAD -- <замороженные: 0043–0047, cloud_model_adapter.py, vault_writer.py, relevance/engine.py, modules/{agents,hunting,harness}, customers/{field_onboarding,importing}.py, analyst_api/{onboarding,harness,hunt,hunt_generation,hunting}_routes.py, SessionsPage.tsx, client.ts, core, openapi.json, generated.ts>` | **0** | пустой diff |
| V9 | `git diff --name-only 5f3eaad..HEAD` | **0** | только `redaction.py`, `test_m12_core.py`, `evidence/M12-core-rework4.md` |
| V10 | Внешний скрипт round 4 (`m12_rework3_verify_extra.py`, без изменений; все 3 kind) | **1** | `ROUND4 CHECKS=512 FAILURES=3` — единственное отличие: `apiKey = null` теперь не 422, а маскируется в `apiKey=***` (скрипт ожидал `out == text`); все 58×3 секретных форм → 422, P2/P3-проверки PASS |
| V11 | Новый внешний скрипт round 5 (`m12_rework5_verify_extra.py`, вне репозитория; все 3 kind) | **0** | `ROUND5 CHECKS=627 FAILURES=0`: 87 секретных форм × 3 → 422 `COPILOT_SECRET_REJECTED`; 112 benign × 3 → приняты без изменений; 10 literal-null/empty × 3 → без 422 (часть замаскирована, см. P3) |

## Подтверждено закрытым

- **P1 round 4 (camelCase-ключи с префиксом) — закрыт** (`redaction.py:154-236`): все 15 форм из
  `M12-core-rework3-verify.md` → 422 во всех 3 kind: `{"dbPassword": "hunter2"}`, `dbPassword=hunter2`,
  `{"userPassword": …}`, `{"adminPassword": …}`, `{"jwtSecret": …}`, `jwtSecret: …`,
  `{"webhookSecret": "whsec_abc123"}`, `{"appSecret": …}`, `{"consumerSecret": …}`, `{"signingKey": …}`,
  `{"encryptionKey": …}`, `oauthClientSecret=…`, `{"oauthClientSecret": …}`, `myAccessToken=…`,
  `{"myAccessToken": …}`.
- **Новые варианты с префиксами/суффиксами → 422 (все 3 kind):** `servicePassword`, `rootPassword`,
  `ldapPassword`, `smtpPassword`, `redisPassword`, `keystorePassword`, `truststorePassword`,
  `privateKeyPassword`, `dbPasswd`, `dbPwd`, `jwtSecretKey` (JSON/bare), `jwtSigningKey`, `hmacKey`,
  `masterKey`, `storageKey`, `privateKey`, `apiKey`, `apiSecret`, `sessionToken`, `idToken`,
  `refreshToken`, `accessToken`, `userRefreshToken`, `appToken`, `botToken`, `githubToken`, `slackToken`,
  `signingSecret`, `webhookSigningSecret`, `accessKeySecret`, `awsSecretAccessKey`,
  `aws_secret_access_key`, `secretAccessKey`, `x-api-key`, `X-Api-Key`, `x-auth-token`, `clientSecret`,
  `client_secret`, `Authorization: Basic …`, `Cookie: sid=…`, `passwordHash`, `secretValue`,
  `{\"dbPassword\": \"hunter2\"}`, `“dbPassword”: “hunter2”`, `«jwtSecret»: «abc123def456»`,
  `[dbPassword]: hunter2`.
- **Benign-контроли из брифа — OK без 422 и без изменений (3 kind):** `monkey: banana`,
  `{"monkey": "banana"}`, `{"tokenType": "Bearer", "expiresIn": 3600}`,
  `{"token_type": "Bearer", "expires_in": 3600}`, `{"scheme": "Bearer", "format": "JWT"}`,
  `{"authScheme": "Bearer", "header": "Authorization"}`, `{"accessToken": null}`,
  `{"refreshToken": null}`, `{"tokenBudget": 100}`, `{"passwordPolicy": "strict"}`,
  `{"passwordField": "pwd"}`, `{"maxTokens": 50}`, `ключевой момент: важен`, `секрет фирмы`,
  `ключ доступа выдан`, `password policy`, `token budget`, `access token rotation`,
  `{"expiresIn": 3600, "tokenType": "Bearer"}`,
  `{"tokenType": "Bearer", "expiresIn": 3600, "expiresAt": 1234567890}`, `{"tokenCount": 5}`,
  `{"tokenLimit": 100}`, `{"maxTokens": 4096}`, `{"apiKeyHeader": "X-API-Key"}`,
  `{"secretName": "prod/api"}`, `{"passwordLength": 12}`, `{"passwordHint": "pet"}`,
  `{"credentialType": "password"}`, `{"sortKey": "name"}`, `{"primaryKey": "id"}`,
  `{"cacheKey": "abc"}`, `{"authMode": "oauth"}`, `{"authMethod": "password"}`,
  `{"cookieName": "sid"}`, `{"cookiePolicy": "strict"}`, `{"bearerFormat": "JWT"}`,
  `{"credentialCount": 3}`, `{"passwordMinLength": 12}`, `{"sessionTimeout": 30}`,
  `{"sessionId": "abc"}`, `{"keyName": "foo"}`, `{"keyValue": "bar"}`, `{"apiKey": true/false}`,
  `{"password": null}`, `{"token": false}`, `{"accessToken": true/false}`, `{"accessToken": ""}`,
  `{"refreshToken": ""}`, `{"dbPassword": null}`, `{"access_token": null}`, `accessToken: null`,
  `refreshToken = null`, `access token expired`, `refresh token policy`, `secret key management`,
  `api key rotation policy`, `secret sauce`, `vault room`, `sk-`, `task-1234`, `парольная политика`,
  `токен обновлён`, `секрет раскрыт`, `authorization module`, `bearer of good news`, `bearer token`,
  `bearer authentication`, `Bearer OAuth`, `Bearer OpenID`, `Bearer AuthToken`, `Bearer IDToken`,
  `Bearer GraphQL`, `Bearer gRPC`, `Bearer Keycloak`, `Bearer JWT`, `Bearer $TOKEN`, `Bearer <token>`,
  `OAuth 2.0 bearer tokens`, `java script basics`, `«сессионный токен»`, `«ключ шифрования»`,
  `ключ шифрования`, `сессионный токен выдан`, `Строка 1\nСтрока 2\tконец`, `bearer\nof good news`,
  `Покажи статус run`, `Note: status: OPEN`, `{"status": "OPEN"}`, `{"relevance": "MATCH"}`,
  `{"runId": "abc"}`, `{"customerId": "abc"}`, `тип: отчет`, `статус: открыт`, `ключевой: да`,
  `Access token expired`, `Refresh token policy`, `Secret sauce`, `Cookie recipes`,
  `Authorization required`, `Правило: relevance = MATCH` (итого 112 фраз × 3 kind).
- **P2 из round 4 (Bearer-JSON) — исправлен** (`redaction.py:146-151,249-252`):
  `{"tokenType": "Bearer", "expiresIn": 3600}`, `{"token_type": "Bearer", "expires_in": 3600}`,
  `{"scheme": "Bearer", "format": "JWT"}`, `{"authScheme": "Bearer", "header": "Authorization"}`,
  `{"expiresIn": 3600, "tokenType": "Bearer"}` → OK без 422 и без изменений. Реальные Bearer-формы
  по-прежнему 422 во всех 3 kind: `Authorization: Bearer abc123`, `bearer abc123`, `Bearer abc123`,
  `Bearer "abc123"`, `Bearer «redacted 16 chars»`, `bearer\nabc123`, `Bearer eyJ…`.
- **P3 literal-null — проверено** (`redaction.py:239-246,280-293`): `apiKey = null`, `api_key = null`,
  `password = null`, `token = null`, `password = ""`, `{"password": ""}`, `{"apiKey": null}`,
  `password = true`, `token = false`, `apiKey = none` — **не 422** во всех 3 kind,
  `contains_secret(...) is False`. Нюанс: bare-формы и пустые кавычки legacy-редактор маскирует
  (`apiKey = null` → `apiKey=***`, `{"password": ""}` → `{"password": "***"}`), JSON-null остаётся как
  есть; это не отказ и не утечка — см. P3-2.
- **Прочее без изменений:** P2-1…4 и P3-1/3/4 из rework3 остаются закрытыми (моя проба 1195/0 и
  round-4 скрипт P2/P3-секции PASS); `Bearer OAuth2` всё ещё 422; `available_actions(..., is_owner=True)`
  default не менялся (3-аргументный вызов совместим с пробой); `OBSERVATION duplicate ordering` не FAIL.

## Issues

### P0 — нет. P1 — нет.

### P2 (advisory, не блокер) — общий матчер даёт новые ложные 422 на часть легитимных фраз

**Файл:** `backend/app/modules/copilot/redaction.py:64-76` (`_STRONG_SUFFIXES` содержит `auth`,
`:179` проверяет `compact.endswith(suffix)`), `:77-117` (`_NON_SENSITIVE_SUFFIXES`), `:118-138`
(`_KEY_PREFIXES` содержит `public`), `:139-141,185` (`_SENSITIVE_CONTAINS` — `any(word in ...)`).
Все benign-контроли брифа проходят; ложные 422 найдены на дополнительных фразах (все 3 kind):

- `oauth: google`, `OAuth: Authorization Code` → 422: `oauth` оканчивается на `auth` и попадает под
  `_STRONG_SUFFIXES` (слово-уровневая проверка `words[-1] in _STRONG_SUFFIXES` не задела бы `oauth`);
  также `authorization: required` (спорно — похоже на заголовок, но значение не секрет).
- `{"maxToken": 50}` → 422 (в отличие от `{"maxTokens": 50}`): единственное число оканчивается на
  `token`; стоит исключать `max|min|total|max.*token` в `_NON_SENSITIVE_SUFFIXES`/префиксах.
- `{"publicKey": "ssh-rsa AAAA"}` → 422: `public` в `_KEY_PREFIXES`; публичный ключ не секрет
  (убрать `public` из префиксов или оставить только `private/signing/encryption/...`).
- `{"secretSanta": "Bob"}`, `{"secretExpiresAt": 1790000000}`, `{"passwordExpiresAt": 1790000000}` →
  422 (`_SENSITIVE_CONTAINS`/суффикс `expires` не покрывает `expiresAt`-метаданные); `ключ: значение` →
  422 (RU-слово `ключ` без контекста). редкие/пограничные случаи.

Не блокер: ни один не пропускает секрет; предложения — точечно ограничить перечисленные правила.

### P3 (advisory, не блокеры)

1. **Остаточные имена-синонимы вне согласованного набора ключей** (`redaction.py:64-141` — закрытые
   списки суффиксов/префиксов): проходят сырыми `{"dbPass": "hunter2"}`, `{"tokenValue": "abc123def456"}`,
   `{"apiKeyValue": …}`, `{"accessTokenValue": …}`, `{"decryptionKey": …}`, `{"wrappingKey": …}`,
   `{"dataKey": …}`, `{"kmsKey": …}`, `{"passphrase": …}`, `{"pass": …}`, `{"salt": …}`, `{"pepper": …}`,
   `{"accessKeyId": "AKIAIOSFODNN7EXAMPLE"}`, `’password’: ’hunter2’` (одинарные типографские),
   `password -> hunter2`, `password is hunter2`. Это синонимы/произвольные имена вне закрытого
   списка H-01 §5.4 (как `mything=secret`), а не формы round-4 P1; при желании расширяются
   (`pass|pass(phrase)` в сильные суффиксы, `decryption|wrapping|data|kms` в `_KEY_PREFIXES`,
   обработка `*Value` при чувствительном первом слове, `’…’` в `_WRAPPER_OPENERS`).
2. **Literal-null/empty маскируются, а не остаются неизменными:** `apiKey = null` → `apiKey=***`,
   `password = ""` → `password=***`, `{"password": ""}` → `{"password": "***"}` (без 422,
   `contains_secret=False`; JSON-null `{"apiKey": null}` не меняется). На приемлемость не влияет;
   учитывать H-04/UI, если важно сохранять исходный текст null-полей.
3. **Ранее зафиксированные компромиссы:** `Bearer OAuth2` → 422 (цифра в значении; цена
   обязательного `bearer abc123`); короткие чисто строчные `Bearer abcdef` проходят (benign-конфликт
   `bearer token`); `available_actions(..., is_owner=True)` default остаётся fail-open — H-04/H-05
   обязаны передавать серверный `is_owner`; `OBSERVATION duplicate ordering` (`agents.py:66-67`)
   без изменений. `scripts/test.ps1` / БД / UI — вне среза.

## Что не проверялось

- Реальный Postgres/definer-проекции, HTTP/OpenAPI/generated.ts, UI, purge CLI, полный гейт
  `scripts/test.ps1 -DbTests -E2E`, remote CI — вне среза H-03/rework4.
- Сеть — только socket-spy + AST-скан (без реального внешнего трафика).
- Произвольные имена полей вне эвристик (`mything=secret`, `passphrase`, `dbPass` и т.п.) — по дизайну
  H-01 §5.4 не гарантируются; перечислены в P3-1.
