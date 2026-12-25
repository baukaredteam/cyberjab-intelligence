# M12 H-03 — RE-REVIEW после rework round 3/4 (двухосевой `/code-review` + `/interrogate`)

- **Вердикт: BLOCK** — **P0 = 0, P1 = 1 (новый P1-2), P2 = 2 (advisory), P3 = 8 (advisory)**.
  Прежний **P1-1 закрыт** (все формы из §P1-1 `M12-H-03-review.md` и префиксные формы из брифа → 422
  во всех 3 kind), **P2-1…P2-4 закрыты**, P3-1/3/4 закрыты. Новый блокер: общий матчер
  `redaction.py` пропускает **множественное число и цифровые суффиксы** сильных ключей —
  `{"passwords": "hunter2"}`, `{"tokens": …}`, `{"secrets": …}`, `{"apiKeys": …}`,
  `{"accessTokens": …}`, `{"clientSecrets": …}`, `{"password1": "hunter2"}`, `password1=hunter2`,
  `{"token1": …}`, `{"secret1": …}`, `{"signingKeys": …}` и др. (26 форм: 18 — мн. ч., 8 — с
  цифровым суффиксом) → сохраняются сырыми.
- **Ветка / HEAD:** `m12-03-core` @ `20ef1c9136e249ae3fc515c419958381dcb5c974`
  (= `origin/m12-03-core`); база `m12-integration @ f58331ec8fb6c92073199e578c9968e555da75ab`.
- **Дельта:** `aec52e9..20ef1c9` — `0be0336` (round 3), `6c52037` (round 4), evidence
  `M12-core-rework3.md`, `M12-core-rework3-verify.md`, `M12-core-rework4.md`,
  `M12-core-rework4-verify.md`, `test_m12_core.py` 230 → 332; изменены
  `contracts.py`, `intents.py`, `policy.py`, `redaction.py`, `templates.py`, тесты.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = origin/main = f0d87f3`, `m12-integration = origin/m12-integration = f58331e`
  — не тронуты; merge не выполнялся; код не правился. `M12-H-03-review.md` и проба Verifier не
  изменены (`git diff --exit-code aec52e9..20ef1c9 -- <оба файла + замороженные> → 0`). В коммит
  добавлен только `docs/evidence/M12-H-03-rereview.md`; мои скрипты — вне репозитория
  (`%TEMP%\opencode\rereview_m12_h03.py`).

## Независимые команды и фактические exit codes

| # | Команда (worktree) | Exit | Ключевой вывод |
| --- | --- | --- | --- |
| R1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `332 passed, 1 warning in 0.83s` |
| R2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` (проба Verifier без правок) | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED` |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| R6 | `git grep -nE 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' -- backend/app/modules/copilot` | **1** | 0 совпадений |
| R7 | `git grep -n integrations -- backend/app/modules/copilot` | **0** | только `policy.py:19 ... kill_switch_enabled` |
| R8 | `git diff --name-only aec52e9..20ef1c9` | **0** | только `modules/copilot/{contracts,intents,policy,redaction,templates}.py`, `tests/test_m12_core.py`, 4 evidence-файла; замороженные не затронуты |
| R9 | `git diff --exit-code aec52e9..20ef1c9 -- <проба Verifier, M12-H-03-review.md, 0047, cloud_model_adapter.py, field_onboarding.py, importing.py, review_service.py>` | **0** | пустой diff |
| R10 | собственный скрипт re-review (56 must-secret × 3 kind, набор bypass-попыток, 77 benign × 3, P2/P3-фиксы, перф) + точечный `python -c` | **0** | 53/56 must-secret → 422 (3 — экранированный разделитель, P2-1); **26 форм мн. ч./нумерации `OK` ×3 kind** (P1-2) + синонимы/обёртки (P3-3); benign 77/77 `OK` без изменений; P2-1…4 и P3-1/3/4 подтверждены; перф ≤ 33 мс |

## Закрыто (перепроверено)

### P1-1 (прошлый) — ЗАКРЫТ

Все формы из `M12-H-03-review.md` §P1-1 → `SECRET` во всех 3 kind (`user`/`assistant`/`suggestion`):
`{\"password\": \"hunter2\"}`, `\"password\":\"hunter2\"`, `“password”: “hunter2”`,
`«password»: «hunter2»`, `[password] = hunter2`, `[password]: hunter2`, `{"accessToken": …}`,
`{"refreshToken": …}`, `{"clientSecret": …}`, `{"authToken": …}`, `{"sessionToken": …}`,
`{"secretKey": …}`, `accessToken=…`, `refreshToken: …`, `clientSecret: …`, `authToken = …`,
`secretKey: …`, `sessionToken: …`. Также → 422 все формы из брифа: `{"dbPassword": "hunter2"}`,
`dbPassword=hunter2`, `{"userPassword"}/{"adminPassword"}`, `{"jwtSecret"}`, `{"webhookSecret":
"whsec_…"}`, `{"appSecret"}`, `{"consumerSecret"}`, `{"signingKey"}`, `{"encryptionKey"}`,
`oauthClientSecret=…`, `myAccessToken=…`, `{"myAccessToken"}`, `oauthClientSecret: …`. Вложенный
JSON (`{"cfg": {"dbPassword": "hunter2"}}`), значения в кавычках с пробелами/кириллицей/переводом
строки, `\"`-экранирование и даже двойное экранирование — 422 (`redaction.py:275-277 _variants`).

### P2-1…P2-4 (прошлые) — ЗАКРЫТЫ

- **P2-1:** `intents.py:38` — `(?![0-9]|\.[0-9])`. `Какие поля под T1059.001.` → `RECOMMEND_FIELDS`,
  `technique_id=T1059.001` (и в `CLIENT`, и в `REPORT`); `?`, `,`, `)`, `T1059.001.abc` — ок;
  `T1059.0010`, `T1059.001.2`, `T1059.001.5x` — по-прежнему `None`/`NEEDS_CONTEXT`; `T1059.` → `T1059`.
- **P2-2:** `contracts.py:79-90` — `TitleText` с `AfterValidator(_nonblank_title)`. `"   "`,
  `"\n\t"`, NBSP → `ValidationError`; `" ok "` возвращается без изменений (стрип не мутирует);
  120 символов — ок, 121 — отказ; `CopilotSessionPatchIn(title=" ")` — отказ.
- **P2-3:** `contracts.py:180-186,246-247` — `CopilotContextRef(kind="CLIENT")` с `digest`
  отклоняется, `build_context_ref(kind="CLIENT").digest is None` = default CLIENT; `CLIENT`+id —
  отказ; `REPORT` digest = `expected_digest()` — ок.
- **P2-4:** `templates.py:10-17` — `_fit_limit`: `explain_relevance_response` на максимуме
  (32 фактора × 1000/300/200) = **8000** ровно, `recommend_fields_response` (60 полей) = **8000**,
  детерминированы, проходят `screen_content(kind="assistant")` → `OK`; короткий ответ (145)
  не изменён; `object_status`, `simplify_aql(FAIL)`, `generate_hypothesis`,
  `with_agent_attribution`, `needs_context`, `tool_denied` на больших входах — ≤ 8000 и `OK`.

### P3 (прошлые, точечные) — ЗАКРЫТЫ / ПРИНЯТЫ

- **spent clamp** (`policy.py:122-125`): `spent(700_000)` из `(599_999, 9_999)` → `(600_000,
  10_000)`, исходный не мутирован; `spent(-5)` → 0; `spent(1<<60)` → 600_000; объект снова
  проходит `model_validate`.
- **resultRef NaN/Inf** (`contracts.py:123-125`): `nan`, `inf`, `-inf` → `ValidationError`;
  конечный `float` (1.5) — принят.
- **user content ≤ 4000** (`contracts.py:355-359`): `(user, 4000)` OK, `(user, 4001)` отказ,
  `(assistant, 8000)` OK, `(assistant, 8001)` отказ.
- **`available_actions(..., is_owner=True)`** (`policy.py:226-243`) — default оставлен осознанно
  (3-аргументный вызов в неизменяемой пробе Verifier). **Принято как P3 при условии для H-04/H-05:**
  сервисный слой обязан всегда передавать серверно вычисленный `is_owner` (владелец сессии =
  `Identity.user_id`) и не полагаться на дефолт; `authorize`/Apply-путь остаётся авторитетной
  проверкой владения. Зафиксировать тестом H-04/H-05 для не-владельца.

## Issues

### P0 — нет.

### P1-2 (BLOCKER) — общий матчер пропускает множественное число и цифровые суффиксы сильных ключей

**Файлы/строки:** `backend/app/modules/copilot/redaction.py:64-76` (`_STRONG_SUFFIXES` — только
ед. ч.: `password`, `passwd`, `secret`, `token`, `pwd`, …), `:77-117` (`_NON_SENSITIVE_SUFFIXES`),
`:118-138` (`_KEY_PREFIXES`), `:139-141` (`_SENSITIVE_CONTAINS` — точное слово), `:168-185`
(`_is_sensitive_identifier`: `compact.endswith(suffix)` на `:179` и `word in _SENSITIVE_CONTAINS`
на `:185`). Все проверки — строгий `endswith`/равенство слова, поэтому `s`/`es`/цифра в конце
ломает совпадение; исключение сделано только для `credentials` (plural явно в списке).

**Сценарий отказа (production):** аналитик вставляет JSON/конфиг/выгрузку с ключами во
множественном числе или с нумерацией — `{"passwords": {"admin": "hunter2"}}`,
`{"tokens": ["abc123def456"]}`, `{"secrets": "…"}`, `{"apiKeys": ["…"]}`,
`{"accessTokens": [...]}`, `{"clientSecrets": "…"}`, `{"signingKeys": "…"}`, `{"jwtSecrets": "…"}`,
`{"encryptionKeys": "…"}`, `{"privateKeys": "…"}`, `{"webhookSecrets": "…"}`, `{"password1":
"hunter2"}` / `password1=hunter2`, `{"Password1": "Hunter2!"}`, `{"dbPassword1": "hunter2"}`,
`{"token1": "…"}`, `{"secret1": "…"}`, `{"apiKey1": "…"}`, `{"passwds": "hunter2"}`,
`{"pwds": "hunter2"}`. `screen_content` возвращает строку **без изменений и без 422** во всех
3 kind → секрет уходит сырым в `copilot.messages.content` (append-only, 180 дней) /
`copilot.suggestions.body`. Нарушение §0.7/OQ-06 («секреты … пары пароль/токен/ключ → 422
`COPILOT_SECRET_REJECTED` (не сохраняется)»).

**Точное воспроизведение (собственный скрипт R10, все 3 kind → `OK`, строка не изменена):**

```text
OK <= {"passwords": "hunter2"}          OK <= {"Passwords": "hunter2"} / {"PASSWORDS": "hunter2"}
OK <= {"tokens": "abc123def456"}        OK <= {"accessTokens": ["abc123def456"]}
OK <= {"refreshTokens": "abc123def456"} OK <= {"apiKeys": ["abc123def456"]}
OK <= {"secrets": "abc123def456"}       OK <= {"clientSecrets": "abc123def456"}
OK <= {"signingKeys": "abc123def456"}   OK <= {"jwtSecrets": "abc123def456"}
OK <= {"encryptionKeys": "abc123def456"} OK <= {"privateKeys": "abc123def456"}
OK <= {"webhookSecrets": "abc123def456"}
OK <= {"password1": "hunter2"} / password1=hunter2 / {"Password1": "Hunter2!"} / {"dbPassword1": "hunter2"}
OK <= {"token1": "abc123def456"}        OK <= {"secret1": "abc123def456"}
OK <= {"apiKey1": "abc123def456"}       OK <= {"passwds": "hunter2"} / {"pwds": "hunter2"}
```

Для контраста ед. ч. и `credentials` ловятся: `{"password": "hunter2"}`, `{"token": "…"}`,
`{"apiKey": …}`, `{"credentials": "abc123def456"}` → `SECRET`.

**Конкретный фикс:**
1. В `_is_sensitive_identifier` нормализовать каждое слово перед проверкой: срезать хвостовые
   цифры (`word.rstrip("0123456789")`), затем свести регулярное мн. ч. (`…ies`→`…y`, `…es`/`…s`→
   основа) и проверять `_STRONG_SUFFIXES`/`_SENSITIVE_CONTAINS`/`_RU_SENSITIVE` уже по основе
   (слово-уровнево для последнего слова и для contains-слов). Так `passwords`, `password1`,
   `tokens`, `secrets`, `signingKeys`, `apiKeys`, `dbPassword1` становятся сильными.
2. Не сломать benign-контроли: `{"maxTokens": 50}`, `{"maxToken": 50}`, `{"tokenCount": 5}`,
   `{"tokenLimit": 100}`, `{"passwordPolicy": "strict"}`, `{"passwordLength": 12}`,
   `{"apiKeyCount": 3}`, `{"apiKeyHeader": "X-API-Key"}`. Для этого: (а) расширить
   `_NON_SENSITIVE_SUFFIXES` метаданными `expiresat`, `changedat`, `createdat`, `updatedat`
   (или проверять их до strong-суффикса по основе `*At`); (б) считать счётными префиксы
   `max|min|total|count|num|number` перед `token(s)`; (в) убрать `public` из `_KEY_PREFIXES`
   (см. P2-2); (г) добавить `auth`/`app` в `_KEY_PREFIXES` (`authKey`, `appKey` сейчас проходят).
3. Регресс-тесты в `test_m12_core.py`: все формы выше × 3 kind → `CopilotSecretRejected`;
   benign `maxTokens`/`maxToken`/`tokenCount`/`passwordPolicy` — `OK` без изменений.

### P2 (advisory, не блокеры)

1. **P2-1 — экранированные разделители `\=`/`\:` не ловятся** (`redaction.py:30` `_SEPARATOR =
   re.compile(r"[:=]")`, `:188-206` `_key_before` не пропускает `\\`, `:275-277` `_variants` снимает экран
   только с кавычек). Из 56 must-secret форм 3 ещё проходят во всех 3 kind:
   `password\=hunter2`, `password\: hunter2`, `password\=\"hunter2\"`; также
   `password\ =\ hunter2`, `apiKey\=abc123`, `dbPassword\:hunter2` → `OK`. В §P1-1 прошлого
   evidence эти формы не перечислялись (экранирование `=`/`:` — искусственное), поэтому P2, не
   блокер. Фикс: добавить `\\` в `_KEY_TRAIL_SKIP`/`_VALUE_SKIP`-логику `_key_before` или
   вариант `text.replace("\\=", "=").replace("\\:", ":")` в `_variants`; тест.
2. **P2-2 — новые ложные 422 общего матчера (Verifier P2 подтверждён; НЕ блокер).** Все 3 kind
   отклоняют: `oauth: google`, `OAuth: Authorization Code`, `authorization: required` (compact
   `oauth`/`authorization` оканчиваются на `auth`/…, `_STRONG_SUFFIXES` `:74`, `endswith` `:179`);
   `{"maxToken": 50}` (ед. ч. `maxTokens` — OK); `{"publicKey": "ssh-rsa AAAA"}` (`public` в
   `_KEY_PREFIXES` `:128`); `{"secretSanta": "Bob"}`, `{"secretExpiresAt": 1790000000}`,
   `{"passwordExpiresAt": 1790000000}`, `{"passwordChangedAt": "2026-01-01"}`
   (`_SENSITIVE_CONTAINS` `:139-141,185`); `ключ: значение`, `Пароль: обязателен`,
   `пароль: забыли` (`_RU_SENSITIVE` + значение-слово); `Note: token: budget`. При этом 77
   базовых benign-фраз (включая `{"tokenExpiresAt": …}`, `{"tokenCount": 5}`,
   `{"apiKeyCount": 3}`, `{"publicKeyFingerprint": …}`, `author: Ivan Petrov`,
   `authentication: required`) — `OK` без изменений.
   **Решение: P2 advisory, не блокер** — ни одна из фраз не пропускает секрет, сообщение не
   сохраняется и не искажается (просто 422 «уберите секрет»), базовый benign-набор и все
   обязательные контроли брифа проходят. Фикс (рекомендация): проверять strong-суффикс по
   последнему слову (`words[-1] in strong`), а не `compact.endswith`, чтобы `oauth` ≠ `auth`;
   вынести `max|min|total|count` и `*at`-метаданные в исключения; убрать `public` из
   `_KEY_PREFIXES`; регресс-тесты на перечисленные benign-фразы.

### P3 (advisory, не блокеры)

1. **P3-1 — `available_actions(..., is_owner=True)`** (`policy.py:226-243`): default остаётся
   fail-open; принято при условии, что H-04/H-05 всегда передают серверный `is_owner` (см. выше).
2. **P3-2 — literal-null/empty маскируются, а не остаются неизменными:** `screen_content`
   вызывает `redact_text(text)` по исходному тексту (`redaction.py:332`), поэтому `apiKey = null`
   → `apiKey=***`, `password = ""` → `password=***`, `{"password": ""}` → `{"password": "***"}`
   (без 422; `{"apiKey": null}` не меняется). Для H-04/UI: текст меняется, но утечки/отказа нет.
3. **P3-3 — остаточные синонимы/необычные обёртки вне закрытых списков** (`redaction.py:64-141`):
   проходят сырыми `{"dbPass": "hunter2"}`, `{"tokenValue": "abc123def456"}`,
   `{"apiKeyValue": …}`, `{"decryptionKey": …}`, `{"passphrase": …}`, `{"salt": …}`,
   `{"accessKeyId": "AKIAIOSFODNN7EXAMPLE"}`, `{"pw": "hunter2"}`, `{"authKey": …}`, `{"appKey": …}`,
   `’password’: ’hunter2’` (одинарные типографские кавычки — `_WRAPPER_OPENERS` `:52` ждёт `‘`
   слева и `’` справа), `password -> hunter2`, `password → hunter2`, `password is hunter2`,
   `password：hunter2` / `password＝hunter2` / `токен：abc123` (полноширинные разделители),
   `password\u200b: hunter2` (zero-width), `` `password`: hunter2 ``, `**password**: hunter2`,
   `{password}: hunter2`. Это синонимы/искусственные формы вне согласованного набора H-01 §5.4
   (P3 по дизайну); при желании — расширить списки/добавить нормализацию разделителей и
   markdown-обёрток.
4. **P3-4 — `Bearer OAuth2` → 422** (`redaction.py:249-265`): цифра в значении — цена защиты
   `bearer abc123`; `Bearer OAuth/OpenID/AuthToken/GraphQL/gRPC/Keycloak` и короткие строчные
   `Bearer abcdef` — `OK` (прошлый P3-6/8 закрыт/принят).
5. **P3-5 — `_fit_limit` режет хвост** (`templates.py:13-17`): при переполнении теряются
   последние строки/атрибуция (`with_agent_attribution` `:216-217` может срезать подпись, если
   тело уже 8000). Детерминированно и безопасно, но для `explain_relevance` строка `Источник:`
   может исчезнуть; при желании — бюджет на строку/фактор.
6. **P3-6 — дублирование/мелочи в `redaction.py`:** `"rules"` дважды в `_NON_SENSITIVE_SUFFIXES`
   (`:99` и `:103`), `_KEY_TRAIL_SKIP = _VALUE_SKIP` — алиас (`:32`), кортежи суффиксов вместо
   `frozenset` (линейный перебор ~50 строк на разделитель — по перфу ок). На читаемость/перф не
   влияет.
7. **P3-7 — `agents.py:66-67`** порядок дублей `(version, createdAt, id)` без изменений
   (наблюдение прошлого ревью; зафиксировать правило в H-04).
8. **P3-8 — `screen_content('{"password": "***"}')` → 422** (замаскированное значение `***` не
   в `_LITERALS`): это согласуется с прежним поведением и не является регрессией, но H-04 не
   должен повторно прогонять `screen_content` по уже замаскированному тексту.

## /interrogate — 10x / malformed / обходы

- **Перф (собственный R10, 4000/8000 символов, max из 3):** максимум **33.3 мс**
  (`bearer "` + 3990 `a`), 22.6 мс (`a: null ` ×500), 19.5 мс (literal-heavy), 16 мс
  (кавычки/ключи), 15.8 мс (`=` ×4000), 14.3 мс (ключи+мусор), `dbPassword=` ×360 — 0.5 мс,
  `\"password\":` ×250 — 0.4 мс. Квадратичной деградации/ReDoS нет (вложенных квантификаторов
  в новых паттернах нет; `_has_sensitive_pair` — O(#разделителей × 100)). `classify` 4k — 29.7 мс.
- **Malformed/обходы:** `\"`-экранирование и двойное экранирование — 422; вложенный JSON — 422;
  значения в кавычках с пробелами/юникодом/`\n` — 422; `password: null hunter2`,
  `password: null\nhunter2`, `password: "null"; hunter2` — 422 (legacy-добивка после
  `_without_literal_values`); `password: [hunter2]` → 422; `password: null`, `""`, `" "` — не 422
  (не секрет); обходы множественного числа/нумерации — P1-2; `oauth:`/`maxToken`/`publicKey` и
  пр. — ложные 422 (P2-2); `->`/полноширинный разделитель/zero-width/markdown — P3-3.
- **Идемпотентность/PII:** `screen_content(screen_content(x))` стабильна на 4 benign/PII
  образцах (IP/домен/username/UUID → `***`, повтор не меняет); benign JSON (`passwordPolicy`,
  `maxTokens`, `status=OPEN`, русский текст с `—`) не изменяется.
- **Фиксы без регрессий:** `TitleText` не мутирует валидные значения; `CLIENT` digest=None
  согласован с `0047:149-154`; `_fit_limit` не меняет короткие ответы и детерминизм;
  `spent` клампит и валидируется; `NaN/Inf` отклоняются; `user` DTO ≤ 4000.

## Что не проверялось

- Реальный Postgres/RLS/definer, SQL-probes `0047`, HTTP/OpenAPI/`generated.ts`, UI, purge CLI,
  полный гейт `scripts/test.ps1 -DbTests -E2E`, remote CI — вне среза H-03.
- `list_copilot_agents` с реальной SQL-сессией — как и в прошлом ревью: код + проба Verifier
  (R2, 1195 проверок, FAILURES=0); собственный fake-session не переписывался.
- Произвольные имена полей вне эвристик (`mything=secret` и т.п.) — по дизайну H-01 §5.4 не
  гарантируются; P1-2 — это не произвольные имена, а мн. ч./нумерация тех же сильных слов.
