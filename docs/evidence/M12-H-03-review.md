# M12 H-03 — двухосевой ревью ядра Copilot (`/code-review` + `/interrogate`)

- **Вердикт: BLOCK** — **P0 = 0, P1 = 1, P2 = 4 (advisory), P3 = 10 (advisory)**.
  Блокер один: `screen_content`/`contains_secret` пропускают без 422 реалистичные формы пар
  ключ→значение (camelCase-ключи `accessToken`/`refreshToken`/`clientSecret`/…, экранированный
  JSON `{\"password\": \"hunter2\"}`, ключи в фигурных/угловых/квадратных кавычках) — секрет
  сохраняется сырым в `copilot.messages.content` (нарушение §0.7 / OQ-06 / H-03 «пары
  ключ→значение (EN/RU, кавычки/JSON)»).
- **Ветка / HEAD:** `m12-03-core` @ `d825b6923b0b8d4153ab954a54e7a97229e3c245`
  (= `origin/m12-03-core`), база `m12-integration @ f58331ec8fb6c92073199e578c9968e555da75ab`.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = origin/main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`,
  `m12-integration = origin/m12-integration = f58331e` — не тронуты; merge не выполнялся; код не
  правился. В коммит добавлен только `docs/evidence/M12-H-03-review.md`. Мои проверочные скрипты —
  вне репозитория (`%TEMP%\opencode\review_m12_h03_indep.py`, `review_m12_h03_indep2.py`).

## Независимые команды и фактические exit codes

| # | Команда (worktree) | Exit | Ключевой вывод |
| --- | --- | --- | --- |
| R1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `230 passed, 1 warning in 0.67s` (внешний `StarletteDeprecationWarning`) |
| R2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1191 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` воспроизводится (не FAIL) |
| R3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| R4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| R5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| R6 | `git grep -nE 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' -- backend/app/modules/copilot` | **1** | 0 совпадений (ожидаемо) |
| R7 | `git grep -n integrations -- backend/app/modules/copilot` | **0** | только `policy.py:19 ... cloud_model_config import kill_switch_enabled` |
| R8 | `git diff --name-only f58331e..d825b69` | **0** | ровно 18 файлов: `modules/copilot/*`, `tests/test_m12_core.py`, `tests/probes/m12_core_verify_probe.py`, `docs/evidence/M12-core*.md`; замороженные файлы и `0043–0047` не затронуты |
| R9 | `git rev-parse HEAD origin/m12-03-core main origin/main m12-integration origin/m12-integration` | **0** | `HEAD = origin/m12-03-core = d825b69`; `main/origin/main = f0d87f3`; `m12-integration/origin/m12-integration = f58331e` |
| R10 | собственный адверсариальный скрипт №1 (секреты/benign/Bearer/перф/интенты/контракты/policy/PII) | **0** | см. разделы ниже: 24 формы прошли без 422 (21 — пары ключ→значение, 2 — Bearer с переводом строки, 1 — `PAROLE: abc`), техника с точкой → `NEEDS_CONTEXT`, заголовок `"   "` принят, `build_context_ref(CLIENT).digest != None`, шаблоны 48 968 / 41 205 символов |
| R11 | собственный скрипт №2 (сырой `resultRef` NaN, перф 8k, доп. формы) | **0*** | `raw resultRef {'x': nan}`, `json.dumps(allow_nan=False)` падает; перф ≤ 30 мс; `Basic …`, `password%3D…` проходят (*скрипт упал на 3-м 8k-входе из-за лишнего символа в самом скрипте; остаток выполнен отдельным `python -c`, exit 0) |

## Проверено и подтверждено (без замечаний)

- **Egress/изоляция:** R6/R7 — 0 сетевых импортов; единственный импорт из `integrations` —
  `kill_switch_enabled` (`policy.py:19`, чистая функция, принимает переданный `env`);
  `cloud_model_adapter` не импортируется; `probe`-файл в `backend/tests/probes/` pytest'ом не
  собирается (имя без `test_`, `testpaths=["tests"]`, top-level код под `if __name__ == "__main__"`),
  побочных эффектов при импорте нет, ruff его проверяет.
- **Policy (ось 1/2):** default-deny; все 16 запрещённых инструментов → `DENY forbidden_class`
  при любой роли/агенте; `class_mismatch`/`unknown_tool`; `actorRole` только из `Identity.roles`
  (dual-role `ANALYST+REVIEWER` с `actorRole=REVIEWER` на `generate_hypothesis` → `DENY role_denied`);
  `agentRole` сужает toolset (`hunt_planner`+`generate_hypothesis` → `DENY`; `field_mapper`+
  `explain_relevance` → `DENY`; `None`≡`copilot` — совпадает с `BUILTIN_TOOL_ALLOWLIST` сегодня);
  `actorId`/`customerId` → `out_of_scope`; kill-switch `COPILOT_KILL_SWITCH` → `STOP kill_switch`
  при `env=None` (читает `os.environ` в момент вызова) и уважает переданный `env={}`;
  `MODEL_EGRESS_KILL_SWITCH` → `STOP egress_kill_switch` только для `generate_hypothesis`;
  бюджет `usedToolCalls >= 4` / `elapsedMs >= 10000` → `STOP`; решение — ровно 6 полей.
  Трактовка `draft_note` для всех `COPILOT_CHAT_ROLES` согласуется с `APPLY_ROLES["NOTE"]` и
  OQ-05(A) — приемлемо (не блокер).
- **Intents:** приоритет H-01 §4 совпадает с порядком `_RULES` (`intents.py:44-117`); `classify`
  чистая/детерминированная; инъекции дают `UNKNOWN`/0 tool-call; `tools` — только константы;
  нормализация `lower/ё→е/whitespace`; `NEEDS_CONTEXT` → `tools=()`. Техника `T1059.001` с `?`,
  `,`, `)` извлекается; `T1059.0010`, `T1059.001.2`, `T12345` отклоняются (см. P2-1 про точку).
- **Redaction — производительность (ось 2):** ReDoS не найден. Худшие из ~30 конструкций на
  4000 (user) / 8000 (assistant) символах (повторы `bearer `, `api`+пробелы, кавычки, незакрытые
  кавычки/«», `token:`×N, `password=`×N, `sk-`+4000, `vault://`+4000, кириллица+пробелы,
  JSON-скобки): максимум **≈30 мс** на 8k (`bearer `×1140 — 26.4 мс, `api`+8000 пробелов —
  28.4 мс, кавычки 8k — 29.5 мс); `classify` на 4000 символов «упрости »×500 — 29 мс. Квадратичной
  деградации нет (вложенных квантификаторов в паттернах нет).
- **Redaction — benign/PII/идемпотентность:** 27 benign-фраз (`password policy`, `token budget`,
  `bearer of good news`, `Bearer $TOKEN`, `Bearer <token>`, `Bearer JWT`, `OAuth 2.0 bearer
  tokens`, `java script basics`, `api gateway`, `api-key rotation policy`, `{"accessToken": null}`,
  «сессионный токен», «ключ шифрования» и др.) — приняты без изменений; `Bearer Keycloak` — OK;
  маскировка IPv4/IPv6/email/домена/username/UUID/event name работает, `screen_content` идемпотентна
  на замаскированном тексте; порядок длина→секрет→маска→unsafe соблюдён; коды 422 корректны.
- **Контракты:** frozen+`extra="forbid"` на входах, `extra="forbid"` на выходах; `Digest64`
  совпадает с `DIGEST_CHECK`; `AgentKey` совпадает с `AGENT_KEY_CHECK`; `ContextKind`/`TargetKind`/
  `SuggestionStatus` совпадают с `0047`; закрытые `target_ref`/`body` для 7 видов + лимиты
  `resultRef` (4096 B / глубина 8 / 128 / 256 узлов / строка 2000; 2001 → отказ) и `body` 65536 B;
  `Copilot*` имена не конфликтуют с legacy (`MessageOut`, `ChatMessageIn`, `ThreadOut`,
  `AgentSessionOut` живут в `field_onboarding.py`/`agents/sessions.py`, в `copilot/contracts.py`
  отсутствуют); `CopilotMessageOut` 32 toolCalls / 16 suggestions; `CopilotSessionOut.retentionDays`
  Literal[180].
- **Agents/retention/errors/templates:** `list_copilot_agents` — `copilot` первым, затем роли в
  порядке `COPILOT_CAPABLE_ROLES`; фильтры `APPROVED` + `role in COPILOT_CAPABLE_ROLES` +
  `definition_enabled` (отсутствие toggle = enabled); `log_parser`/`intel_ingest_triager`/
  `PROPOSED`/disabled отсекаются; `require_customer_access` до SQL (`list_definitions` и
  `definition_enabled` изолируют по `[customer_id]`); `displayName` ≤ 120 совпадает с
  `guardrails.MAX_NAME=120`; `retention.expires_at` = +180d (aware/naive/граница года);
  16 доменных ошибок — подклассы `ValidationError(422)/ForbiddenError(403)/NotFoundError(404)/
  ConflictError(409)` с кодами H-01 §2.3.
- **Тесты:** 50 test-функций (230 параметризованных кейсов) не тавтологичны: негативы по
  контрактам/policy/redaction/agents есть, canary не эхом; пробел покрытия — ровно обходные формы
  P1-1 (camelCase и экранированные ключи) и точка после техники (P2-1).

## Issues

### P0 — нет.

### P1-1 (BLOCKER) — `screen_content`/`contains_secret` пропускают пары ключ→значение в реалистичных сериализациях

**Файлы/строки:**
- `backend/app/modules/copilot/redaction.py:26-33` (`_SECRET_KEY`: многословные ключи только
  через `_JOIN = (?:\s|[_-])+`, нет camelCase), `:38-42` (`_SECRET_KEY_QUOTED`: только прямые
  `"…"`/`'…'`, без `\"` и без `“…”`/`«…»`/`[…]`), `:43-47` (`_SECRET_KEY_BARE` + lookbehind
  `(?<![A-Za-zА-Яа-яЁё0-9])` на `:39/:44` блокирует суффикс `Token`/`Secret` внутри
  camelCase-идентификатора), `:55-60`, `:86-95` (`contains_secret`).
- Переиспользуемые хелперы так же слепы: `backend/app/modules/customers/field_onboarding.py:220-230`
  (`_SECRET_NAMES` — только одиночные/`api[_-]?key`/`private[_-]?key`; `_SECRET_JSON` только
  прямые кавычки), `backend/app/modules/hunting/review_service.py:59-62` (`\b(?:…|token)\s*[:=]`).

**Сценарий отказа (production):** аналитик вставляет в чат фрагмент JSON/лога с OAuth-ответом
IdP или конфигом вида `{"accessToken": "eyJ…"}`, `{"refreshToken": "…"}`,
`{"clientSecret": "…"}`, `{"authToken": "…"}`, `{"sessionToken": "…"}`, `{"secretKey": "…"}`
или экранированный JSON из лог-сообщения `{\"password\": \"hunter2\"}`. `screen_content`
возвращает строку **без изменений** (не 422): секрет уходит в `copilot.messages.content`
(append-only, retention 180 дней) / `copilot.suggestions.body`. Нарушены §0.7 («секреты …
пары пароль/токен/ключ → 422 `COPILOT_SECRET_REJECTED` (не сохраняется)»), OQ-06 и требование
H-03 «пары ключ→значение (EN/RU, кавычки/JSON)».

**Точное воспроизведение (независимый скрипт R10, все строки вернулись `OK` без исключения):**

```text
OK  <= {"accessToken": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc"}
OK  <= {"refreshToken": "9f8e7d6c5b4a3210deadbeefcafebabe"}
OK  <= {"clientSecret": "s3cr3t-value-1234567890"}
OK  <= {"authToken": "abc123def456"}
OK  <= {"sessionToken": "abc123def456"}
OK  <= {"secretKey": "abc123def456"}
OK  <= accessToken=abc123def456 / refreshToken: abc123def456 / clientSecret: abc123def456
OK  <= {\"password\": \"hunter2\"}   /   \"password\":\"hunter2\"
OK  <= “password”: “hunter2”         /   «password»: «hunter2»
OK  <= [password] = hunter2          /   [password]: hunter2
```

Для контраста `{"apiKey": …}` и `{"privateKey": …}` отклоняются (их ловит `api[_-]?key` /
`private[_-]?key` из `_SECRET_NAMES` с необязательным разделителем), `access_token=…` /
`client_secret: …` / `refresh_token=…` / `Authorization: Basic …` — тоже `SECRET` (422).
То есть дыра именно в camelCase-составных именах и в не-прямых/экранированных обёртках ключа.

**Конкретный фикс:**
1. В `redaction.py:_SECRET_KEY` добавить camelCase-варианты составных имён (или сделать
   разделитель необязательным и снять lookbehind для суффиксов): `access(?:[ _-]*)?token`,
   `refresh(?:[ _-]*)?token`, `auth(?:[ _-]*)?token`, `session(?:[ _-]*)?(?:key|token)`,
   `client(?:[ _-]*)?secret`, `secret(?:[ _-]*)?key`, `access(?:[ _-]*)?key`, с `re.IGNORECASE`;
   тот же набор продублировать в `_SECRET_KEY_QUOTED` (один источник — собрать оба паттерна из
   одной константы).
2. В `_SECRET_KEY_QUOTED`/`_SECRET_KEY_BARE` допустить экранированные и типографские обёртки
   ключа: `\\?["']`, `“…”`, `«…»`, `„…“`, `[…]` (симметричная пара через backreference или
   нормализация `text.replace('\\"','"')` перед проверкой); либо проверять дополнительно
   нормализованную копию `contains_secret(text.replace('\\"','"'))`.
3. Добавить в `test_m12_core.py` параметризованные регресс-тесты на все формы выше (все 3 kind →
   `CopilotSecretRejected`, canary не эхом) и benign-контроли рядом (`{"accessToken": null}`,
   «access token rotation», «секрет фирмы» — остаются `OK`).

### P2 (advisory, не блокеры)

1. **P2-1 — техника с точкой в конце предложения не извлекается** (`intents.py:38`,
   `_TECHNIQUE_RE = r"(?<![a-z0-9])t[0-9]{4}(?:\.[0-9]{3})?(?![0-9.])"`).
   `classify("Какие поля под T1059.001.", CLIENT)` → `NEEDS_CONTEXT`, `technique_id=None`
   (ожидалось `RECOMMEND_FIELDS` + `T1059.001`); с `?`, `,`, `)` работает; в `REPORT`-контексте
   `technique_id` тоже теряется. Причина: lookahead `(?![0-9.])` считает точку конца предложения
   частью версии. Фикс: `(?![0-9]|\.[0-9])` (блокирует `T1059.0012` и `T1059.001.2`, но не
   `T1059.001.`); регресс-тест на точку/вопросительный знак/скобку.
2. **P2-2 — `TitleText` принимает пробельный заголовок, а `0047` — нет** (`contracts.py:76`;
   `0047_copilot_schema.py:137-138` `ck_copilot_sessions_title CHECK (char_length(btrim(title))
   BETWEEN 1 AND 120)`). `CopilotSessionCreateIn(title="   ")` и `CopilotSessionPatchIn(title=" ")`
   проходят валидацию DTO, но `INSERT/UPDATE` упадёт на CHECK (500 вместо 422). Фикс: валидатор
   `if not value.strip(): raise ValueError("title must not be blank")` (или
   `StringConstraints(strip_whitespace=True, min_length=1, max_length=120)`).
3. **P2-3 — `build_context_ref(kind="CLIENT")` прикрепляет digest, которого не ждёт схема**
   (`contracts.py:203-231`, digest считается/прикрепляется на `:230-231`; ср. `CopilotContextRef
   (kind="CLIENT").digest is None`). По `0047_copilot_schema.py:149-154` для `CLIENT`
   `context_digest` обязан быть `NULL`. Если H-04 возьмёт `context.digest` из builder'а (а тесты
   `test_m12_core.py:109-111 _ctx("CLIENT")` уже так и делают), запись сессии упадёт на
   `ck_copilot_sessions_context`. Плюс два разных представления одного CLIENT-ref (`digest=None`
   vs `digest=<sha>`). Фикс: в `build_context_ref` не прикреплять digest для `CLIENT` (или
   запретить `digest` на `CLIENT` в `CopilotContextRef`); согласовать `_ctx("CLIENT")` в тестах.
4. **P2-4 — шаблоны ответов не ограничены `MAX_ASSISTANT_CONTENT=8000`** (`templates.py:65-101`
   `explain_relevance_response`, `:104-123` `recommend_fields_response`). На валидных по
   контракту максимумах (`CopilotRelevanceExplainOut`: 32 фактора × `explanation` 1000 +
   `evidenceValue` 300 + `evidenceField` 200; 60 полей инвентаря) рендер даёт **48 968** и
   **41 205** символов — это больше лимита `assistant` 8000 (`contracts.py:32`,
   `0047_copilot_schema.py:227-228`), т.е. turn H-04 упадёт на `screen_content`/CHECK вместо
   честного усечённого ответа. Фикс: ограничить число строк/длину в шаблонах (обрезка с «…» до
   `MAX_ASSISTANT_CONTENT` или явная доменная ошибка) + тест на максимумах контракта.

### P3 (advisory, не блокеры)

1. **P3-1 — `CopilotMessageBudget.spent` обходит границы полей** (`policy.py:122-128`):
   `model_copy(update=…)` не валидирует, `spent(700_000)` даёт `elapsedMs=1_300_000` при
   `le=600_000` и `usedToolCalls=10_001` при `le=10_000`. Авторизацию не ломает (`authorize`
   сравнивает `>=` → `STOP`), но объект выходит из объявленного контракта. Фикс: собирать через
   `CopilotMessageBudget(...)`/`model_validate` или клампить.
2. **P3-2 — fail-open дефолт `available_actions(..., is_owner: bool = True)`** (`policy.py:227-243`):
   забытый `is_owner=` у не-владельца вернёт `["APPLY","DISCARD"]` для любого `PROPOSED`
   (наблюдалось: `available_actions(("ANALYST",), "NOTE", "PROPOSED") == ["APPLY","DISCARD"]`).
   Apply-путь проверяет владение отдельно, но helper авторизации лучше сделать
   `is_owner: bool` обязательным keyword-only.
3. **P3-3 — `resultRef` принимает `NaN`/`Infinity`** (`contracts.py:88-121`, `:110-111`):
   `float("nan")`/`inf` проходят `_bounded_result_ref`; сырой `.resultRef` сохраняет `nan`,
   `json.dumps(..., allow_nan=False)` падает (Postgres `jsonb` такой JSON не примет → 500 при
   записи), а `model_dump(mode="json")` молча превращает в `None` (несогласованность с
   `suggestion_content_digest`/размером). Фикс: в `walk` отклонять `float` с `not math.isfinite`.
4. **P3-4 — `CopilotMessageOut.content` не учитывает роль** (`contracts.py:327`): для
   `role="user"` принимается 5000 символов, тогда как `0047_copilot_schema.py:229-230`
   (`ck_copilot_messages_user_len`) требует ≤ 4000. Фикс: `model_validator`, ограничивающий
   `role == "user"` до `MAX_USER_CONTENT` (выход зеркалит БД, но инвариант стоит держать в DTO).
5. **P3-5 — дублирование логики agent-toolset** (`policy.py:207-212` инлайнит
   `COPILOT_ROLE_TOOLSETS.get(...)`, `agents.py:126-129` `agent_tool_allowed` делает то же;
   ветка `agentRole in (None, "copilot")` в `authorize` не вызывает `agent_tool_allowed`, а
   опирается на совпадение `COPILOT_TOOL_ROLES` с `BUILTIN_TOOL_ALLOWLIST`, которое сегодня
   выполняется). Риск дрейфа при добавлении инструмента: переиспользовать `agent_tool_allowed`
   в `authorize` и выводить оба allowlist'а из одной таблицы.
6. **P3-6 — ложные 422 Bearer-эвристики** (`redaction.py:65-76`): `Bearer OAuth`, `Bearer OAuth2`,
   `Bearer OpenID`, `Bearer AuthToken`, `Bearer IDToken`, `Bearer GraphQL`, `Bearer gRPC` → 422
   `COPILOT_SECRET_REJECTED` (подтверждено; `Bearer Keycloak` — OK). Не секреты; обычный текст не
   затронут. Рекомендация: смешанный регистр считать признаком токена только при длине ≥12
   и/или наличии цифры/символа.
7. **P3-7 — перенос строки между `Bearer` и токеном** (`redaction.py:48-53`, `[ \t\u00a0]*`):
   `Bearer\nabc123`, `Bearer\r\n9f8e7d6c5b4a3210` проходят; `Authorization: Bearer\n…` всё равно
   отклоняется парой ключ→значение. Замена `[ \t\u00a0]*` на `\s*` на benign-контролях не
   сказывается.
8. **P3-8 — короткие чисто строчные «токены» после Bearer** (`redaction.py:65-76`): `Bearer
   abcdef`, `bearer abcdefghijkl`, `Bearer mytokenvalue` проходят — осознанный компромисс с
   benign `bearer token`/`bearer authentication` (задокументирован в `M12-core-rework2.md`).
9. **P3-9 — `Because java script: it is fun` → `CopilotUnsafeContent`** (`redaction.py:118`,
   кандидат `_WHITESPACE.sub("", text)` склеивает `java script:` в `javascript:`). Цена закрытия
   whitespace-обфускации; принято как компромисс.
10. **P3-10 — приоритет дублей определений `(version, createdAt, id)`** (`agents.py:66-67`):
    при дублях роли побеждает больший `version`, даже если его `createdAt` старее (в пробе —
    `A-v2` старее `B-v1`). Детерминированно, но продуктовое правило «новейшее» стоит
    зафиксировать в H-04; при смешении naive/aware `createdAt` сравнение упадёт `TypeError`
    (в БД `timestamptz` — aware).

## /interrogate — что ломается при 10x / malformed

- **10x вход (8000 символов, повторы/кавычки/пробелы):** regex'ы redaction и `classify` —
  линейные/квадратичные без катастрофического backtracking, максимум ≈30 мс (R10/R11). При
  потоке сообщений это приемлемо; таймаутов/квадратичной деградации не обнаружено.
- **Malformed input:** пустой/пробельный `content` — Pydantic `min_length=1` пропускает `"   "`
  (согласуется с БД `char_length BETWEEN 1 AND 8000`, т.е. не 500); `title="   "` — P2-2;
  `resultRef` с NaN/Inf — P3-3; неизвестный `agentKey`/`target_kind`/`toolClass`/`targetKind` —
  fail-closed (`ValidationError`/`role_denied`); `context` с лишними/чужими колонками — отказ;
  `Bearer` с незакрытой кавычкой — 422 без зависания.
- **Отказ/rollback:** `authorize` без `identity`/`request` → `ValueError`; kill-switch
  приоритетнее forbidden class; бюджет исчерпан → `STOP`, не исключение; `spent` не мутирует
  исходный объект (проверено тестами/пробой).
- **Совместимость с `0047`:** поля/коды/лимиты `ContextKind`, `TargetKind`, `SuggestionStatus`,
  `Digest64`, `AgentKey`, `content` 8000/4000 в основном совпадают; расхождения — P2-2 (title
  btrim), P2-3 (CLIENT digest), P3-4 (user content в output-DTO).

## Что не проверялось

- Реальный Postgres/RLS/definer-проекции и SQL-probes `0047` (БД не поднималась), HTTP/OpenAPI/
  `generated.ts`, UI, purge CLI, полный гейт `scripts/test.ps1 -DbTests -E2E`, remote CI — вне
  среза H-03 / вне этого ревью.
- `list_copilot_agents` с реальной SQL-сессией: проверены код (`agents.py`, `definitions.py`) и
  прогон независимой пробы Verifier (`R2`: fake-session, 1191 проверок, FAILURES=0); собственный
  fake-session не переписывался.
- Секреты вне эвристик (произвольные имена полей, URL-encoding `password%3Dhunter2`,
  `password -> hunter2`, `Basic …` без ключа) — по дизайну H-01 §5.4 не покрываются; для
  camelCase/экранированных пар это не «произвольные имена», а прямое нарушение §0.7 → P1-1.
