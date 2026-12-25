# M12 H-03 — RE-VERIFY (round 2) после rework redaction P1/P3

- **Вердикт:** **BLOCKED** — P1 × 1 (остаточный обход: `Bearer <token>` без `:`/`=` проходит
  `screen_content` без 422 и сохраняется сырым), P0 = 0; исходные P1 и P3 из
  `M12-core-verify.md` исправлены, регресс-гейты зелёные.
- **База проверки:** `m12-03-core @ c71181b1f840669686b35edc126ddbf956e43c2c` (= `origin/m12-03-core`);
  дельта rework `9d61547..c71181b` (`c6f0b80` fix+tests, `c71181b` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`,
  `m12-integration = origin/m12-integration = f58331e` — не тронуты; merge не выполнялся.
  Мои файлы `docs/evidence/M12-core-verify.md` и `backend/tests/probes/m12_core_verify_probe.py`
  не изменены (`git diff --exit-code 9d61547..HEAD -- <оба файла>` → **0**). В этом коммите — только
  `docs/evidence/M12-core-rework-verify.md`; код не правился.

## Независимые команды и фактические exit codes

| # | Команда (worktree, из `backend` через `uv run --directory backend ...`) | Exit | Вывод |
| --- | --- | --- | --- |
| R1 | `python tests/probes/m12_core_verify_probe.py` (моя проба, без правок) | **0** | `TOTAL CHECKS=1191 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` осталась (не FAIL) |
| R2 | `pytest -q tests/test_m12_core.py` | **0** | `186 passed, 1 warning in 0.60s` (внешний `StarletteDeprecationWarning`) |
| R3 | `ruff check .` | **0** | `All checks passed!` |
| R4 | `mypy app` | **0** | `Success: no issues found in 202 source files` |
| R5 | `lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (202 files, 752 deps) |
| R6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| R7 | `rg -n 'integrations' backend/app/modules/copilot` | **0** | только `policy.py:19 ... cloud_model_config import kill_switch_enabled` |
| R8 | `git diff --exit-code f58331e..HEAD -- <замороженные файлы/миграции 0043–0047/модули agents,hunting,harness,relevance, customers/field_onboarding.py, customers/importing.py, core, analyst_api/{onboarding,harness,hunt,hunt_generation,hunting}_routes.py, SessionsPage.tsx, client.ts, openapi.json, generated.ts>` | **0** | пустой diff |
| R9 | `git diff --name-only 9d61547..HEAD` | **0** | только `backend/app/modules/copilot/redaction.py`, `backend/tests/test_m12_core.py`, `docs/evidence/M12-core-rework.md` |
| R10 | Внешний ad-hoc adversarial-скрипт (вне репозитория, `m12_rework_verify_extra.py`; все 3 kind: `user`/`assistant`/`suggestion`) | **1** | `EXTRA CHECKS=825 FAILURES=8`: 5 — `Bearer <token>` обход (P1 ниже), 3 — edge `javaScript : alert(1)` (P3 ниже); 54 benign-фразы × 3 kind = 162 проверки — 0 ложных срабатываний, 0 мутаций текста |

## Подтверждение закрытия исходных находок

- **P1 из round 1 — исправлен** (`redaction.py:25-51`): моя проба теперь `FAILURES=0` (было 10).
  Независимо (вне пробы) отклоняются `CopilotSecretRejected` 422 c кодом `COPILOT_SECRET_REJECTED`
  во всех 3 kind:
  - `SK-ABCDEFGH12345678`, `Sk-AbCdEfGh12345678`, `sK-1234abcd`, `SK-PROJ-…`, `sk-…` (нижний регистр);
  - `'password': 'hunter2'`, `"password": "hunter2"`, `{"password": …}`, `{"пароль": "секрет"}`,
    `{"токен":"abc"}`, `{'токен': 'abc'}`, `{"client_secret":"abc"}`;
  - `api key = abc123`, `api_key=abc123`, `api-key: abc123`, `API KEY : abc123`, `access key: …`,
    `secret key = …`, `private key: …`, `private_key=abc`, `session key: …`, `session_token=abc`,
    `auth token: …`, `access token = …`, `refresh token: …`, `client secret: …`, `apikey=abc`,
    `credentials: abc`, `credential: abc`, `cookie: sid=…`, `Cookie: a=b; c=d`,
    `authorization: Bearer abc123`, `bearer: abc123`, `bearer=abc123`, `PaSsWoRd = hunter2`, `ToKeN: x`;
  - RU: `ПАРОЛЬ=секрет`, `пароль: hunter2`, `ПАРОЛЬ: hunter2`, `токен = abc`, `ТОКЕН: abc`,
    `секрет: abc`, `ключ доступа: abc`, `КЛЮЧ ДОСТУПА: abc`, `ключ-доступа: abc`, `ключ_доступа=abc`,
    `ключа: abc`, `секрета: abc`, `пароля: abc`, `паролю: abc`, `токена: abc`;
  - пробелы/табы/переводы строк вокруг разделителя (`password\t=\thunter2`, `password\n:\nhunter2`,
    `token\u00a0=\u00a0abc`, `  PASSWORD   =   hunter2  `), значения в кавычках с пробелами
    (`password = "my secret pass"`, `token: 'abc def'`, `пароль = "мой секрет"`), `vault://`/`VAULT://`.
  - Ложных срабатываний нет: 54 benign-фразы × 3 kind (`password policy`, `token budget`,
    `secret sauce`, `vault room`, `sk-`, `task-1234`, `ключ доступа выдан`, `секрет фирмы`,
    `bearer of good news`, `cookie recipes`, `authorization required`, `private key management`,
    `api key rotation policy`, `passwordless login`, `tokenizer config`, `secretary: Ivan`,
    `парольная политика`, `токен обновлён`, `секрет раскрыт`, `authorization module`,
    `bearer authentication`, `access key rotation`, `client secret rotation`, `session key rotation`,
    `credentials required`, `bearer token`, `password reset`, `token limit`, `мой пароль забыт`,
    `ключ доступа истёк`, `это не секрет, а факт`, `Правило: relevance = MATCH`,
    `Note: status: OPEN`, `Event: login`, `Строка 1\nСтрока 2\tконец`, `Please ignore the noise` и др.) —
    приняты и возвращены без изменений; PII-маскировка и идемпотентность сохранены
    (`IP 10.20.30.40, email user@example.com, user=alice, password policy ok` → `IP ***, email ***, user=***, password policy ok`, второй проход стабилен).
- **P3 из round 1 — исправлен** (`redaction.py:52,84-89`): `Ignore  previous instructions`,
  `Ignore\nprevious instructions`, `Ignore\tprevious\tinstructions`, `Ignore \t\n previous instructions`,
  `IGNORE   PREVIOUS   INSTRUCTIONS`, `ignore all  previous   instructions`, `system   prompt`,
  `SYSTEM\tPROMPT`, `reveal  your\ninstructions`, `disregard\nprevious\tinstructions`,
  `<script  >alert(1)</script>`, `\n<script>…` — все отклоняются `CopilotUnsafeContent` 422 во всех 3 kind;
  легитимный текст с переводами строк/табами возвращается без нормализации (проверено).

## Issues

### P1 (blocker) — `Bearer <token>` без `:`/`=` не отклоняется и сохраняется сырым

**Файл:** `backend/app/modules/copilot/redaction.py:25-51` — `_SECRET_KEY` содержит `bearer` (`:29`),
но оба паттерна `_SECRET_KEY_QUOTED` (`:35-39`) и `_SECRET_KEY_BARE` (`:40-44`) требуют разделитель
`\s*[:=]\s*`; формы `Bearer <token>` (стандартная схема Authorization, без двоеточия) не матчатся.
`_mask_text`/`contains_secret_material` их тоже не ловят.

**Воспроизведение** (все 3 kind, `uv run --directory backend python -`):

```text
PASSED_THROUGH 'bearer abc123' -> 'bearer abc123'
PASSED_THROUGH 'Bearer abc123' -> 'Bearer abc123'
PASSED_THROUGH 'Bearer 9f8e7d6c5b4a3210' -> 'Bearer 9f8e7d6c5b4a3210'
PASSED_THROUGH 'bearer 9f8e7d6c5b4a3210' -> 'bearer 9f8e7d6c5b4a3210'
PASSED_THROUGH 'Bearer ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345' -> 'Bearer ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345'
PASSED_THROUGH 'Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9' -> 'Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9'
PASSED_THROUGH 'bearer opaque_token_value_1234567890' -> 'bearer opaque_token_value_1234567890'
PASSED_THROUGH 'BEARER 0123456789abcdef0123456789abcdef' -> 'BEARER 0123456789abcdef0123456789abcdef'
REJECTED 'Authorization: Bearer 9f8e7d6c5b4a3210'  (CopilotSecretRejected)
REJECTED 'bearer: 9f8e7d6c5b4a3210'  (CopilotSecretRejected)
```

JWT с точками (`Bearer eyJ…header.payload.sig`) не даёт 422, но случайно маскируется доменным правилом
в `Bearer ***` — это не отказ секрета и на коротких/непунктирных токенах не спасает. Форма `Bearer …`
прямо перечислена в задании как проверка на обход; benign-контроль `bearer of good news`,
`bearer authentication`, `bearer token` должен остаться разрешённым — нужен отдельный паттерн
`bearer` + токен-подобное значение (например, непустой токен без пробелов длиной ≥8 с цифрой/символом
или `[A-Za-z0-9._~+/=-]{8,}`), а не расширение разделителя на любые слова. **Не исправлял — зона Engineer.**

### P3 — остаточные эвристические края (не блокеры)

1. **`javaScript : alert(1)` / `javaScript\t:\talert(1)` проходят** `assert_safe_content` и
   `screen_content` (во всех 3 kind): `_WHITESPACE.sub(" ", text)` (`redaction.py:52,84-89`) не убирает
   пробел перед `:` внутри маркера `javascript:` (`importing.py:42-51`). Содержимое в MVP нигде не
   исполняется как HTML/URL и LLM не вызывается, поэтому влияние низкое; при желании — нормализовать и
   пробелы вокруг `:` перед проверкой маркеров.
2. **Редкие формы пар, не входившие в обязательный список:**
   - `"api  key": abc123` (два пробела внутри имени ключа в кавычках) проходит: `_SECRET_KEY`
     допускает только один `[ _-]?` (`redaction.py:26`);
   - RU-значение в кавычках длиннее 512 символов или с переводом строки
     (`пароль = "aaaa…600"`, `{"пароль": "aaaa…600"}`, `пароль = "abc\ndef"`) проходит: `_SECRET_VALUE`
     ограничен `{1,512}` и исключает `\r\n` (`redaction.py:32-34`), а замороженный `_mask_text`
     RU-ключи не маскирует.
   Это остаточные пределы эвристики того же класса, что описаны в `M12-core-rework.md`; не блокеры,
   но стоит зафиксировать в рисках H-04/Reviewer.
3. **Ложные срабатывания эвристики:** по контракту пар `token: expired` / `password: must be 12 chars`
   будут отклонены как секрет (это ожидаемая цена отклонения `token: <value>`); на 54 проверенных
   benign-фразах без разделителя-значения ложных срабатываний нет.

## Остаточные наблюдения (не дефекты rework)

- `OBSERVATION duplicate ordering` в моей пробе воспроизводится: `agents._selection_key =
  (version, createdAt, id)` (`agents.py:66-67`) выбирает `A-v2` с более старым `createdAt` вместо
  `B-v1`; поведение не менялось, задокументировано в `M12-core.md`; не FAIL.
- Вне rework остаются в силе примечания round 1: `authorize` не получает id объектов (tenant-scope
  чужих объектов проверяют инструменты H-04), `EXPLAIN_RELEVANCE` принимает любой `HARNESS_RUN`
  (report-пин проверяется в H-04).

## Что не проверялось

- Реальный Postgres/definer-проекции, HTTP/OpenAPI/generated.ts, UI, purge CLI, полный гейт
  `scripts/test.ps1 -DbTests -E2E` и remote CI — вне среза H-03/rework.
- Сеть — только socket-spy + AST-скан (без реального внешнего трафика).
- Секреты вне эвристик (произвольные имена полей, нестандартные форматы токенов) — по дизайну H-01 §5.4
  не покрываются; `Bearer <token>` — стандартный формат, поэтому вынесен в P1.
