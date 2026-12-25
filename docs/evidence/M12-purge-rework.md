# M12 H-07 — Retention purge CLI: rework round 1 (P2-1, P2-2)

- **Дата:** 2026-12-25
- **Ветка:** `m12-07-purge` (worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-07`)
- **База дельты:** `231ac2eff9948b95619c408ad006402dca352e2e` (`origin/m12-07-purge` до rework; код `596321e`, CLEAN `0a777ac`, VERIFY `231ac2e`)
- **Коммиты rework:** `fix(M12-H-07): harden DSN sanitizer and passwordless test assertions`, затем `docs(M12-H-07): add rework round 1 evidence` (этот файл) — HEAD ветки; push fast-forward в `origin/m12-07-purge`.
- **`main` / `m12-integration`:** не изменялись; merge не выполнялся.
- **Файлы дельты к `231ac2e`:** `backend/scripts/purge_copilot.py`, `backend/tests/test_m12_purge.py`, `docs/evidence/M12-purge-rework.md` (new). Прежние evidence/verify-файлы, `retention.py`, 0043–0047, `tests/sql/*`, `scripts/test.ps1`, OpenAPI/generated/замороженные файлы не тронуты.

## Что исправлено

### P2-1 — тест зависел от пароля в `DATABASE_URL_MIGRATOR`

- В `test_dry_run_counts_candidates_without_deleting_or_calling_purge` (`backend/tests/test_m12_purge.py`) проверка формы target стала условной:
  - **пароль в URL есть:** в stdout есть `cyberjab_migrator:***@`, сырой пароль и raw URL в выводе отсутствуют;
  - **пароля в URL нет (pgpass):** stdout содержит корректный `cyberjab_migrator@localhost:5432/cyberjab_test`, `:***@` и `***` отсутствуют, `mask_dsn(url) == url`.
- Добавлены pure-тесты `mask_dsn` / `sanitize_error` для обоих вариантов (см. ниже).
- Проверено прогоном одного и того же набора тестов с двумя наборами `TEST_DATABASE_URL(_MIGRATOR)`:
  - с паролем в URL (`postgresql+psycopg://user:<pw>@localhost:5432/cyberjab_test`) — **exit 0**;
  - без пароля в URL (`postgresql+psycopg://cyberjab_{app,migrator}@localhost:5432/cyberjab_test`, пароль подставляет `pgpass.conf`) — **exit 0**.

### P2-2 — `sanitize_error` оставлял query-секреты в вариантах DSN

- `sanitize_error` теперь:
  1. сначала заменяет точный `raw_url` на `mask_dsn(raw_url)`;
  2. вытаскивает известные секреты из `raw_url` (userinfo-пароль raw/decoded/encoded, значения чувствительных query-параметров raw/decoded/encoded) и заменяет их на `***` по всему тексту;
  3. маскирует userinfo-пароль в **любых** URL-фрагментах текста (`scheme://user:password@...`, включая raw `@`/`:` в пароле и URL с другим хостом/портом) — `user:***@`;
  4. маскирует значения чувствительных key=value (`*pass*`, `*secret*`, `*token*`, `*key*` — те же `_SENSITIVE_QUERY_PARTS`) в любых вхождениях, включая `&token=...`, standalone `token=...` и URL-encoded разделитель `password%3D...`; нечувствительные параметры (`sslmode=require`) сохраняются;
  5. benign-текст без DSN не меняет (`connection refused`, `timeout expired`, `database does not exist`, `host=... port=... user=...`).
- `mask_dsn` дополнительно закреплён тестами: URL без пароля не меняется; пустой пароль (`user:@host`) → `user:***@host`; raw `@` и `:` в пароле → `user:***@host`; query-only URL скрывает `password`-query, сохраняет `user@host/db` и `sslmode`.

## TDD RED → GREEN (фактические exit codes)

- **RED:** `uv run --directory backend pytest -q tests/test_m12_purge.py` → **exit 1**:
  `2 failed, 21 passed, 1 warning in 20.34s`.
  Падали новые тесты `test_sanitize_error_masks_raw_url_with_password_and_query_secrets` и
  `test_sanitize_error_masks_url_variants_and_encoded_query_secrets` (query-секреты `QSec%21ret`,
  `Tok%40en`, `Pass%40query` оставались сырыми; воспроизведён P2-2).
- **GREEN targeted (URL с паролем):** `uv run --directory backend pytest -q tests/test_m12_purge.py` → **exit 0**:
  `23 passed, 1 warning in 20.11s` (после первой версии фикса; затем проверка passwordless-ветки теста уточнена).
- **GREEN combined (URL с паролем):** `uv run --directory backend pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` → **exit 0**:
  `33 passed, 1 warning in 26.02s` (23 purge + 10 schema/0047).
- **GREEN combined (URL без пароля, pgpass):** те же тесты с
  `TEST_DATABASE_URL=postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test`,
  `TEST_DATABASE_URL_MIGRATOR=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test` → **exit 0**:
  `33 passed, 1 warning in 26.14s` (закрыт P2-1; до фикса было `1 failed, 28 passed`).

## Верификация rework (фактические exit codes)

| # | Команда | Exit | Ключевой вывод |
|---|---|---|---|
| V1 | `uv run --directory backend pytest -q tests/test_m12_purge.py tests/test_0047_copilot_schema.py` (URL с паролем) | **0** | `33 passed, 1 warning in 26.02s` |
| V2 | то же с URL без пароля (pgpass) | **0** | `33 passed, 1 warning in 26.14s` |
| V3 | `uv run --directory backend python scripts/purge_copilot.py --help` | **0** | usage с `[--before ISO8601] [--limit N] [--apply] [--json-report PATH]`, dry-run в описании |
| V4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| V5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 206 source files` |
| V6 | `uv run --directory backend mypy scripts/purge_copilot.py` | **0** | `Success: no issues found in 1 source file` |
| V7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| V8 | `rg -n 'DELETE FROM|UPDATE ' backend/scripts/purge_copilot.py` | **1** (нет совпадений) | пустой вывод → **0 совпадений** |
| V9 | `rg -n '\b(httpx\|requests\|aiohttp\|smtplib\|ftplib\|socket)\b\|urllib\.request\|https?://\|urlopen\|create_connection' backend/scripts/purge_copilot.py` | **1** (нет совпадений) | пустой вывод → **0 сетевых токенов** |
| V10 | повтор набора кейсов Verifier (`m12_07_rw1_mask_probe.py`, temp) — encoded/decoded пароль, raw `@`/`:`, пустой пароль, query-секреты, вариант с другим хостом/портом | **0** | `MASK_PROBE_OK`; query-секреты больше не утекают |
| V11 | `git diff --exit-code e6add9d -- contracts apps/analyst-web/src/api/generated.ts backend/alembic/versions backend/app/modules/copilot scripts/test.ps1 backend/tests/sql` | **0** | пустой diff: OpenAPI/generated/миграции/`modules/copilot`/`test.ps1`/SQL не менялись |
| V12 | `git diff --exit-code 231ac2e -- docs/evidence/M12-purge.md docs/evidence/M12-purge-verify.md docs/evidence/M12-purge-clean.md` | **0** | прежние evidence и verify-файл не изменялись |

## Disposable БД: CLI dry-run / apply / repeat

Disposable `cyberjab_test` @ `0047`; сид: 2 просроченные сессии (`2000-01-01` OPEN, `2000-01-02` ARCHIVED) + 1 свежая, по 2 сообщения и 1 suggestion.

| Шаг | Команда | Exit | Вывод (факт) |
|---|---|---|---|
| C0 | seed helper (вне репозитория) | **0** | `rows: old/archived/fresh = {sessions:1,messages:2,suggestions:1}` |
| C1 | dry-run, URL с паролем, `--before 2001-01-01T00:00:00Z --json-report ...` | **0** | `target=postgresql+psycopg://cyberjab_migrator:***@localhost:5432/cyberjab_test`; `candidates_sessions=2 candidates_messages=4 candidates_suggestions=2 sessions_deleted=0 messages_deleted=0 suggestions_deleted=0` |
| C2 | dry-run, URL без пароля (pgpass), те же параметры | **0** | `target=postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test` (без `:***@`); `candidates=2/4/2`, удалений 0 |
| C3 | `--apply --limit 1 --before 2001-01-01T00:00:00Z --json-report ...` | **0** | `batches=3 sessions_deleted=2 messages_deleted=4 suggestions_deleted=2` |
| C4 | повторный `--apply --limit 1 ...` | **0** | `batches=1 sessions_deleted=0 messages_deleted=0 suggestions_deleted=0` |
| C5 | cleanup helper (вне репозитория) | **0** | `cleaned` |

## Новые/изменённые тесты в `tests/test_m12_purge.py`

- `test_mask_dsn_handles_passwordless_empty_and_raw_userinfo` — URL без пароля (без `***`), пустой пароль, raw `@`/`:` в пароле, query-only URL.
- `test_sanitize_error_masks_raw_url_with_password_and_query_secrets` — raw URL с userinfo-паролем и `?password=...&sslmode=require`.
- `test_sanitize_error_masks_url_variants_and_encoded_query_secrets` — URL с другим хостом/портом, `sslpassword`/`token`/`password` в percent-encoded виде, encoded разделитель `password%3D...`, standalone `token=...`, raw `@` в пароле; `sslmode=require` и ключи параметров сохраняются.
- `test_sanitize_error_leaves_benign_messages_unchanged` — `connection refused`, `timeout expired`, `database does not exist`, `host=... port=... user=...` возвращаются без изменений.
- В `test_dry_run_counts_candidates_without_deleting_or_calling_purge` — условные ассерты target по наличию пароля в `MIGRATOR_URL`; всего в файле **23** теста (pure + 6 DB).

## Rollback

Revert коммитов rework (`fix` + `docs`) возвращает поведение `231ac2e`; схема/definer-функция и прежние evidence не затрагиваются; внешний cron не настроен.
