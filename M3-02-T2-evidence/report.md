# M3-02 T2 — REJECTED path + fixture-author incident

**Ветка:** `m3-02-t2` от `m3-02` = `8cff26a`
**Worktree:** `.../m3-02-t2/cyberjab-m302t2`
**Push/merge/deploy:** не выполнялись. `main` = `3abc7ff`, `m3-02` = `8cff26a` не двигались.

## Итог

- `POST .../{entity_type}:reject` реализован через общий `_decide()`: REVIEWER, customer scope, advisory lock, CAS, append-only `RevisionApproval(REJECTED)`, audit `REVISION_REJECT`, `active=false`.
- `approve()`/`reject()` при отсутствии author-audit → **403 FORBIDDEN** (не 500); self-decision → 403.
- Fixture-author инцидент закрыт: `import_fixtures.py` передаёт системного `fixture-importer@cyberjab.local`; новые ревизии получают author-audit; `import_profile` больше не принимает `actor_id=None` без явного `allow_authorless`.
- Backfill: `scripts/backfill_fixture_author.py` — только INSERT, truthful `occurred_at = r.created_at`, идемпотентно; dev DB 2 → 0 authorless, test DB 0.
- 0020 P2-1 размаскирован: 0026-seed получил author для 1a/1b, 1b скоуп A,B; 0020-проба снова проверяет tenant/entity.
- Полный gate exit 0: **300 pytest, 43 vitest, 2 Playwright**; `alembic current=0026`.

## T2 AC

| AC | Результат |
|---|---|
| 1 | PIR reject → 200, `REJECTED`, `active=false`, approver_email, revision_no/digest; audit `REVISION_REJECT` с `X-Request-ID` |
| 2 | После reject: current = rejected, `approved_revision=None`; новая ревизия N+1 без approval, решение N в истории |
| 3 | Self-reject → 403; 0 approval, 0 REVISION_REJECT |
| 4 | Authorless revision: approve и reject → 403 (не 500) |
| 5 | Stale → 409; 20 параллельных reject → 1×200, 19×409, ни одного 500 |
| 6 | Второй decision в обе стороны → 409 |
| 7 | CUSTOMER_STEWARD без REVIEWER → 403; чужой customer → 404; пустой rationale / лишнее поле → 422 |
| 8 | Отзыв INSERT на audit → reject 500, approval не сохранён (rollback) |
| 9 | Analyst OpenAPI +128 строк (ровно reject path), `generated.ts` +107 строк; operator/main без дрейфа; denylist 0 hits |
| 10 | `AUTHOR_ACTIONS` сверены с actions в `pg_policies` |

## Reviewer AC-T2-1…5

| AC | Доказательство |
|---|---|
| 1. importer actor | `seed.py` добавляет `fixture-importer`; `import_fixtures.py` передаёт его; `actor_id=None` без `allow_authorless` → ValueError. После fresh prepare 3/3 fixture-профиля имеют author audit |
| 2. regression | `test_fixture_import::test_fixture_import_writes_one_author_audit_per_revision`: 1 audit/ревизия, повтор не добавляет; `test_fixture_author`: reviewer 200, self 403, authorless 403, повтор импорта без дублей |
| 3. backfill | test DB 0; dev DB (0011→0026) 2 inserted, повтор 0, authorless 0. `occurred_at = created_at`, correlation `backfill-m3-02-fixture-author`, только INSERT |
| 4. 403 not 500 | `_decide()`: `author is None → ForbiddenError`; `test_authorless_fixture_revision_is_403_not_500` |
| 5. evidence | этот файл + `backfill.log`, `dev-verify.log`, `fixture-audit.log`, `contracts.log`, `full-gate.log` |

Dev-policy verification: reviewer INSERT для Meridian — `INSERT 0 1`; `fixture-importer` self — **42501**.

## 0020 P2-1

- `0026_self_approval_seed.sql` теперь содержит 5 author-событий: 3 базовых + `PIR_COMMIT` на `0185a1` (1a) + `PIR_COMMIT` на `0186b1` tenant B (1b).
- 0020-проба 1b ставит `app.customer_ids = A,B`, поэтому author-B виден, а отказ даёт именно 0020 tenant-check.
- 0020 probe на 0026 — exit 0; 0026 probe — exit 0; red-on-0025 сохраняется.

## Проверки / exit-коды

| Команда | Exit |
|---|---|
| `ruff check .` | 0 |
| `mypy app` | 0 (80 files) |
| `lint-imports` | 0 (2 kept) |
| `pytest -q` | 0 (300 passed) |
| SQL-пробы 0018–0026 | 0 |
| `m3-e2e-prepare` (`EXPECTED_HEAD=0026`) | 0 |
| denylist analyst + operator | 0 hits / 5 terms |
| `\.\scripts\test.ps1 -DbTests -E2E` | 0 (300 / 43 / 2) |

## Файлы

- `backend/app/modules/customers/approval_service.py` — `Decision`, `_decide`, `reject`, fail-closed author.
- `backend/app/interfaces/analyst_api/customer_routes.py` — `:reject`.
- `backend/app/modules/customers/importing.py` — fixture actor, `backfill_fixture_authors`, actor requirement.
- `backend/scripts/{seed,import_fixtures,backfill_fixture_author}.py`.
- `backend/tests/test_customer_reject.py`, `test_fixture_author.py`, `test_fixture_import.py`, `test_customer_approvals.py`, `test_openapi_contract.py`.
- `backend/tests/sql/{0020_residual_ties,0026_self_approval_seed,0026_self_approval_cleanup}.sql`.
- `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts`.

## Остаётся / не проверено

- GitHub CI не запускал — только локальный полный gate.
- Backfill и миграция `cyberjab_dev` выполнены локально; production/dev deploy не делался.
- P3 Reviewer'а: denylist в T2 — contract-only; полный artifact-скан — T3; `app.user_id`/REVIEWER threat-model — T3/owner.

## Evidence

`M3-02-T2-evidence/`: `report.md`, `full-gate.log`, `backfill.log`, `dev-verify.log`, `fixture-audit.log`, `contracts.log`, `denylist-*.json`; SQL-пробы — `M3-01-T4-evidence/sql-probes.log`.

## Notes

- `report.md` — валидный UTF-8; открывать как UTF-8. Mojibake в PowerShell 5.1 — ложное срабатывание просмотрщика; файл не перекодировать.
- `ensure_fixture_actor` удалён: `backfill_fixture_author.py` требует seed-актора, иначе `SystemExit` до любых INSERT; пользователи не создаются.
- Backfill по умолчанию ограничен fixture-организациями; authorless вне набора → отказ до INSERT; `--allow-non-fixture` — явный обход.
- Drift-тест `AUTHOR_ACTIONS` проверяет per-entity ветки policy, не только inclusion.
