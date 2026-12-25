# M12 H-03 REWORK — P1 (redaction: case/quoted/space secrets) + P3 (whitespace unsafe)

- **База реворка:** `m12-03-core @ 9d61547131466441a21b255a07b237200488e1a6` (поверх `f58331e`), история не переписана.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **`main` / `m12-integration`:** не тронуты (`main = f0d87f3`, `m12-integration = origin/m12-integration = f58331e`).
- **Вход:** `docs/evidence/M12-core-verify.md` (Verifier BLOCKED: P0=0, P1×1, P3 whitespace), проба
  `backend/tests/probes/m12_core_verify_probe.py` (не редактировалась).

## Изменённые файлы

- `backend/app/modules/copilot/redaction.py` — только copilot-слой; замороженные
  `hunting/review_service.py`, `customers/field_onboarding.py`, `customers/importing.py` не менялись.
- `backend/tests/test_m12_core.py` — регресс-тесты (было 149 тестов → стало 186: +19 секретных форм,
  +14 benign-контролей, +1 idempotency уже маскированного текста, +4 whitespace-unsafe, плюс
  существующие параметризованные наборы).
- `docs/evidence/M12-core-rework.md` — этот файл.

## Что изменено в `redaction.py`

1. **`sk-`:** паттерн `\bsk-[A-Za-z0-9_-]{4,}` теперь `re.IGNORECASE` (`SK-…`/`Sk-…` ловятся;
   `sk-` без значения и `task-1234` по-прежнему разрешены).
2. **Пары «ключ → значение» (`_SECRET_KEY_BARE` и `_SECRET_KEY_QUOTED`, `re.IGNORECASE`):**
   - ключи EN: `password`, `passwd`, `pwd`, `secret`, `token`, `api[ _-]?key`, `apikey`,
     `access[ _-]?key`, `secret[ _-]?key`, `private[ _-]?key`, `auth[ _-]?token`,
     `access[ _-]?token`, `refresh[ _-]?token`, `client[ _-]?secret`, `session[ _-]?(key|token)`,
     `authorization`, `bearer`, `cookie`, `credential(s)`;
   - ключи RU (с `re.IGNORECASE`): `пароль`/`пароля`/`паролю`, `токен(а)`, `секрет(а)`,
     `ключ(а)` + опционально `[ _-]?доступа`;
   - ключ опционально в одинарных/двойных кавычках (`'password': 'hunter2'`,
     `{"пароль": "секрет"}`, `{"токен":"abc"}`, `"api_key": "..."`);
   - разделитель `:` или `=` с произвольными пробелами вокруг (`Password = hunter2`,
     `  PASSWORD   =   hunter2  `, `API-KEY : abc123`, `api key = abc123`);
   - непустое значение: в кавычках (до 512 символов, включая пробелы) или без кавычек
     (до 512 символов, до пробела/запятой/`;`/`}`/`]`/кавычки);
   - ключ не срабатывает без разделителя+значения: `password policy`, `token budget`, `secret sauce`,
     `vault room`, `sk-`, `task-1234`, `ключ доступа выдан`, `парольная политика`, `токен обновлён`,
     `секрет раскрыт`, `authorization module`, `bearer authentication`, `api key rotation policy`,
     `private key management` остаются разрешёнными и неизменными.
3. **`vault://`, `sk-…`, `contains_secret_material`, `_mask_text`** — сохранены как раньше (компенсация
   case/quote/space форм в copilot-слое, без правок замороженных модулей).
4. **P3 (`assert_safe_content`):** перед проверкой маркеров `importing.assert_safe_content` текст
   нормализуется `re.sub(r"\s+", " ", text)`; `Ignore  previous instructions`,
   `Ignore\nprevious instructions`, табы и смешанные пробелы/переводы строк → `CopilotUnsafeContent` 422.
   Возвращаемый `screen_content` текст не меняется (нормализация только для проверки).
5. Комментарий-заголовок `# ruff: noqa: RUF001` — для русских ключевых слов в regex (lint-директива).

## TDD RED → GREEN (фактические exit codes)

- **RED (до фикса `redaction.py`, новые тесты уже добавлены):**
  `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 1**:
  `15 failed, 171 passed, 1 warning in 1.72s`
  (падали: `SK-…`, `Sk-…`, `'password': 'hunter2'`, `{"пароль": "секрет"}`, `{"токен":"abc"}`,
  `api key = abc123`, `API KEY = …`, `access/secret/private key = …`, `bearer = …`, 4 whitespace-unsafe).
  Проба Verifier до фикса: `uv run --directory backend python tests/probes/m12_core_verify_probe.py` →
  **exit 1**, `TOTAL CHECKS=1182 FAILURES=10` (6 secret + 4 unsafe).
- **GREEN (после фикса):**
  - `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 0**:
    `186 passed, 1 warning in 0.58s` (warning — внешний `StarletteDeprecationWarning`).
  - `uv run --directory backend python tests/probes/m12_core_verify_probe.py` → **exit 0**:
    `TOTAL CHECKS=1191 FAILURES=0`, `ALL PROBES PASSED`.

## Проверки (фактические exit codes)

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `186 passed, 1 warning in 0.58s` |
| G2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1191 FAILURES=0`; `ALL PROBES PASSED` |
| G3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| G5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G6 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений (сетевых импортов/токенов нет) |
| G7 | `git diff --exit-code f58331e -- <замороженные файлы: 0043–0047, cloud_model_adapter.py, vault_writer.py, modules/agents, modules/hunting, modules/harness, field_onboarding.py, importing.py, router.py>` | **0** | 0 изменений замороженных файлов |
| G8 | `git diff --name-status 9d61547` (до коммита) | **0** | только `M backend/app/modules/copilot/redaction.py`, `M backend/tests/test_m12_core.py` (+ новый evidence) |
| G9 | egress/static-секция пробы Verifier (`probe_egress_static`, внутри G2) | **0** | `attempts == []`, AST-проверки без сетевых импортов/динамических вызовов |
| G10 | `DENYLIST_TERMS=<синтетический canary> node scripts/denylist-scan.mjs --require-all backend/app/modules/copilot/redaction.py backend/tests/test_m12_core.py docs/evidence/M12-core-rework.md` | **0** | `DENYLIST PASS: 0 hits; 1 term(s) across 3 text file(s).` |

## Остаток рисков / замечания

- **OBSERVATION пробы (не FAIL, вне P1/P3):** `OBSERVATION duplicate ordering: picked A-v2 (v2,
  older createdAt) over B-v1 (newer createdAt)` — выбор при дублях роли остаётся по
  `(version, createdAt, id)` (задокументировано в M12-core.md); поведение не менялось.
- Детекция секретов эвристическая: ключи вне закрытого списка (например, произвольное имя поля
  `mything=secret`) или секреты без разделителя/известного префикса не ловятся — как и в H-01 §5.4;
  для не-ключевых токенов остаются `sk-…`, `vault://`, `contains_secret_material`.
- Значение без кавычек длиннее 512 символов или с пробелами (без кавычек) матчится по первому
  непустому токену — этого достаточно для отказа 422; ложные срабатывания на benign-фразах без
  разделителя проверены (14 контролей + контроли пробы).
- `scripts/test.ps1 -DbTests -E2E` не запускался (pure-срез, только новые/изменённые файлы copilot+тесты);
  remote CI и CLEAN/Verifier/Reviewer — вне этого реворка.
