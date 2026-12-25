# M12 H-03 — RE-VERIFY (round 7) после rework6: glued-lowercase ключи + numeric token counters

- **Вердикт:** **READY** — P0 = 0, P1 = 0, P2 = 0; P3 = 4 advisory (не блокеры). P1-регрессия
  glued-lowercase закрыта (все формы брифа + свои → 422 во всех 3 kind), numeric-token P2 исправлен
  (`tokens`-счётчики → OK без изменений, строковые/singular `token` → 422), прежние P1/P2 не сломаны,
  benign-список и RU-пары корректны; гейты зелёные.
- **База проверки:** `m12-03-core @ f714e760af0ffb35724aeb716770ff2ad5d9b502` (= `origin/m12-03-core`);
  дельта rework6 `a9f9775..f714e76` (`0262cb8` fix+tests, `f714e76` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`,
  `m12-integration = origin/m12-integration = f58331e` — не тронуты; merge не выполнялся.
  Файлы Reviewer/Verifier (`tests/probes/m12_core_verify_probe.py`, `M12-core-rework5-verify.md`,
  `M12-H-03-rereview.md`) не изменены (`git diff --exit-code a9f9775..HEAD -- <3 файла>` → **0**).
  В этом коммите — только `docs/evidence/M12-core-rework6-verify.md`; код не правился.

## Независимые команды и фактические exit codes

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Вывод |
| --- | --- | --- | --- |
| V1 | `python tests/probes/m12_core_verify_probe.py` (моя проба, без правок) | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` осталась (не FAIL) |
| V2 | `pytest -q tests/test_m12_core.py` | **0** | `426 passed, 1 warning in 0.99s` (внешний `StarletteDeprecationWarning`) |
| V3 | `ruff check .` | **0** | `All checks passed!` |
| V4 | `mypy app` | **0** | `Success: no issues found in 202 source files` |
| V5 | `lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (202 files, 753 deps) |
| V6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| V7 | `rg -n 'integrations' backend/app/modules/copilot` | **0** | только `policy.py:19 ... cloud_model_config import kill_switch_enabled` |
| V8 | `git diff --exit-code f58331e..HEAD -- <замороженные: 0043–0047, cloud_model_adapter.py, vault_writer.py, relevance/engine.py, modules/{agents,hunting,harness}, customers/{field_onboarding,importing}.py, analyst_api/{onboarding,harness,hunt,hunt_generation,hunting}_routes.py, SessionsPage.tsx, client.ts, core, openapi.json, generated.ts>` | **0** | пустой diff |
| V9 | `git diff --name-only a9f9775..HEAD` | **0** | только `redaction.py`, `test_m12_core.py`, `evidence/M12-core-rework6.md` |
| V10 | Внешний скрипт round 6 (`m12_rework6_verify_extra.py`, без изменений; 3 kind) | **0** | `ROUND6 CHECKS=735 FAILURES=0` (102 секретные формы × 3 → 422, 14 RU × 3 → 422, 129 benign × 3 без изменений) |
| V11 | Внешний скрипт round 5 (`m12_rework5_verify_extra.py`, без изменений; 3 kind) | **0** | `ROUND5 CHECKS=627 FAILURES=0` (до фикса было 3 FAIL на `{"tokens": 5}`) |
| V12 | Внешний скрипт round 4 (`m12_rework3_verify_extra.py`, без изменений; 3 kind) | **1** | `ROUND4 CHECKS=512 FAILURES=3` — только `apiKey = null` → `apiKey=***` (не 422, маскировка; скрипт ждал `out == text`); секретные и P2/P3-секции PASS |
| V13 | Новый внешний скрипт round 7 (`m12_rework7_verify_extra.py`, вне репозитория; 3 kind) | **0** | `ROUND7 CHECKS=828 FAILURES=0`: 97 секретных форм × 3 → 422 `COPILOT_SECRET_REJECTED`; 14 RU × 3 → 422; 165 benign × 3 → приняты и не изменены (`out == text`) |

## Подтверждено закрытым

- **P1 (glued-lowercase регрессия round 6) — закрыт** (`redaction.py:63-115,252-318,394-410`): во всех
  3 kind → 422: `{"dbpassword": "hunter2"}`, `dbpassword=hunter2`, `{"userpassword": …}`,
  `{"adminpassword": …}`, `{"servicepassword": …}`, `{"rootpassword": …}`, `{"mypassword": …}`,
  `{"jwtsecret": "s3cr3tvalue"}`, `jwtsecret=…`, `{"appsecret": …}`, `appsecret=…`,
  `{"consumersecret": …}`, `{"signingsecret": …}`, `{"mytoken": …}`, `mytoken=…`, `{"mysecret": …}`,
  `{"oauthclientsecret": …}`, `{"myaccesstoken": …}`, `{"dbpass": "hunter2"}`, `{"passphrase": …}`,
  `{"pw": "hunter2"}`, `{"jwtsecrets": …}`.
  Плюс свои: `{"mypassphrase": …}`, `{"mypwd": …}`, `clientsecret=…`, `accesstoken=…`,
  `refreshtoken=…`, `secretkey=…`, `apikey=…`, `privatekey=…`, `{"dbPassword": …}`,
  `{"passwords": …}`, `dbpass=…`, `userpass=…`, `adminpass=…`, `rootpass=…`, `servicepass=…`,
  `mypass=…`, `oauthpass=…`, `clientpass=…`, `apppass=…`, `masterpass=…`, `loginpass=…`, `smtppass=…`,
  `ldappass=…`, `mailpass=…`, `wifipass=…`, `proxypass=…`, `ftppass=…`, `sshpass=…`, `accountpass=…`,
  `accesspass=…`, `secretpass=…` → 422.
- **P2 (numeric tokens) — исправлен** (`redaction.py:362-380,406-410`): во всех 3 kind OK и
  `out == input`: `{"tokens": 5}`, `tokens: 5`, `tokens = 5.5`, `{"tokens": "5"}`, `promptTokens: 42`,
  `{"prompt_tokens": 5, "completion_tokens": 5}`,
  `{"prompt_tokens": 5, "completion_tokens": 10, "total_tokens": 15}`, `total_tokens=10`,
  `{"tokens": -1}`, `{"tokens": +5}`, `{"accessTokens": 5}`, `{"refresh_tokens": 0}`,
  `{"tokens": 0}`, `{"tokens": 0.0}`, `{"tokens": ".5"}`.
  По-прежнему 422: `{"tokens": "abc"}`, `tokens=abc123`, `{"token": 5}`,
  `{"promptTokens": "abc123"}`, `{"prompt_tokens": "abc123"}`, `{"secrets": 5}`, `{"apiKeys": [123]}`,
  `total_tokens=abc` — проходит (count-префикс `total` исключает ключ из чувствительных; см. P3-2).
- **Benign-список брифа — OK и `out == input` (3 kind; всего 165 фраз):** `oauth: google`,
  `OAuth: Authorization Code`, `publicKey`, `maxToken`, `maxTokens`, `tokenCount`, `tokenType`,
  `tokenBudget`, `passwordPolicy`, `passwordField`, `secretSanta`, `secretExpiresAt`,
  `passwordExpiresAt`, `passwordChangedAt`, `tokenExpiresAt`, `authentication: required`,
  `password policy`, `token budget`, `{"accessToken": null}`,
  `{"tokenType": "Bearer", "expiresIn": 3600}`, `секрет фирмы`, `ключ доступа выдан`,
  `ключ: значение`, `Пароль: обязателен`, `compass: north`, `bypass: enabled`, а также прежние
  benign-контроли (`{"maxToken": 50}`, `{"publicKey": "ssh-rsa AAAA"}`, `{"secretSanta": "Bob"}`,
  `{"secretExpiresAt": …}`, `{"passwordExpiresAt": …}`, `{"passwordChangedAt": …}`, `tokenExpiresAt`,
  `tokenCount`, `apiKeyCount`, `tokenType`, `tokenBudget`, `passwordPolicy`, `passwordField`,
  `accessTokenType`, `{"tokenCount": 5}`, `{"tokenLimit": 100}`, `{"maxTokens": 4096}`,
  `{"apiKeyHeader": "X-API-Key"}`, `{"secretName": "prod/api"}`, `{"passwordLength": 12}`,
  `{"passwordHint": "pet"}`, `{"credentialType": "password"}`, `{"authMode": "oauth"}`,
  `{"authMethod": "password"}`, `{"cookieName": "sid"}`, `{"cookiePolicy": "strict"}`,
  `{"credentialCount": 3}`, `{"passwordMinLength": 12}`, `{"sessionTimeout": 30}`, `{"sessionId": "abc"}`,
  `{"keyName": "foo"}`, `{"keyValue": "bar"}`, `{"apiKey": true/false}`, `{"password": null}`,
  `{"token": false}`, `{"accessToken": true/false}`, `{"accessToken": ""}`, `{"refreshToken": ""}`,
  `{"dbPassword": null}`, `{"access_token": null}`, `accessToken: null`, `refreshToken = null`,
  `access token rotation/expired`, `refresh token policy/expired`, `id token validation`,
  `session token expiry`, `secret key management`, `api key rotation policy`, `secret sauce`,
  `vault room`, `sk-`, `task-1234`, `парольная политика`, `токен обновлён`, `секрет раскрыт`,
  `authorization module`, `bearer of good news`, `bearer token`, `bearer authentication`,
  `Bearer OAuth/OpenID/AuthToken/IDToken/GraphQL/gRPC/Keycloak/JWT/$TOKEN/<token>`,
  `OAuth 2.0 bearer tokens`, `java script basics`, `«сессионный токен»`, `«ключ шифрования»`,
  `ключ шифрования`, `сессионный токен выдан`, `Строка 1\nСтрока 2\tконец`, `bearer\nof good news`,
  `Покажи статус run`, `Note: status: OPEN`, `{"status": "OPEN"}`, `{"relevance": "MATCH"}`,
  `{"runId": "abc"}`, `{"customerId": "abc"}`, `тип: отчет`, `статус: открыт`, `ключевой: да`,
  `Access token expired`, `Refresh token policy`, `Secret sauce`, `Cookie recipes`,
  `Authorization required`, `Правило: relevance = MATCH`, `пароль: забыли`, `tokens used: 5`,
  `{"tokenUsage": 5}`, `passes: 5`, `surpass: yes`, `trespass: no`, `underpass: road`,
  `overpass: bridge`, `address: street`, `status: OPEN`, `access: granted`, `process: running`,
  `success: true`, `class: A`, `glass: full`, `secretsanta: Bob`, `monkey: banana` — все OK.
- **RU-пары → 422 во всех 3 kind (14 форм):** `пароль: hunter2`, `пароль = секрет`, `ТОКЕН: abc`,
  `ключ: abc`, `{"пароль": "секрет"}`, `ПАРОЛЬ = секрет`, `пароли: hunter2`, `токены: abc`,
  `секреты: abc`, `ключи: abc`, `пароля: hunter2`, `ключа: abc`, `секрета: abc`, `токена: abc`.
  RU-benign (`ключ: значение`, `Пароль: обязателен`, `пароль: забыли`, `ключа: значение`,
  `пароль: забыт`, `пароль: не указан`) — OK без изменений.
- **Прежние P1/P2 не сломаны:** V10 (round-6 скрипт: все 26 P1-2 форм, P2-1 экранированные
  разделители, прежние benign — 735/0), V11 (round-5 скрипт — 627/0), V12 (round-4 скрипт — только
  известное `apiKey=null → apiKey=***`), плюс core-формы (`password=…`, `api_key=…`, `api key = …`,
  `'password': 'hunter2'`, `sk-…`, `vault://`, Bearer-формы, `{"accessToken": "eyJ…"}`,
  `{"dbPassword": …}`, `{"jwtSecret": …}`, `{"appSecret": …}`, `{\"dbPassword\": \"hunter2\"}`,
  `password\=hunter2`, `password\: hunter2`, `apiKey\=abc123`) → 422.

## Issues

### P0 — нет. P1 — нет. P2 — нет.

### P3 (advisory, не блокеры)

1. **Остаточные синонимы/составные имена вне закрытого набора H-01 §5.4** (`redaction.py:63-115,285-318`):
   проходят сырыми `{"tokenValue": …}`, `{"apiKeyValue": …}`, `{"accessTokenValue": …}`,
   `{"token-value": …}`, `{"wrappingKey": …}`, `{"dataKey": …}`, `{"kmsKey": …}`, `{"pass": …}`,
   `{"salt": …}`, `{"pepper": …}`, `{"accessKeyId": "AKIA…"}`, `’password’: ’hunter2’`,
   `password -> hunter2`, `password is hunter2`, `{"pass-word": …}`. Ранее отмеченные `passphrase`,
   `pw`, `dbPass`, `decryptionKey`, `mypassword`, `totallySecret`, `my-secret-key` теперь ловятся.
   Не блокер: не входят в согласованный набор ключей; при желании — добавить `-value`-суффикс и
   `pass/salt/pepper`, но это гонка синонимов.
2. **Исключение count-префиксов шире, чем счётчики** (`redaction.py:187,288-289`): `_COUNT_PREFIXES`
   (`max/min/total/count/num/number`) отключает чувствительность любого последующего слова, поэтому
   `{"maxPassword": "hunter2"}`, `{"totalSecret": …}`, `{"minSecret": …}`, `{"countToken": …}`,
   `{"numberOfSecrets": …}`, `{"totalPassword": …}`, `{"maxSecretKey": …}`, `{"totalApiKey": …}`
   проходят сырыми (и `total_tokens=abc` — OK). Имена искусственные для хранения секретов (count-поля
   обычно числовые), но исключение стоит сузить до `*Tokens`/`token`-счётчиков или требовать
   числовое значение (numeric-исключение уже есть).
3. **Новые ложные 422 от нормализации мн.ч.** (`redaction.py:252-279,285-318`): `{"cookies": 5}`,
   `cookies: 5`, `auths: enabled` → 422 (`cookies`→`cookie`, `auths`→`auth` — strong-суффиксы);
   числовое исключение понимает только plain decimal: `{"tokens": 5%}`, `tokens: 1e5`,
   `{"tokens": "5.5.5"}`, `{"promptTokens": "five"}`, `tokens: five` → 422. Benign-список брифа не
   затронут; редкие/пограничные формы.
4. **Ранее зафиксированные компромиссы:** `{"password": "***"}` повторно → 422 (не блокер: write-time
   гейт для сырого контента; сырое сообщение с секретом не сохраняется; H-04/H-05 вызывают
   `screen_content` один раз, не переэкранируют сохранённый текст); `authorization: required` → 422;
   `Bearer OAuth2` → 422, короткие строчные `Bearer abcdef` — OK (benign-конфликт `bearer token`);
   `available_actions(..., is_owner=True)` default не менялся — H-04/H-05 обязаны передавать
   серверный `is_owner`; `OBSERVATION duplicate ordering` (`agents.py:66-67`) без изменений.

## Что не проверялось

- Реальный Postgres/definer-проекции, HTTP/OpenAPI/generated.ts, UI, purge CLI, полный гейт
  `scripts/test.ps1 -DbTests -E2E`, remote CI — вне среза H-03/rework6.
- Сеть — только socket-spy + AST-скан (без реального внешнего трафика).
- Произвольные имена полей вне эвристик — по дизайну H-01 §5.4 не гарантируются; перечислены в P3-1.
