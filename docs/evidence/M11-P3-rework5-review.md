# M11 P-3 — REWORK5 re-review (`/code-review` × `/interrogate`)

- **Дата:** 2026-12-23 (America/Los_Angeles).
- **Роль:** Reviewer (независимо; код не правился, изменён только этот docs-файл).
- **Ветка / SHA:** `m11-p3-m10-mediums` @ `369914b69be5f5bc6cb5b44ffcc8d287708b28ee` (код `e26f7b6`, evidence `6876d6f`, docs verify `369914b`); предыдущий review `f8b718f`.
- **База:** `main` @ `b52a1cc1c2b674e2b56c48c736811dcb8cccc9bd`; `m11-integration` @ `1074973cc928bbc7801299a1ce9185fcd46dbf3c` (оба не тронуты); дельта: `git diff f8b718f..369914b` (4 файла: `field_onboarding.py`, `test_m10_log_onboarding.py`, 2 docs evidence).
- **ВЕРДИКТ: PASS** — P0 = 0, **P1 = 0**; P2 = 3, P3 = 4 (advisory, не блокируют).

---

## 1. Что проверено и закрыто

### P1-1 (KV-регрессия `_USER_FREE` после `login/for/by/as`) — ЗАКРЫТ

- `field_onboarding.py:311-335,1067-1120`: `_USER_FREE` разделён на `_USER_FREE_NAMED` (`_NAMED_USER_FREE_KEYS`: `user/username/userid/user_name/srcuser/dstuser/sourceuser/destinationuser/account/subject/email/owner`, `sep/pair` `=`/`/`) и `_USER_FREE_TRIGGER` (`login/login_name/for/by/as`, только `/`-пара + guard `(?![A-Za-z_][A-Za-z0-9_.-]*[ \t]*=)`), применяются последовательно (`:1113-1114`).
- **Факт (HUNT-профиль, независимая проба на `369914b`):**
  - `Failed login action=success srcip=10.0.0.1` → `Failed login action=success srcip=***` (`action` и `success` сохранены, поле `action` парсится `parse_pairs`);
  - `login action=success`, `login status=failed`, `login result=ok`, `login msg=hello`, `login severity=high` → без изменений;
  - `message=Failed login action=success srcip=10.0.0.1` → `message=Failed login action=success srcip=***`;
  - `login srcip=10.0.0.1 dstip=10.0.0.2` → `login srcip=*** dstip=***` (ключи целы);
  - `someeventName=User Login action=success` → без изменений;
  - `login alice ok` → `login *** ok`; `login alice/admin` → `login ***/***`; `login for alice: ok` → `login for ***: ok`; `for invalid user admin` → `for invalid user ***`;
  - `login successful action=accept` → без изменений (`successful` в стоп-словах `:303-310`);
  - `user alice=admin` → `user ***=***`; `user alice/admin` → `user ***/***`; `by alice/admin` → `by ***/***`; `user alice/24` → `user ***/24`; `user (alice)` → `user (***)`; `user alice: logged in` → `user ***: logged in`.
- **P2-фиксы дельты:** `login successful action=accept` не маскирует `successful`; `report.md`/`Report.md`/`README.md`/`app.md`/`data.md` не тронуты, `host.md`/`host.rs`/`api.sh`/`svc.so` в свободном тексте → `***`; `_redact_free_domain` (`:1040-1059`) сохраняет dotted KV-ключ перед `=` (`event.name=...`, `src.user=alice`); `_EVENT_NAME_KEY` (`:297`) покрывает `event:name=`, `event.name=`, `event name=`, `event-name=` и JSON `"event:name"`/`"event.name"` значения → `event-N` (CSV-заголовок `event:name` тоже).
- **Прошлые фиксы без регрессий:** JSON non-string (`null`/число/`true`/массив/объект) остаётся валидным, `["User Login"]` → `["event-1"]`; quoted KV сообщения не рвутся; IPv6 19 форм, colon numeric (`srcport:443`), CSV quoted-запятая, username-ключи, linearity — подтверждены pure-тестами и выборочными пробами; код IP/JSON/CSV/colon в этой дельте не менялся (`git diff` только `field_onboarding.py` + тест + docs).
- **Линейность:** dotted 120K **0.186 c** → 240K **0.363 c** (ratio 1.95), dotted 1 MiB **1.559 c**; JSON 929K 1.184 c.

---

## 2. P2 / P3 — advisory (не блокируют)

1. **P2 (унаследовано, подтверждено Verifier) — `_USER_FREE_NAMED` с `=`-парой может принять KV-ключ за username:** `unknown user action=success` → `unknown user ***=***`; `account status=failed` → `account ***=***`; `user action=success` → `user ***=***`; `subject result=ok` → `subject ***=***`; `owner status=active` → `owner ***=***`; `email action=send` → `email ***=***`. Это та же pair-семантика rework4 для явных username-слов; утечки нет (маскируется лишнее/теряется ключ после слова `user/account/...`). Не блокер по решению CoS/Verifier; если захочется убрать — ограничить `=`-пару только токенами, не похожими на известные KV-ключи (`action/status/result/...`), или оставить как принятый компромисс.
2. **P2 (край дельты) — `_USER_FREE_TRIGGER` не маскирует username с `=`: ** `login alice=admin` → без изменений (alice raw), `for alice=admin` → без изменений, `as alice=admin` → без изменений; на `3744e8e` эти формы давали `login ***=***`. `login alice`, `login alice ok`, `login alice/admin`, `login for alice`, `by alice`, `user alice=admin` работают. Если `login <user>=<role>` является реальным форматом — добавить обработку `=`-пары отдельно от guard `identifier=`.
3. **P2 — dotted JSON-ключи маскируются `_DOMAIN_FREE`:** `{"event.name": "User Login", "user": "alice"}` → `{"***": "event-1", "user": "***"}` (значение-метка корректна, но имя ключа `event.name` заменено на `***`); аналогично `{"host.name": "dc01"}`. Поведение `_DOMAIN_FREE` унаследовано, но с новым `event.name`-ключом всплывает заметнее. Фикс: не маскировать dotted-token, если он в кавычках и за ним следует `:` (JSON-ключ), по аналогии с guard `after.startswith("=")`.
4. **P3 — `user.name=alice` / `host.name=dc01`:** guard перед `=` сохраняет ключ, но значение `alice` не маскируется (dotted username-ключи не входят в `_USER_NAMES`); pre-existing, добавлять `user(?:[._-]name)?` при желании. Также `src=host.rs`/`file host.rs` сохраняются как файл по `_FILE_CONTEXT`.
5. **P3 — эвристика файлов/доменов:** `notes2.md`/`custom.sh` маскируются (`basename` не в `_FILE_BASENAMES`), `report.md`/`Report.md`/`README.md`/`app.md`/`data.md` сохраняются; `visit web.company.ge=1` сохраняется (guard `=`), `web.company.ge=1.2.3.4` сохраняет ключ-домен raw (значение маскируется). Приемлемый компромисс over/under-redaction.
6. **P3 — JSON-пере-сериализация:** при наличии меток JSON сжимается, дубли ключей схлопываются (`{"eventName":"User Login","eventName":"Password Reset"}` → `{"eventName":"event-1"}`); NDJSON/pretty-JSON валидны. `"message":"eventName=User Login"` остаётся raw в тексте сообщения (осознанный компромисс P1-A). `event-1` + новое сырое имя могут получить одну метку. **P3-6** (внутренний `generate_hunt_card_for_report` сохраняет FAIL-драфт) — без изменений, advisory.

---

## 3. Проверки, инварианты, что не проверено

- **Pure pytest (мой прогон на `369914b`):** `tests/test_m10_log_onboarding.py tests/test_m7b_onboarding.py tests/test_m10_sigma_aql.py tests/test_m10_hunt_card.py tests/test_m10_demo.py` → **149 passed, 32 skipped** (DB skipped без `TEST_DATABASE_URL`).
- **Полный гейт/пробы:** приняты по независимому receipt Verifier (`docs/evidence/M11-P3-verify-rework5.md`: pytest **1167**, vitest **85**, Playwright **15**, SQL-пробы 0027–0044 PASS; P1 KV PASS, P2 30/30, JSON non-string 10/10, регресс 12/12, colon 10/10, P3 6/6; ruff/mypy/lint-imports 0, frozen/OpenAPI/UI-src diff 0); локально не перезапускались.
- **Инварианты:** `git diff f8b718f..369914b` — только `field_onboarding.py`, `test_m10_log_onboarding.py`, `M11-P3-rework5.md`, `M11-P3-verify-rework5.md`; `git diff b52a1cc..369914b` — `0043/0044`, `cloud_model_adapter.py`, `vault_writer.py`, `contracts/`, `apps/analyst-web/src/`, `agents/{definitions,runs,sessions}.py`, `alembic/**`, `hunt_generation_routes.py` пусто; `agents/` — только `hypothesis_bridge.py` (+19, P3-01); `main` = `b52a1cc`, `m11-integration` = `1074973` (не тронуты); `HEAD` = `369914b`; рабочее дерево чистое (до этого docs-коммита).
- **Не проверено:** живой P-4 (QRadar/Threadlinqs/LLM/Vault); локальный DB-прогон lock_timeout/HTTP (нет env; receipt Verifier); remote CI/denylist.

## 4. Итог

- **P1 закрыт, новых P0/P1 и регрессий нет → PASS.** P2/P3 выше носят advisory-характер (краевые формы/унаследованная pair-семантика) и не блокируют закрытие P-3.
- Код не правился; этот файл — единственное изменение Reviewer. Откат: `git revert` docs-коммита.
