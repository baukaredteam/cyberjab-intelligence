# M11 P-3 — REWORK 4: JSON non-string eventName + P2

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Ветка:** `m11-p3-m10-mediums`; база `56b8816` (rework2-review BLOCK поверх verify `83c57d7`); предыдущий код `4ae6490` / `f190691`.
- **Коммит с кодом и тестами:** `cfc811961dce7a8e714aed707e0e6d308e11071f` (`fix(M11-P3): preserve JSON for non-string eventName values + P2`). Evidence-коммит — HEAD ветки.
- **Роль:** Engineer; CLEAN/Verifier/Reviewer не запускались; push/merge не выполнялись; `main` = `b52a1cc` не тронут.

## 1. P1 — структурная обработка JSON (не regex-склейка)

- `backend/app/modules/customers/field_onboarding.py:724-857` — `_is_event_name_key` (нормализация `eventName`/`EVENT NAME`/`event_name`/`qidname` case-insens), `_event_name_labels` (сортированные `event-N`), `_json_event_values` / `_json_apply_event_labels` (рекурсивный обход dict/list; строки под EVENT NAME-ключом или внутри его массива/объекта → label; `null`/число/`bool` и значения остальных ключей не изменяются), `_redact_json_event_names` (`json.loads` целого JSON или NDJSON-строк → `json.dumps(..., ensure_ascii=False)`; невалидный JSON → `None` → прежний quote-aware сканер).
- `_redact_event_names` (`:976`) сначала вызывает структурный JSON-проход; при отсутствии event-полей/сырых строк возвращает исходный текст без переформатирования.
- Проверено (HUNT-профиль, `json.loads` OK):
  - `{"eventName": null, "user": "alice"}` → `eventName: None`, `user: "***"`;
  - `{"eventName": 12345, "user": "alice"}` → `12345`, `user: "***"`;
  - `{"qidname": 4625, "srcip": "10.0.0.1"}` → `4625`, `srcip: "***"`;
  - `{"eventName": true}` → `true`;
  - `{"eventName": [], "user": "alice"}` / `{"eventName": {}, "user": "alice"}` → `[]`/`{}`, `user: "***"`;
  - `{"eventName": ["User Login"], "user": "alice"}` → `{"eventName": ["event-1"], "user": "***"}` (raw `User Login` отсутствует);
  - `{"EVENT NAME": ["Password Reset", "User Login"]}` → `["event-1", "event-2"]`;
  - `{"eventName": {"a": "User Login", "b": null, "c": 7, "d": ["Password Reset"]}, "user": "alice"}` → `a="event-2"`, `d=["event-1"]`, `b=null`, `c=7`, `user="***"`;
  - NDJSON с `null` и массивом → обе строки валидны, `user="***"`, raw нет.
- Строковые/JSON-message кейсы сохранены: `{"message": "saw eventName=User Login today", "user": "alice"}` — `message` дословно цел, `user="***"`; quoted KV `message="saw eventName=User Login today" srcuser=alice action=success` — кавычки/ключ `message` целы.

## 2. P2 (все в `field_onboarding.py`)

- **P2-1 `login <username>`:** `_FREE_USER_NAMES` (`:298`) снова содержит `login(?:[ _-]?name)?`; стоп-слова дополнены `today|yesterday|tomorrow`, чтобы проза `login today` и JSON-message не редактировались. Проверено: `login alice` → `login ***`; `login alice ok` → `login *** ok`; `login name alice` → `login name ***`; `login=alice action=success` → `login=*** action=success`; `Failed login srcuser=alice` → `srcuser=***` без `***=***`.
- **P2-2 пары username:** `_USER_FREE` (`:310-322`) захватывает опциональную пару `(?:(?P<sep>[=/])(?P<pair>...))?`; `_redact_user_free_match` (`:1018`) маскирует обе части. Проверено: `user alice=admin` → `user ***=***`; `user alice/admin` → `user ***/***`; `login alice/admin` → `login ***/***`; KV-ключи (`srcuser=alice`, `login=alice`, `user=alice`) по-прежнему `=***` (не `***=***`).
- **P2-3 ccTLD-коллизии:** `_AMBIGUOUS_FILE_EXTENSIONS = {"md", "sh", "so", "rs"}` (`:333`), `_FILE_CONTEXT` + uppercase basename в `_redact_free_domain` (`:1004`): без файлового контекста `visited host.md/api.sh/svc.so/host.rs today` → `visited *** today`; `README.md` (uppercase), `attached report.pdf/README.md/notes.txt/access.log/data.json/archive.zip/image.png/app.py/config.yaml` не тронуты.
- **P2-4 numeric colon-поля:** `_ANY_COLON_KEY` (`:330`) — `(?![:/])` вместо `(?![:\d/])`. Проверено: `eventName: User Login srcport:443 action: success` → `eventName: event-1 srcport:443 action: success`; `... id:42 action: success` → `eventName: event-1 id:42 action: success`; `10:00:00`, `2001:db8::1`, `http://example.test/x` не считаются colon-полями (`eventName: event-1 action: success`).

## 3. TDD RED → GREEN и проверки

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| RED | `pytest -q tests/test_m10_log_onboarding.py -k "non_string_event_name or p2_login_pairs"` (до фикса) | **1** | `2 failed, 32 deselected`: `JSONDecodeError` на `{"eventName": event-1, ...}` и `login alice` raw |
| GREEN | та же команда (после фикса) | **0** | `2 passed, 32 deselected, 1 warning in 0.08s` |
| PURE | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` (без DB env) | **0** | `60 passed, 18 skipped, 1 warning in 2.57s` |
| PROBE | сводный пробник всех кейсов `M11-P3-rework2-review.md`, прошлых review/verify и новых P1/P2 (JSON non-string/nested/NDJSON, string/message/escaped, colon, pairs/login, domains/files, IPv6, CSV, P1-1, JSON 100K) | **0** | `ALL REWORK4 PROBES PASS`; P1-1: dotted-120K 0.184 c, dotted-240K 0.356 c, hyphen-144K 0.158 c, dotted-1MiB 1.504 c; `json-100K` 0.034 c; email canary masked |
| T1 | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_demo.py` (изолированная `cyberjab_m5b_test` @ `0044`) | **0** | `94 passed, 1 warning in 13.29s` |
| S1 | `backend/.venv/Scripts/ruff.exe check .` | **0** | `All checks passed!` |
| S2 | `backend/.venv/Scripts/mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| S3 | `backend/.venv/Scripts/lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| S4 | `git diff --exit-code b52a1cc -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы/OpenAPI/UI `src` без diff |
| S5 | `git diff --exit-code 56b8816 -- docs/evidence/M11-P3-rework2-review.md` | **0** | review receipt не изменялся |

Новые тесты: `test_redact_text_preserves_json_for_non_string_event_name_values` (`tests/test_m10_log_onboarding.py:645`), `test_redact_text_p2_login_pairs_domain_collisions_and_numeric_colon_fields` (`:689`); ожидание `user alice=admin` обновлено на `user ***=***`.

## 4. Diffstat, rollback, отложенное

- Код/тесты (`cfc8119`): 2 files, **+243/−19** — `field_onboarding.py` (+164/−18), `test_m10_log_onboarding.py` (+79/−1). Этот evidence-файл — отдельный docs-коммит.
- Rollback: revert `cfc8119` (и docs-коммита); другие файлы не затронуты.
- Полный E2E-гейт в этом раунде не запускался по указанию CoS (Verifier прогонит); CLEAN/Verifier/Reviewer не запускались.
- Отложено/границы: **P3-5** (raw `eventName=...` внутри quoted `message` в JSON/строке не редактируется — осознанный компромисс P1-A, структурный JSON-проход не трогает значения других ключей); **P3-6** (`hypothesis_bridge` usecase); `event:name`/`event.name` формы не покрыты; CSV — best-effort (multiline ячейки не поддерживаются); живой P-4 не проверялся.
