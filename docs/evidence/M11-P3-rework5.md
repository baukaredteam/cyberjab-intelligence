# M11 P-3 — REWORK 5: KV-регрессия после login/for/by/as + P2

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Ветка:** `m11-p3-m10-mediums`; база `f8b718f` (rework4-review BLOCK поверх verify `3744e8e`); предыдущий код `cfc8119` / evidence `5407cb3`.
- **Коммит с кодом и тестами:** `e26f7b622d3995cb9c3f72643cb9c52e9094365a` (`fix(M11-P3): keep key=value after login/for/by/as + P2`). Evidence-коммит — HEAD ветки.
- **Роль:** Engineer; CLEAN/Verifier/Reviewer не запускались; push/merge не выполнялись; `main` = `b52a1cc` не тронут.

## 1. P1 — `_USER_FREE` больше не съедает `key=value` после login/for/by/as

- `field_onboarding.py:298-333` — `_USER_FREE` разделён на:
  - `_USER_FREE_NAMED` (явные username-ключи: `user*`, `src[_-]?user`, `dst[_-]?user`, `source/destination[_-]?user`, `account`, `subject`, `email`, `owner`) — сохраняет пару `sep/pair` (`=` и `/`);
  - `_USER_FREE_TRIGGER` (`login(?:[ _-]?name)?|for|by|as`) — без `=`-пары, с запретом группы 3 `(?![A-Za-z_][A-Za-z0-9_.-]*[ \t]*=)`; опциональная `/pair` сохранена для прежнего `login alice/admin` → `login ***/***`; `_redact_trigger_user_free_match` (`:1070`).
- Проверено:
  - `Failed login action=success srcip=10.0.0.1` → `Failed login action=success srcip=***`; `parse_log("message=Failed login action=success srcip=***")` видит `message/action/srcip`;
  - `login action=success`, `login status=failed`, `login result=ok`, `login msg=hello`, `login severity=high` — без изменений;
  - `login srcip=10.0.0.1 dstip=10.0.0.2` → `login srcip=*** dstip=***`;
  - `someeventName=User Login action=success` → `someeventName=User Login action=success`;
  - `message=Failed login action=success srcip=10.0.0.1` → `message=Failed login action=success srcip=***`;
  - прежние кейсы целы: `login alice` → `login ***`; `for invalid alice` → `for invalid ***`; `user (alice)` → `user (***)`; `Failed login srcuser=alice action=success` → `srcuser=*** action=success`; `user alice=admin` → `user ***=***`; `user alice/admin` → `user ***/***`; `login=alice` → `login=***`.

## 2. P2

- **`login successful`:** `_FREE_STOPWORDS` (`:308`) дополнены `successful|unsuccessful|completed` → `login successful action=accept` остаётся без изменений (прилагательное не маскируется как username); `login unsuccessful/completed` также не тронуты.
- **Цепочка `alice=admin=root`:** `user alice=admin=root` → `user ***=***=root` (зафиксировано тестом; хвост не ломается).
- **ccTLD/файлы:** `_FILE_BASENAMES` (`:345`) + `basename[:1].isupper()` в `_redact_free_domain` (`:1040`): `see report.md` и `Report.md` не тронуты; `visited host.md/api.sh/svc.so/host.rs today` → `visited *** today`; `README.md`, `attached report.md`, `report.pdf`, `attached app.py/config.yaml/...` не тронуты. Дополнительно `_redact_free_domain` не маскирует dotted-ключ перед `=` (`event.name=` сохраняется).
- **JSON:** валидность сохранена для pretty-JSON и дублирующихся ключей (`{"eventName":"User Login","eventName":"Password Reset","user":"alice"}` → валидный JSON, `user="***"`, raw нет; пере-сериализация сжимает отступы/схлопывает дубли — допустимо, зафиксировано тестом).
- **`event:name=` / `event.name=`:** `_EVENT_NAME_KEY` (`:297`) расширен `[ _:.-]?`; `event:name=User Login action=success` → `event:name=event-1 action=success`; `event.name=...` → `event.name=event-1 action=success`; `event:name=User Login srcuser: alice action: success` → `event:name=event-1 srcuser: *** action: success`; `_EVENT_NAME_HEADER` синхронизирован.

## 3. TDD RED → GREEN и проверки

| # | Команда | Exit | Результат |
| --- | --- | --- | --- |
| RED | `pytest -q tests/test_m10_log_onboarding.py -k "keeps_kv_keys_after_login_triggers"` (до фикса) | **1** | `1 failed, 34 deselected`: `Failed login ***=*** srcip=***` вместо `Failed login action=success srcip=***` |
| GREEN | та же команда (после фикса) | **0** | `1 passed, 34 deselected, 1 warning in 0.08s` |
| PURE | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py` (без DB env) | **0** | `61 passed, 18 skipped, 1 warning in 2.64s` |
| PROBE | сводный пробник всех кейсов `M11-P3-rework4-review.md`, прошлых review/verify и новых P1/P2 | **0** | `ALL REWORK5 PROBES PASS`; P1-1: dotted-120K 0.205 c, dotted-240K 0.412 c, hyphen-144K 0.166 c, dotted-1MiB 1.640 c; email canary masked |
| T1 | `pytest -q tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_demo.py` (изолированная `cyberjab_m5b_test` @ `0044`) | **0** | `95 passed, 1 warning in 13.46s` |
| S1 | `backend/.venv/Scripts/ruff.exe check .` | **0** | `All checks passed!` |
| S2 | `backend/.venv/Scripts/mypy.exe app` | **0** | `Success: no issues found in 172 source files` |
| S3 | `backend/.venv/Scripts/lint-imports.exe` | **0** | `Contracts: 2 kept, 0 broken.` |
| S4 | `git diff --exit-code b52a1cc -- backend/alembic/versions/0043_m9_agent_control.py backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents/definitions.py backend/app/modules/agents/runs.py backend/app/modules/agents/sessions.py contracts apps/analyst-web/src` | **0** | замороженные файлы/OpenAPI/UI `src` без diff |
| S5 | `git diff --exit-code f8b718f -- docs/evidence/M11-P3-rework4-review.md` | **0** | review receipt не изменялся |

Новый тест: `test_redact_text_keeps_kv_keys_after_login_triggers_and_p2_edges` (`backend/tests/test_m10_log_onboarding.py:723`).

## 4. Diffstat, rollback, отложенное

- Код/тесты (`e26f7b6`): 2 files, **+114/−9** — `field_onboarding.py` (+61/−9), `test_m10_log_onboarding.py` (+53/−0). Этот evidence-файл — отдельный docs-коммит.
- Rollback: revert `e26f7b6` (и docs-коммита); другие файлы не затронуты.
- Полный E2E-гейт в этом раунде не запускался по указанию CoS (Verifier прогонит); CLEAN/Verifier/Reviewer не запускались.
- Отложено/границы: **P3-5** (raw `eventName=...` внутри quoted `message` не редактируется — осознанный компромисс P1-A); **P3-6** (`hypothesis_bridge` usecase); CSV multiline — best-effort; пере-сериализация JSON при наличии меток сжимает форматирование и схлопывает дубли ключей (валидность сохраняется); живой P-4 не проверялся.
