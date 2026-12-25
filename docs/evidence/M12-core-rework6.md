# M12 H-03 REWORK round 6 — glued lowercase ключи + numeric token-счётчики

- **База реворка:** `m12-03-core @ a9f9775f3df6820ac3562cbf290cd61a1b041631` (история не переписана).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **`main` / `m12-integration`:** не тронуты (`main = f0d87f3`, `m12-integration = f58331e`), merge не выполнялся.
- **Вход:** `docs/evidence/M12-core-rework5-verify.md` (Verifier round 6 BLOCKED: P1 регрессия glued
  lowercase, P2 `{"tokens": 5}`).
- **Файлы Reviewer/Verifier** (`m12_core_verify_probe.py`, `M12-core-rework5-verify.md`,
  `M12-H-03-rereview.md`) не изменялись (`git diff --exit-code a9f9775 -- ...` → **0**).

## Изменённые файлы

- `backend/app/modules/copilot/redaction.py` — glued-lowercase суффиксы, plural-нормализация,
  numeric token-счётчики.
- `backend/tests/test_m12_core.py` — регресс-тесты (386 → 426 тестов).
- `docs/evidence/M12-core-rework6.md` — этот файл.

## Что добавлено

### P1 — glued lowercase ключи
- `_STRONG_SUFFIXES` пополнены `passphrase`, `pw` (exact-word `{"pw": …}`).
- `_normalize_word`: при отсутствии кандидата в словаре возвращает общий сингуляризованный
  кандидат (`jwtsecrets`→`jwtsecret`, `passwds`→`passwd`, `tokens`→`token`, `credentials`→`credential`),
  сохраняя словарные формы (`expires`, `access`, `status` и т.п.).
- В `_is_sensitive_words` после whole-word/key/contains проверок добавлено:
  - `_GLUED_STRONG_SUFFIXES = (passphrase, password, passwd, credential, secret, token, pwd)`:
    `compact = "".join(words)` (нормализованные слова) оканчивается на суффикс при непустом префиксе
    (`len(compact) > len(suffix)`) → секрет:
    `dbpassword`, `userpassword`, `adminpassword`, `servicepassword`, `rootpassword`, `mypassword`,
    `jwtsecret`, `appsecret`, `consumersecret`, `signingsecret`, `mytoken`, `mysecret`,
    `oauthclientsecret`, `myaccesstoken`, `jwtsecrets`→`jwtsecret`, `mypassphrase`, `passphrase`,
    `mypwd`;
  - короткий `pass` — только с префиксом из `_PASS_PREFIXES` (`db,user,admin,root,service,my,oauth,
    client,app,master,signin,login,smtp,ftp,ssh,wifi,proxy,ldap,mail,account,access,secret`):
    `dbpass`, `userpass` → 422; `compass: north`, `bypass: enabled` → benign;
  - `{"pw": …}` — exact word `pw` → 422.
- Benign не сломаны: `oauth: google`, `OAuth: Authorization Code`, `publicKey`, `maxToken`,
  `secretSanta`, `*ExpiresAt`, `tokenType`, `passwordPolicy`, `tokenCount`, `authentication: required`,
  `password policy`, `token budget`, `ключ: значение`, `Пароль: обязателен` — OK и `output == input`.

### P2 — numeric token-счётчики
- `_key_has_plural_tokens(raw_key)`: сырой идентификатор содержит слово `tokens`
  (`tokens`, `*_tokens`, `*Tokens`, `promptTokens`), после нормализации/цифр.
- `_value_is_numeric(text, index)`: значение (quoted или bare) после `strip()` матчится
  `[+-]?(?:\d+(?:\.\d+)?|\.\d+)`.
- В `_has_sensitive_pair`: если ключ чувствителен, но это plural-tokens ключ и значение числовое —
  секрет не срабатывает. Поэтому `{"tokens": 5}`, `tokens: 5`, `tokens = 5.5`,
  `{"tokens": "5"}`, `promptTokens: 42`, `{"prompt_tokens": 5, "completion_tokens": 5}`,
  `{"prompt_tokens": 5, "completion_tokens": 10, "total_tokens": 15}` → OK и `output == input`;
  `{"tokens": "abc"}`, `tokens=abc123` → 422; `{"token": 5}` остаётся 422 (singular token);
  `maxTokens`/`maxToken`/`tokenCount` уже benign.

## TDD RED → GREEN (фактические exit codes)

- **RED** (новые тесты добавлены; для прогона временно возвращён `redaction.py` из `a9f9775`):
  `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 1**:
  `36 failed, 390 passed, 1 warning in 3.62s` (glued lowercase формы + numeric token-счётчики).
- **GREEN:**
  - `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 0**:
    `426 passed, 1 warning in 0.99s` (warning — внешний `StarletteDeprecationWarning`).
  - `uv run --directory backend python tests/probes/m12_core_verify_probe.py` → **exit 0**:
    `TOTAL CHECKS=1195 FAILURES=0`, `ALL PROBES PASSED`.

## Проверки (фактические exit codes)

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `426 passed, 1 warning in 0.99s` |
| G2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1195 FAILURES=0`; `ALL PROBES PASSED` |
| G3 | `uv run --directory backend python <m12-03-rw6-mini.py>` (свой мини-скрипт, все 3 kind) | **0** | `MINI CHECKS=294 FAILURES=0`: 29 glued/plural/escaped + 19 регресс-секретов → 422; 8 numeric-tokens + benign-список → `output == input`; literal-null → без 422; перф ≤ 28.7 мс |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G7 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| G8 | `git diff --exit-code f58331e..HEAD -- <замороженные: field_onboarding.py, importing.py, hunting/review_service.py, modules/agents, modules/harness, 0047_copilot_schema.py>` | **0** | пустой diff |
| G9 | `git diff --exit-code a9f9775 -- backend/tests/probes/m12_core_verify_probe.py docs/evidence/M12-core-rework5-verify.md docs/evidence/M12-H-03-rereview.md` | **0** | файлы Verifier/Reviewer не изменялись |
| G10 | `DENYLIST_TERMS=<синтетический canary> node scripts/denylist-scan.mjs --require-all backend/app/modules/copilot backend/tests/test_m12_core.py` | **0** | `DENYLIST PASS: 0 hits; 1 term(s) across 10 text file(s).` |

Перф `contains_secret` на 8k-входах (мини-скрипт): `bearer `×1140 — 4.6 мс; `api`+пробелы — 4.5 мс;
`"`×8000 — 4.6 мс; `a=b;`×2000 — 27.5 мс; `ab:cd `×1300 — 28.7 мс; `a`×8000 — 1.8 мс;
`password=null;`×500 — 11.1 мс; `dbpassword=abc123 `×470 — 0.1 мс; `{"prompt_tokens": 5},`×380 — 19.8 мс.
Все ≤ ~29 мс (лимит брифа ≤ 50 мс).

## Остаточные риски

- `Bearer OAuth2` и `authorization: required` по-прежнему 422; английские `token: <слово>`
  (`Note: token: budget`) не фильтруются по значению (сохранение `passwd=x`/`pwd=x`/`token: abcdef`).
- `{"token": 5}` (singular) — 422 осознанно; numeric-benign только для plural `tokens`/`*_tokens`/`*Tokens`.
- Синонимы/обфускации вне согласованного набора H-01 §5.4 (`tokenValue`, `wrappingKey`, `dataKey`,
  `passphrase` теперь ловится, `salt`, `’password’`, `password -> …`, полноширинные разделители) — P3.
- `screen_content('{"password": "***"}')` → 422 (повторный прогон уже замаскированного текста;
  H-04/H-05 вызывают `screen_content` один раз на входе).
- `available_actions(..., is_owner=True)` default не менялся (совместимость с неизменяемой пробой
  Verifier); H-04/H-05 обязаны передавать `is_owner` явно.
- `OBSERVATION duplicate ordering` (`agents.py`) — не FAIL, вне реворка.
- `scripts/test.ps1 -DbTests -E2E`, remote CI, CLEAN/Verifier/Reviewer — вне этого реворка.
