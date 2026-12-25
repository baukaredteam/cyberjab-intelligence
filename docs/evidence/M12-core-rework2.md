# M12 H-03 REWORK round 2 — P1 `Bearer <token>` + P3 (js whitespace, `api  key`, длинные/newline quoted values)

- **База реворка:** `m12-03-core @ f7c25f3114c5064bec4f5751e138b07ce863ac03` (история не переписана).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- **`main` / `m12-integration`:** не тронуты (`main = f0d87f3`, `m12-integration = f58331e`), merge не выполнялся.
- **Вход:** `docs/evidence/M12-core-rework-verify.md` (Verifier re-verify BLOCKED: P1×1 Bearer без `:`/`=`,
  P3: `javaScript : alert(1)`, `"api  key": abc123`, RU quoted-значения >512/newline).
- **Проба Verifier** `backend/tests/probes/m12_core_verify_probe.py` **не редактировалась**.

## Изменённые файлы

- `backend/app/modules/copilot/redaction.py` (только copilot-слой; замороженные `review_service.py`,
  `field_onboarding.py`, `importing.py` не менялись).
- `backend/tests/test_m12_core.py` (186 → 230 тестов: +22 параметра секретов × 3 kind, +17 benign-фраз,
  +5 whitespace/unsafe-кейсов).
- `docs/evidence/M12-core-rework2.md` — этот файл.

## Что изменено в `redaction.py`

1. **`Bearer <token>` без разделителя (P1):**
   - `_BEARER_CANDIDATE`: `\bbearer\b` + необязательный `[:=]` + значение:
     в кавычках/ёлочках/«лапках» (`"…"`, `'…'`, `«…»`, `“…”`, до 10000 символов) либо токен без пробелов;
   - `_looks_like_bearer_token`: значение в кавычках/ёлочках — любое непустое; без кавычек —
     токен-подобное: длина ≥4 и (есть цифра ИЛИ символ `_ - . / + = ~` ИЛИ длина ≥20 ИЛИ смешанный
     регистр с заглавной внутри слова); `len < 4` — не токен;
   - `contains_secret` вызывает `_has_bearer_token(text)`.
   - Ловится: `bearer abc123`, `Bearer abc123`, `Bearer 9f8e7d6c5b4a3210`, `bearer opaque_token_value_…`,
     `Bearer ghp_…`, `Bearer eyJ…`, `BEARER 0123…`, `Bearer «redacted 16 chars»`, `Bearer «…36 chars»`,
     `Bearer '…'`, `Bearer "…"`, `Bearer: x`/`bearer = x` (также парой ключ-значение).
   - Benign не ловится: `bearer of good news`, `Bearer of good news`, `bearer token`,
     `bearer authentication`, `bearer token authentication` (значение не токен-подобное).
2. **Whitespace-варианты unsafe (P3.1):** `assert_safe_content` проверяет два кандидата —
   `re.sub(r"\s+", " ", text)` и `re.sub(r"\s+", "", text)` — через `importing.assert_safe_content`.
   `javaScript : alert(1)`, `javaScript\t:\talert(1)`, `javaScript\u00a0:\u00a0alert(1)`,
   `<script  >…` отклоняются; возвращаемый `screen_content` текст не нормализуется.
3. **Ключи с несколькими пробелами/табами (P3.2):** `_JOIN = r"(?:\s|[_-])+"` для всех составных
   ключей (`api  key`, `api\tkey`, `api_key`, `api-key`, `secret  key`, `access key`, `private key`,
   `auth token`, `access token`, `refresh token`, `client secret`, `session key/token`, `ключ доступа`).
4. **Quoted-значения (P3.3):** `_SECRET_VALUE` допускает внутри `"…"`, `'…'`, `«…»`, `“…”` до 10000
   символов и переводы строк; unquoted-значение — до 512 символов. `пароль = "<600 символов>"`,
   `{"пароль": "<600 символов>"}`, `пароль = "abc\ndef"`, `{"токен": "abc\ndef"}` → `CopilotSecretRejected`.

## TDD RED → GREEN (фактические exit codes)

- **RED** (регресс-тесты добавлены, `redaction.py` ещё не исправлен):
  `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 1**:
  `22 failed, 208 passed, 1 warning in 2.26s` (Bearer-формы, `"api  key"`/`"api\tkey"`/`api  key`,
  2×600-символьных RU quoted, 2 newline quoted, `javaScript :`/таб/NBSP).
- **GREEN:**
  - `uv run --directory backend pytest -q tests/test_m12_core.py` → **exit 0**:
    `230 passed, 1 warning in 0.65s` (warning — внешний `StarletteDeprecationWarning`).
  - `uv run --directory backend python tests/probes/m12_core_verify_probe.py` → **exit 0**:
    `TOTAL CHECKS=1191 FAILURES=0`, `ALL PROBES PASSED` (проба Verifier без правок).
  - Свой мини-скрипт `m12-03-rw2-mini.py` (вне репозитория; все 3 kind: `user`/`assistant`/`suggestion`):
    22 формы секретов × 3 kind + 7 unsafe-форм × 3 kind (`assert_safe_content` + `screen_content`) +
    46 benign-фраз × 3 kind + 5 проверок PII-маскировки/идемпотентности → **exit 0**,
    `MINI CHECKS=230 FAILURES=0`.

## Проверки (фактические exit codes)

| # | Команда (worktree, `uv run --directory backend ...`) | Exit | Результат |
| --- | --- | --- | --- |
| G1 | `uv run --directory backend pytest -q tests/test_m12_core.py` | **0** | `230 passed, 1 warning in 0.65s` |
| G2 | `uv run --directory backend python tests/probes/m12_core_verify_probe.py` | **0** | `TOTAL CHECKS=1191 FAILURES=0`; `ALL PROBES PASSED` |
| G3 | `uv run --directory backend python <m12-03-rw2-mini.py>` (all 3 kinds) | **0** | `MINI CHECKS=230 FAILURES=0` |
| G4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| G5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 202 source files` |
| G6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| G7 | `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **1** | 0 совпадений |
| G8 | `git diff --exit-code f58331e..HEAD -- <замороженные: field_onboarding.py, importing.py, hunting/review_service.py, modules/agents, modules/harness, 0047_copilot_schema.py>` | **0** | пустой diff |
| G9 | `git diff --name-status f7c25f3` (до коммита) | **0** | только `M backend/app/modules/copilot/redaction.py`, `M backend/tests/test_m12_core.py` (+ новый evidence); проба и evidence Verifier не тронуты |
| G10 | `git diff --exit-code f7c25f3 -- backend/tests/probes/m12_core_verify_probe.py docs/evidence/M12-core-rework-verify.md` | **0** | файлы Verifier не изменялись |
| G11 | `DENYLIST_TERMS=<синтетический canary> node scripts/denylist-scan.mjs --require-all backend/app/modules/copilot/redaction.py backend/tests/test_m12_core.py docs/evidence/M12-core-rework2.md` | **0** | `DENYLIST PASS: 0 hits; 1 term(s) across 3 text file(s).` |

## Остаточные риски

- `Bearer`-детекция — эвристика по токен-подобному значению: `bearer abcdef` (чистые строчные буквы
  <20, без цифр/символов) и `bearer x` (короче 4) не отклоняются; это согласовано с benign-контролями
  (`bearer token`, `bearer of good news`). Формы с `:`/`=` ловятся парой ключ-значение всегда.
- Quoted-значения длиннее 10000 символов не матчатся (для `screen_content` max длина контента 8000,
  т.е. на практике недостижимо; `contains_secret` на произвольном тексте >10000 — теоретический предел).
- `OBSERVATION duplicate ordering` пробы Verifier (выбор определения при дубле роли по
  `(version, createdAt, id)`) — не FAIL, вне P1/P3; не менялся.
- `scripts/test.ps1 -DbTests -E2E`, remote CI, CLEAN/Verifier/Reviewer — вне этого реворка.
