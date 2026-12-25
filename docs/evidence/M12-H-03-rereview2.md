# M12 H-03 — RE-REVIEW #2 (финальный) после rework round 5/6 (двухосевой `/code-review` + `/interrogate`)

- **Вердикт: PASS** — **P0 = 0, P1 = 0, P2 = 2 (advisory), P3 = 6 (advisory)**.
  P1-2 (мн. ч./цифровые суффиксы) и P2-1 (экранированные разделители) **закрыты**; glued-lowercase
  формы из round 6 и все формы из брифа → 422 во всех 3 kind; benign не сломан; регрессии ранее
  закрытых P1/P2 нет. Остаточные края — только advisory в backlog (P2-1/P2-2 ниже) + P3 Verifier.
- **Ветка / HEAD:** `m12-03-core` @ `6dc5e1d12fa6be93ff48edb8c59dbff94618f55b`
  (= `origin/m12-03-core`); база `m12-integration @ f58331ec8fb6c92073199e578c9968e555da75ab`.
- **Дельта:** `1a9189c..6dc5e1d` — `00b0545` (round 5: нормализация слов, whole-word strong,
  benign-исключения, `\=`/`\:`), `0262cb8` (round 6: glued-lowercase суффиксы, numeric tokens),
  evidence `M12-core-rework5*.md`, `M12-core-rework6*.md`; изменены `redaction.py` (+371/−94) и
  `test_m12_core.py` (332 → 426 тестов). `contracts/intents/policy/templates/agents/retention/errors`
  не менялись (`diff` пуст).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = origin/main = f0d87f3`, `m12-integration = origin/m12-integration = f58331e`
  — не тронуты; merge не выполнялся; код не правился. `M12-H-03-review.md`, `M12-H-03-rereview.md`,
  проба Verifier и замороженные файлы не изменены (`git diff --exit-code 1a9189c..6dc5e1d -- <…> → 0`).
  В коммит добавлен только `docs/evidence/M12-H-03-rereview2.md`; мой скрипт — вне репозитория
  (`%TEMP%\opencode\rereview2_m12_h03.py`).

## Независимые команды и фактические exit codes

| # | Команда (worktree) | Exit | Ключевой вывод |
| --- | --- | --- | --- |
| R1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `426 passed, 1 warning in 1.00s` |
| R2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` (проба Verifier без правок) | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| R6 | `git grep -nE 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' -- backend/app/modules/copilot` | **1** | 0 совпадений |
| R7 | `git grep -n integrations -- backend/app/modules/copilot` | **0** | только `policy.py:19 ... kill_switch_enabled` |
| R8 | `git diff --name-only 1a9189c..6dc5e1d` | **0** | только `modules/copilot/redaction.py`, `tests/test_m12_core.py`, 4 evidence-файла; замороженные не затронуты |
| R9 | `git diff --exit-code 1a9189c..6dc5e1d -- <проба Verifier, M12-H-03-review.md, M12-H-03-rereview.md, 0047, cloud_model_adapter.py, field_onboarding.py, importing.py, review_service.py, contracts/intents/policy/templates/agents/retention/errors.py>` | **0** | пустой diff |
| R10 | собственный скрипт re-review #2: 103 must-secret × 3 kind, 44 glued/bypass-варианта, 149 benign × 3, P3-набор, PII/идемпотентность, перф 4000/8000 | **0** | 103/103 must-secret → 422 ×3 kind (в скрипте была опечатка с литеральным `Bearer\nabc123` — реальный перевод строки проверен отдельно → `SECRET`); 145/149 benign `OK` и `out == input`, 3 literal-null/empty замаскированы без 422 (P3-4), 1 (`{"passwords": 5}`) → 422 корректно; все benign-контроли из брифа — `OK` без изменений; перф ≤ 35 мс |

## Закрыто (перепроверено)

### P1-2 (прошлый) — ЗАКРЫТ

Все **26 форм** из `M12-H-03-rereview.md` §P1-2 → `SECRET` во всех 3 kind: `{"passwords":
"hunter2"}`, `{"Passwords"}`, `{"PASSWORDS"}`, `{"dbPasswords"}`, `{"tokens": …}`,
`{"refreshTokens"}`, `{"accessTokens": ["…"]}`, `{"apiKeys": ["…"]}`, `{"api_keys": {"prod": …}}`,
`{"secrets"}`, `{"clientSecrets"}`, `{"passwds"}`, `{"pwds"}`, `{"password1"}`, `password1=hunter2`,
`{"password2"}`, `{"Password1"}`, `{"dbPassword1"}`, `{"token1"}`, `{"secret1"}`, `{"apiKey1"}`,
`{"signingKeys"}`, `{"encryptionKeys"}`, `{"jwtSecrets"}`, `{"webhookSecrets"}`, `{"privateKeys"}`.
Также → 422 все glued-lowercase формы round 6 из брифа: `{"dbpassword"}`, `dbpassword=hunter2`,
`{"userpassword"}`, `{"adminpassword"}`, `{"servicepassword"}`, `{"rootpassword"}`,
`{"mypassword"}`, `{"jwtsecret"}`, `jwtsecret=…`, `{"appsecret"}`, `appsecret=…`,
`{"consumersecret"}`, `{"signingsecret"}`, `{"mytoken"}`, `mytoken=…`, `{"mysecret"}`,
`{"oauthclientsecret"}`, `{"myaccesstoken"}`, `{"dbpass"}`, `{"passphrase"}`, `{"pw"}`,
`{"jwtsecrets"}`; плюс `{"mypassphrase"}`, `{"mypwd"}`, `clientsecret=…`, `accesstoken=…`,
`refreshtoken=…`, `secretkey=…`, `apikey=…`, `privatekey=…`, `{"dbPassword"}`,
`{"db_password"}`, `DB_PASSWORD=…`, `DBPASSWORD=…`, `{"MYPASSWORD"}`, `userpass=…`,
`adminpass=…`, `mypass=…`, `oauthpass=…`, `clientpass=…`, `apppass=…`, `masterpass=…`,
`{"dbPassword": 12345}`, `{"secretKey": 5}`, `{"api_keys": …}`, `{"SECRET"}`/`{"TOKEN"}`.
RU-пары (`пароль: hunter2`, `пароль = секрет`, `ТОКЕН: abc`, `ключ: abc`, `{"пароль":
"секрет"}`, `пароли`, `токены`, `секреты`, `ключи`, `пароля`, `ключа`, `секрета`, `токена`,
`пароль: 12345`, `пароль: "забыли?"`) → 422; RU-benign (`ключ: значение`, `Пароль: обязателен`,
`пароль: забыли`, `ключа: значение`, `пароль: забыт`, `пароль: не указан`) → `OK` без изменений.
Проверены обходы нового glued-правила: `compass: north`, `bypass: enabled`, `passes: 5`,
`surpass`, `trespass`, `underpass`, `overpass`, `address`, `status`, `access`, `process`,
`success`, `class`, `glass`, `passwordless: true`, `passwordless login`, `monkey: banana` — `OK`;
`password`/`pass` в одиночку без контекста — не секрет; `mypassword`/`ourpassword`-подобные
(`mypassword`, `dbpassword`, `userpassword`, `adminpassword`, `rootpassword`, `servicepassword`)
→ 422; `{"password": "x"}` → 422, `{"password": null}` / `{"password": ""}` → `OK`.

### P2-1 (прошлый) — ЗАКРЫТ

`redaction.py:452-460` (`_variants`: `\"`, `\'`, `\=`, `\:`, `\` перед пробелом). Все 6 форм →
`SECRET` ×3 kind: `password\=hunter2`, `password\: hunter2`, `password\=\"hunter2\"`,
`password\ =\ hunter2`, `apiKey\=abc123`, `dbPassword\:hunter2`. Прежние формы (`\`-экранированный
JSON, `\"`-ключи, double-escaped) — по-прежнему 422; `Bearer\nabc123` / `Bearer\r\n9f8e…` /
`Authorization: Bearer\nabc123` → 422.

### Benign-контроли из брифа — 100% OK и `out == input` (все 3 kind)

`oauth: google`, `OAuth: Authorization Code`, `{"maxToken": 50}`, `{"publicKey": "ssh-rsa AAAA"}`,
`{"secretSanta": "Bob"}`, `{"secretExpiresAt": 1790000000}`, `{"passwordExpiresAt": 1790000000}`,
`{"passwordChangedAt": "2026-01-01"}`, `{"tokenExpiresAt": 1790000000}`, `tokenType`/`tokenBudget`/
`passwordPolicy`/`passwordField`/`accessTokenType`, `{"accessToken": null}`,
`{"tokenType": "Bearer", "expiresIn": 3600}`, `authentication: required`, `секрет фирмы`,
`ключ доступа выдан`, `ключ: значение`, `Пароль: обязателен`, `compass: north`,
`bypass: enabled`, `{"tokens": 5}`, `tokens: 5`, `tokens = 5.5`, `{"tokens": "5"}`,
`{"tokens": -1}`/`+5`/`0.0`/`".5"`, `promptTokens: 42`, `{"prompt_tokens": 5, "completion_tokens": 5}`,
`total_tokens=10`, `{"accessTokens": 5}`, `{"refresh_tokens": 0}`, `{"tokens used": 5}`,
`{"tokenUsage": 5}`, `{"monkey": "banana"}`, `passwordless login`, `{"passwordless": true}`,
`{"password": null}`, `{"token": false}`, `{"apiKey": true}`, `{"accessToken": ""}`,
`{"dbPassword": null}`, `{"access_token": null}`, `{"tokens": []}`, `{"apiKeys": []}`,
`{"signingKeys": []}`, `{"passwords": 5}` — и др. (149 benign-кейсов: 145 `OK` и `out == input`;
3 намеренно включённых мной literal-null/empty маскируются без 422 (P3-4); `{"passwords": 5}` →
422, что корректно — числовое исключение только для `*tokens`; все benign-контроли из брифа — 100%
`OK` без изменений). Секретные контроли из брифа:
`{"tokens": "abc"}`, `tokens=abc123`, `{"token": 5}` → 422.

## Issues

### P0 — нет. P1 — нет.

### P2 (advisory, не блокеры — в backlog)

1. **P2-1 — glued-lowercase составные ключи, где чувствительное слово ПЕРВОЕ, проходят сырыми**
   (`redaction.py:79-87` `_GLUED_STRONG_SUFFIXES` — только окончания; `:235-249`
   `_identifier_words` не расщепляет слитное lowercase-слово; `:285-311`). Во всех 3 kind
   проходят: `passwordhash=5f4dcc3b5aa765d61d8327deb882cf99`, `{"passwordhash": …}`,
   `passworddigest=abc`, `credentialhash=abc`, `secretvalue=abc123`, `secretdata=abc`,
   `tokenvalue=abc123`; при этом camelCase-варианты `passwordHash`, `passwordDigest`,
   `credentialHash`, `secretValue`, `secretData` → 422 (`_SENSITIVE_CONTAINS` + `_CONTAINS_FOLLOWERS`
   `:188-191,297-302`), а `tokenValue` не ловится в обоих написаниях (уже P3-1 Verifier).
   *Оценка:* не блокер по критерию Chief — это слитные lowercase-варианты «синонимов» вне закрытого
   набора §5.4 (обычные формы `password_hash`, `passwordHash`, `dbpassword`, `mypassword`,
   `password1`, `passwords` → 422); не регрессия ранее закрытых P1/P2. *Фикс (backlog):* для
   одиночного lowercase-слова проверять `word.startswith(sens)` + остаток в `_CONTAINS_FOLLOWERS`
   (или добавить слитные пары в `_GLUED_WORDS`); тесты на glued-варианты.
2. **P2-2 — разговорные формы `password is: hunter2` / `my password is: hunter2` /
   `{"password_is": "hunter2"}` проходят** (`redaction.py:297-302`: все слова после
   `password/secret` должны входить в `_CONTAINS_FOLLOWERS`, `is`/`was` там нет; в round 4 такие
   фразы ловились через любой `word in _SENSITIVE_CONTAINS`). `the password: hunter2`,
   `password: hunter2`, `{"password": "hunter2"}`, `пароль: hunter2` — 422.
   *Оценка:* не блокер — вне формы `key: value`/`key=value` из H-01 §5.4, не одна из ранее
   закрытых форм; «the password: …» и ключевые пары ловятся. *Фикс (backlog):* добавить связки
   `is|are|was|were|equals` в допустимые followers или отбрасывать хвостовые филлеры перед
   `_is_sensitive_words`; регресс-тест.

### P3 (advisory, не блокеры)

1. **P3-1 — count-префиксы отключают чувствительность шире счётчиков** (`redaction.py:187,288-289`:
   `if any(word in _COUNT_PREFIXES for word in words[:-1]): return False`) — подтверждено:
   `{"maxPassword": "hunter2"}`, `{"totalSecret": "abc123def456"}`, `{"countToken": "abc123def456"}`,
   `{"minSecret"}`, `{"numberOfSecrets"}`, `{"maxSecretKey"}`, `{"totalApiKey"}`, `{"numPassword"}`,
   `total_tokens=abc`, `{"maxTokens": "abc123def456"}` проходят сырыми. Имена искусственные для
   секретов (count-поля обычно числовые), benign `maxTokens`/`maxToken`/`tokenCount`/`promptTokens: 42`
   — OK. **Решение: P3, не блокер.** Рекомендация: сузить blanket-исключение до
   `last == "token"` + числовое значение (numeric-исключение `:409-410` уже есть), либо применять
   count-исключение только при числовом значении.
2. **P3-2 — новые ложные 422 от нормализации мн. ч. и числового исключения**
   (`redaction.py:252-282,285-311,362-374`) — подтверждено: `cookies: 5`, `{"cookies": 5}`,
   `auths: enabled` (мн. ч. → `cookie`/`auth` strong); `tokens: 5%`, `{"tokens": "5%"}`, `tokens: 1e5`,
   `{"promptTokens": "five"}`, `{"tokens": "5.5.5"}`, `tokens: five` (numeric-исключение понимает
   только plain decimal); `{"sshPublicKey": "ssh-rsa AAAA"}`, `{"gpgPublicKey": "AAAA"}`,
   `{"sshKey": "AAAA"}` (префиксы `ssh`/`gpg` перед `key`; голый `publicKey` — benign);
   `authorization: required`/`authorization: «redacted 8 chars»` → 422. Benign-набор брифа не
   затронут. **Решение: P3, не блокер** (ни один случай не пропускает секрет и не теряет данные;
   редкие пограничные фразы). Рекомендация: считать numeric-токены с `%`/экспонентой, не делать
   `cookie(s)`/`auth(s)` безусловно strong для числовых/булевых значений, исключить `ssh/gpg`
   при следующем слове `public`, вынести `authorization` из strong в контекстные пары.
3. **P3-3 — остаточные синонимы/необычные обёртки вне закрытых списков §5.4** — подтверждено:
   `{"tokenValue"}`, `{"apiKeyValue"}`, `{"wrappingKey"}`, `{"dataKey"}`, `{"kmsKey"}`,
   `{"pass"}`, `{"salt"}`, `{"pepper"}`, `{"accessKeyId": "AKIAIOSFODNN7EXAMPLE"}`,
   `’password’: ’hunter2’`, `password -> hunter2`, `password is hunter2`, `{"token-value"}`,
   `{"pass-word"}`; также `password：hunter2`/`token：abc123` (полноширинные разделители),
   `password\u200b: hunter2` (zero-width), `` `password`: hunter2 ``, `**password**: hunter2`,
   `{password}: hunter2`, `новыйпароль: abc123`. Гонка синонимов/искусственные формы;
   **P3, не блокер** (backlog).
4. **P3-4 — literal-null/empty маскируются, а не остаются неизменными** (подтверждено):
   `apiKey = null` → `apiKey=***`, `password = null` → `password=***`, `{"password": ""}` →
   `{"password": "***"}` (без 422; `{"apiKey": null}`/`{"accessToken": null}` не меняются).
   Учесть H-04/UI: текст меняется, утечки/отказа нет.
5. **P3-5 — известные компромиссы без изменений:** `{"password": "***"}` повторно → 422
   (write-time гейт; H-04/H-05 вызывают `screen_content` один раз и не переэкранируют сохранённый
   текст); `Bearer OAuth2` → 422, короткие строчные `Bearer abcdef` — OK (конфликт с benign
   `bearer token`); **`available_actions(..., is_owner=True)` default остаётся fail-open
   (`policy.py:226-243`) — H-04/H-05 ОБЯЗАНЫ передавать серверно вычисленный `is_owner`** (владелец
   сессии = `Identity.user_id`), не полагаться на дефолт; `agents._selection_key` (`agents.py:66-67`)
   без изменений.
6. **P3-6 — качество/перф:** `redaction.py` вырос до 526 строк, но структурно чистый (frozenset'ы,
   единый `_has_sensitive_pair`); мёртвого кода/критичных дублей не нашёл; `_value_is_numeric`
   использует `re.fullmatch` (кэш) — ок. ReDoS нет: 8k-худшие — `bearer "`+3990 `a` 35.0 мс,
   `tokens: 5, `×700 — 32.6 мс, `a: null `×500 — 20.0 мс, `пароль: значение, `×450 — 21.0 мс,
   `=`×4000 — 16.5 мс, `null=true,false=none `×190 — 16.7 мс, остальные < 15 мс; квадратичной
   деградации нет.

## Явное решение по P3 Verifier (round 7)

| P3 Verifier | Вердикт Reviewer | Обоснование |
| --- | --- | --- |
| P3-1 остаточные синонимы (`tokenValue`, `salt`, `pass`, `accessKeyId`, `’password’`, `->`, `pass-word` и др.) | **P3 advisory, не блокер** (в backlog) | вне согласованного набора ключей §5.4; подтверждено, не регрессия; см. мой P3-3 |
| P3-2 count-префиксы шире счётчиков (`maxPassword`, `totalSecret`, `countToken`, `total_tokens=abc`) | **P3 advisory, не блокер** (в backlog) | имена искусственные для секретов; count-поля числовые; numeric-исключение уже есть; сузить в backlog; см. P3-1 |
| P3-3 новые ложные 422 (`cookies: 5`, `auths: enabled`, `tokens: 5%`, `tokens: 1e5`, `promptTokens: "five"`) | **P3 advisory, не блокер** (в backlog) | секрет не пропускают, данные не теряются, benign-набор брифа 100% OK; см. P3-2 (+ `sshPublicKey`/`gpgPublicKey`, `authorization: required`) |
| P3-4 ранее зафиксированные компромиссы (`{"password": "***"}`, `Bearer OAuth2`, `available_actions` default, `OBSERVATION duplicate ordering`) | **P3 advisory, принято** | с требованием к H-04/H-05 передавать серверный `is_owner`; см. P3-5 |

Итог по критерию Chief: P1-2 и P2-1 закрыты, реалистичные формы из брифа/прошлых раундов → 422,
регрессии ранее закрытых P1/P2 нет, benign не сломан → **PASS**; остаточные края (P2-1/P2-2, P3)
— в backlog, не блокеры.

## Что не проверялось

- Реальный Postgres/RLS/definer, SQL-probes `0047`, HTTP/OpenAPI/`generated.ts`, UI, purge CLI,
  полный гейт `scripts/test.ps1 -DbTests -E2E`, remote CI — вне среза H-03.
- `list_copilot_agents` с реальной SQL-сессией — код + проба Verifier (R2, 1195 проверок, 0 FAIL);
  собственный fake-session не переписывался.
- Произвольные имена полей вне эвристик (`mything=secret`, `pass`, `salt` и т.п.) — по дизайну
  H-01 §5.4 не гарантируются; перечислены в P3-3.
