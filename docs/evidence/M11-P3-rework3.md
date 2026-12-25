# M11 P-3 — REWORK 3: colon-форма EVENT NAME (регресс полей)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Ветка:** `m11-p3-m10-mediums`; база `740c73f` (verify-rework2 BLOCKED); предыдущий код `6e77dd3` / evidence `6ec3f51`.
- **Коммит с кодом и тестами:** `4ae6490012bf56055cf1779b748ee3eacaee6ce8` (`fix(M11-P3): keep colon-form fields after eventName value`). Evidence-коммит — HEAD ветки.
- **Роль:** Engineer; CLEAN/Verifier/Reviewer не запускались; push/merge не выполнялись; `main` = `b52a1cc` не тронут.

## 1. Причина и фикс

- **Регресс:** `_unquoted_event_end` (`field_onboarding.py:691`) останавливал unquoted-значение `eventName: ...` только перед `key=`/разделителем/кавычкой/концом строки; следующие colon-поля (`srcuser: alice action: success`) не считались границей и поглощались в raw event name → `eventName: event-1` без полей.
- **Фикс:** `field_onboarding.py:328` — `_ANY_COLON_KEY = re.compile(r"(?i)[A-Za-z_][A-Za-z0-9_.-]*[ \t]*:(?![:\d/])")`; `_unquoted_event_end` (`:704`) останавливает значение также при совпадении `_ANY_COLON_KEY` после `[ \t]+`.
- Негативный lookahead `(?![:\d/])` не даёт принять за границу двоеточия внутри токена: `10:00:00` (двоеточие после цифр / ключ с цифры), `2001:db8::1` (двойное `::`), `http://` (`/` после `:`), `std::vector`/`C::foo`.
- **Регресс-тест:** `test_redact_text_preserves_colon_fields_after_colon_event_name` (`backend/tests/test_m10_log_onboarding.py:535`):
  - `eventName: Brute Force Attempt srcuser: alice action: success` → `eventName: event-1 srcuser: *** action: success`;
  - `eventName: User Login action: success` → `eventName: event-1 action: success`;
  - `eventName: User Login action: success srcuser: alice` → `eventName: event-1 action: success srcuser: ***`;
  - `eventName: User Login srcuser=alice action=success` → `eventName: event-1 srcuser=*** action=success`;
  - `eventName: Login 10:00:00 action: success`, `eventName: Login 2001:db8::1 action: success`, `eventName: Login http://example.test/x action: success` → `eventName: event-1 action: success` (colon внутри токенов не режет значение).

## 2. TDD RED → GREEN

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| RED | `pytest -q tests/test_m10_log_onboarding.py -k "preserves_colon_fields"` (до фикса) | **1** | `1 failed, 31 deselected`: `assert 'eventName: event-1' == 'eventName: event-1 srcuser: *** action: success'` |
| GREEN | та же команда (после фикса) | **0** | `1 passed, 31 deselected, 1 warning in 0.08s` |
| PURE | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` (без DB env) | **0** | `58 passed, 18 skipped, 1 warning in 2.56s` |
| PROBE | сводный пробник всех кейсов `M11-P3-verify-rework2.md` §3 и прошлых review (P1-A JSON/NDJSON/KV с escape, P1-B 12 доменов + 9 файлов, P1-C 12 кейсов, P1-D 19 IPv4-embedded + 3 IPv6 + std, CSV quoted-запятые + соседний quoted-столбец, colon-форма, P1-1) | **0** | `ALL VERIFIER REWORK2 + COLON CASES PASS`; P1-1: dotted-120K 0.188 c, dotted-240K 0.357 c, hyphen-144K 0.162 c, dotted-1MiB 1.582 c, long-domain-120K 0.181 c; email canary masked |

## 3. Итоговые проверки (без полного E2E)

Полный `scripts/test.ps1 -DbTests -E2E` в этом раунде не запускался по указанию CoS (порты 8000/5173 мог занимать Verifier на H-03); его прогонит Verifier.

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| T1 | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_demo.py` (изолированная `cyberjab_m5b_test` @ `0044`) | **0** | `92 passed, 1 warning in 13.47s` |
| S1 | `backend/.venv/Scripts/ruff.exe check .` | **0** | `All checks passed!` |
| S2 | `backend/.venv/Scripts/mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| S3 | `backend/.venv/Scripts/lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| S4 | `git diff --exit-code b52a1cc -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы/OpenAPI/UI `src` без diff |
| S5 | `git diff --exit-code 740c73f -- docs/evidence/M11-P3-verify-rework2.md backend/app/modules/hunting/generation_service.py` | **0** | verify receipt и `generation_service.py` не менялись |

## 4. Diffstat, rollback, границы

- Код/тесты (`4ae6490`): 2 files, **+31/−1** — `field_onboarding.py` (+7/−1), `test_m10_log_onboarding.py` (+24/−0). Этот evidence-файл — отдельный docs-коммит.
- Rollback: revert `4ae6490` (и docs-коммита); других файлов delta не касается.
- Живой P-4 не проверялся; P3-6 (`hypothesis_bridge` usecase) остаётся отложенным advisory; CSV — best-effort (quoted-запятые на строку, без встроенных переводов строк); remote CI/denylist не запускались.
