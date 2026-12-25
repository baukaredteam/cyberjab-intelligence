# M12 H-03 — FINAL VERIFY (round 3) после rework2: Bearer + P3 edges

- **Вердикт:** **READY** — P0 = 0, P1 = 0, P2 = 0; остаточные края — P3 advisory (не блокеры,
  см. ниже). Все обязательные формы секретов → 422, все обязательные benign-контроли → приняты и
  возвращены без изменений, регресс-гейты зелёные.
- **База проверки:** `m12-03-core @ e5fad74d022c33fea8ced2c742ae42e8d1950274` (= `origin/m12-03-core`);
  дельта rework2 `f7c25f3..e5fad74` (`b6ce346` fix+tests, `e5fad74` evidence).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **Границы:** `main = f0d87f3df21ad7b9926101d1c778780e7b66cc67`,
  `m12-integration = origin/m12-integration = f58331e` — не тронуты; merge не выполнялся.
  Мои файлы (`tests/probes/m12_core_verify_probe.py`, `M12-core-verify.md`,
  `M12-core-rework-verify.md`) не изменены (`git diff --exit-code f7c25f3..HEAD -- <3 файла>` → **0**).
  В этом коммите — только `docs/evidence/M12-core-final-verify.md`; код не правился.

## Независимые команды и фактические exit codes

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Вывод |
| --- | --- | --- | --- |
| F1 | `python tests/probes/m12_core_verify_probe.py` (моя проба, без правок) | **0** | `TOTAL CHECKS=1191 FAILURES=0`; `ALL PROBES PASSED`; `OBSERVATION duplicate ordering` осталась (не FAIL) |
| F2 | `pytest -q tests/test_m12_core.py` | **0** | `230 passed, 1 warning in 0.63s` (внешний `StarletteDeprecationWarning`) |
| F3 | `ruff check .` | **0** | `All checks passed!` |
| F4 | `mypy app` | **0** | `Success: no issues found in 202 source files` |
| F5 | `lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (202 files, 752 deps) |
| F6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| F7 | `rg -n 'integrations' backend/app/modules/copilot` | **0** | только `policy.py:19 ... cloud_model_config import kill_switch_enabled` |
| F8 | `git diff --exit-code f58331e..HEAD -- <замороженные: 0043–0047, cloud_model_adapter.py, vault_writer.py, relevance/engine.py, modules/{agents,hunting,harness}, customers/{field_onboarding,importing}.py, analyst_api/{onboarding,harness,hunt,hunt_generation,hunting}_routes.py, SessionsPage.tsx, client.ts, core, openapi.json, generated.ts>` | **0** | пустой diff |
| F9 | `git diff --name-only f7c25f3..HEAD` | **0** | только `backend/app/modules/copilot/redaction.py`, `backend/tests/test_m12_core.py`, `docs/evidence/M12-core-rework2.md` |
| F10 | Внешний ad-hoc скрипт round 2 (`m12_rework_verify_extra.py`, вне репозитория; все 3 kind) | **0** | `EXTRA CHECKS=840 FAILURES=0` (до фикса было 8 FAIL: 5 Bearer + 3 `javaScript :`) |
| F11 | Новый внешний скрипт round 3 (`m12_rework2_verify_extra.py`, вне репозитория; все 3 kind) | **0** | `ROUND3 CHECKS=471 FAILURES=0`: 63 секретные формы × 3 kind → 422 `COPILOT_SECRET_REJECTED`; 14 unsafe × 3 kind → 422 `COPILOT_UNSAFE_CONTENT`; 80 benign × 3 kind → приняты и не изменены (`out == text`) |

## Перепроверка прошлых находок (закрыты)

- **Bearer-схема (P1 round 2) — исправлена** (`redaction.py:48-83,95`): во всех 3 kind отклоняются
  `bearer abc123`, `Bearer abc123`, `Bearer 9f8e7d6c5b4a3210`, `bearer opaque_token_value_1234567890`,
  `Bearer ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345`, `BEARER 0123456789abcdef0123456789abcdef`,
  `Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc`, `Bearer «redacted 16 chars»`,
  `Bearer «redacted 36 chars»`, `Bearer 'abc'`, `Bearer "abc"`, `Bearer “abc”`,
  `Bearer\t9f8e…`, `Bearer  9f8e…`, `Bearer\u00a0abc123`, `Bearer: abc123`, `bearer = abc123`.
  Benign `bearer of good news`, `Bearer of good news`, `bearer token`, `Bearer token`,
  `bearer authentication`, `Bearer authentication`, `bearer authentication module` — приняты без
  изменений. `Authorization: Bearer\n9f8e7d6c5b4a3210` и `Authorization:\nBearer 9f8e…` тоже → 422.
- **P3 round 2 — исправлены**: `javaScript : alert(1)`, `javaScript\t:\talert(1)`,
  `javaScript\u00a0:\u00a0alert(1)`, `java  script : alert(1)` → `CopilotUnsafeContent` 422 (все 3 kind;
  возвращаемый текст легитимных сообщений не нормализуется — 80 benign × 3 kind `out == text`,
  включая `Строка 1\nСтрока 2\tконец`). `"api  key": abc123`, `api  key = abc123`, `api\tkey: abc123`,
  `api\nkey: abc123`, `api--key=abc`, `secret  key = abc`, `access\tkey: abc`, `session  token: abc`,
  `auth  token: abc` → 422. `пароль = "<600 символов>"`, `{"пароль": "<600 символов>"}`,
  `пароль = "abc\ndef"`, `{"токен": "abc\ndef"}`, `'токен': 'abc\ndef'` → 422.
- **Без регрессий:** все прежние формы (`SK-…`/`Sk-…`/`sK-…`, `sk-…`, `vault://`/`VAULT://`,
  `'password': 'hunter2'`, `{"пароль": "секрет"}`, `{"токен":"abc"}`, `api key = abc123`, `api_key=…`,
  `api-key: …`, `access key: …`, `secret key = …`, `private key: …`, `cookie: …`, `credential(s): …`,
  `session key: …`, RU-пары `пароль: …`/`токен = …`/`секрет: …`/`ключ доступа: …`, табы/переводы
  строк/NBSP вокруг разделителя, значения в кавычках с пробелами) — 63 формы × 3 kind, все 422.
  Ложных срабатываний на 80 benign-фразах × 3 kind нет (включая `password policy`, `token budget`,
  `ключ доступа выдан`, `секрет фирмы`, `bearer of good news`, `cookie recipes`,
  `authorization required`, `private key management`, `Bearer $TOKEN`, `Bearer <token>`,
  `Bearer {token}`, `Bearer JWT`, `Bearer Token`, `Bearer Keycloak`, `OAuth 2.0 bearer tokens`,
  `java script basics`, `Строка 1\nСтрока 2\tконец` и др.); PII-маскировка и идемпотентность сохранены
  (проверено пробой F1 и round-2 скриптом F10).

## Issues

### P0 — нет. P1 — нет. P2 — нет.

### P3 (advisory, не блокеры; обоснование — края теоретические/конфликтуют с benign-контролями)

1. **Перевод строки между `Bearer` и токеном** (`redaction.py:48-53`): `_BEARER_CANDIDATE` допускает
   между схемой и значением только `[ \t\u00a0]*`, поэтому `Bearer\nabc123`,
   `Bearer\r\nabc123`, `bearer\n9f8e7d6c5b4a3210` проходят сырыми (во всех 3 kind). Реалистичный
   `Authorization: Bearer\n…` / `Authorization:\nBearer …` отклоняется парой ключ→значение (проверено);
   без префикса `Authorization` перенос строки внутри заголовка — искусственный край. При желании —
   заменить `[ \t\u00a0]*` на `\s*`; на benign-контролях (`bearer of good news` и т.п.) это не скажется.
2. **Короткие чисто строчные «токены» после Bearer** (`redaction.py:65-76`): `Bearer abcdef`,
   `bearer abcdefghijkl`, `Bearer mytokenvalue` проходят (`len < 20`, нет цифр/символов/заглавных
   внутри). Это прямо конфликтует с benign-контролями (`bearer token`, `bearer authentication`
   состояли бы из таких же слов); реальные токены — длиннее/смешанные/с цифрами/`sk-`/`vault://`.
   Осознанный компромисс, задокументирован в `M12-core-rework2.md:77-79`.
3. **Ложные срабатывания новой Bearer-эвристики на camelCase/цифровых словах** (`redaction.py:65-76`):
   `Bearer OAuth`, `Bearer OAuth2`, `Bearer OpenID`, `Bearer AuthToken`, `Bearer IDToken`,
   `Bearer camelCase`, `Bearer AccessToken`, `Bearer GraphQL`, `Bearer gRPC` → 422
   `COPILOT_SECRET_REJECTED` (смешанный регистр/цифра после Bearer). Это не секреты и не входили в
   обязательный benign-набор; обычный текст (80 фраз × 3 kind) не затронут. Рекомендация на будущее
   (не блокер): ужесточить правило смешанного регистра (например, только при длине ≥12 и наличии
   цифры/символа) либо принять как цену защиты.
4. **`Because java script: it is fun` → `CopilotUnsafeContent`** (`redaction.py:118`): кандидат
   `_WHITESPACE.sub("", text)` склеивает «java script:» в маркер `javascript:`. Цена закрытия
   whitespace-обфускации `java script : alert(1)`; фраза искусственная, в MVP текст не исполняется
   как HTML/URL и LLM не вызывается.

## Остаточные наблюдения (не дефекты rework)

- `OBSERVATION duplicate ordering` в моей пробе воспроизводится (`agents.py:66-67`: ключ
  `(version, createdAt, id)` выбирает `A-v2` с более старым `createdAt` вместо `B-v1`), не FAIL,
  поведение не менялось.
- Вне rework: tenant-scope чужих объектов проверяют инструменты H-04 (`authorize` не получает id
  объектов); `EXPLAIN_RELEVANCE` принимает любой `HARNESS_RUN` — report-пин проверяется в H-04.

## Что не проверялось

- Реальный Postgres/definer-проекции, HTTP/OpenAPI/generated.ts, UI, purge CLI, полный гейт
  `scripts/test.ps1 -DbTests -E2E` и remote CI — вне среза H-03/rework.
- Сеть — только socket-spy + AST-скан (без реального внешнего трафика).
- Секреты вне эвристик (произвольные имена полей, нестандартные форматы токенов) — по дизайну H-01 §5.4
  не покрываются; для Bearer-схемы остаточные края вынесены в P3 advisory выше.
