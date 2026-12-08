# M3-02 T1 — 0026 self-approval guard и SQL-пробы

**Ветка:** `m3-02-t1` от `main`/`m3-02` = `3abc7ff`
**Worktree:** `.../m3-02-t1/cyberjab-m302`
**Push/merge/deploy:** не выполнялись. `main`, `m3-02` и `3abc7ff` не двигались.

## Итог

- `0026_self_approval_guard.py`: политика `revision_approvals_insert` требует `approver_id = app.current_user_id()` и последнюю author-audit строку с `actor_id <> approver_id`; оба решения, fail closed.
- 0020-проверки tenant/entity/no/digest сохранены дословно; гранты, RLS, immutable-триггер, CHECK/UNIQUE, политики 0018–0025 не менялись.
- Downgrade-guard 0026 с `app.allow_security_regression=true`; без waiver — exit 1, политика цела; с waiver — 0025, probe снова exit 3; re-upgrade — 0026.
- Head-пины обновлены до 0026: `m3-e2e-prepare`, `test_0023/0024/0025`.
- Полный gate exit 0: **282 pytest, 43 vitest, 2 Playwright**; `alembic current=0026`.

## AC 1–9 evidence

| AC | Результат |
| --- | --- |
| 1. Red на 0025 | `0026_self_approval_probe.sql` → **exit 3**; self APPROVED/REJECTED `INSERT 0 1` (state 00000), hole подтверждён |
| 1. Green на 0026 | probe → **exit 0**; self APPROVED/REJECTED → **42501** |
| 2. Легитимный reviewer | APPROVED и REJECTED → `INSERT 0 1` (author audit actor `...0195b1`, approver `...0195a1`) |
| 3. Нет author-audit | APPROVED и REJECTED → **42501** (profile revision `...0185b1`, tenant B) |
| 4. Подмена approver / нет GUC | `approver_id` ≠ `app.user_id` → 42501; `RESET app.user_id` → 42501 |
| 5. Migrator bypass | seed: `INSERT 0 1` с любым approver, без GUC; rollback |
| 6. Регресс 0020 | `0020_residual_ties.sql` → exit 0; 1d/1e/1f legal INSERT 0 1 после session `SET app.user_id` + 3 author-audit |
| 7. Гранты/RLS/fingerprint | app: SELECT=t, INSERT=t, UPDATE=f, DELETE=f; RLS enabled+forced; policy fingerprint см. `fingerprints.txt` |
| 8. Downgrade | без waiver → exit 1, version 0026, policy цела; с waiver → 0, 0025; probe 3; upgrade 0, 0026; data fingerprint не изменился |
| 9. Head-пины | `EXPECTED_HEAD=0026 node scripts/m3-e2e-prepare.mjs` → 0; `alembic current=0026`; четыре downgrade-guard теста (0023/0024/0025/0026) → 6 passed |

Fingerprint'ы:
- `pg_policies` без `revision_approvals_insert`: `5a7df83501c018bf290b186550176ea4` на 0026 → 0025 → 0026 (не изменился).
- Полная 0026 policy: `432f8bb613a2f7aad965b5c1af2cefa3` до/после downgrade→upgrade.
- Data fingerprint: `a960e9c8966f387ff48b23b900b53523` на 0026 → 0025 → 0026.

## Audit §3.3

- Чистая мигрированная+seeded БД без `import_fixtures.py`: **0 находок**.
- После `import_fixtures.py`: **3** профильные ревизии без author-audit (fixture importer передаёт `actor_id=None`). Это **incident/quarantine**, не self-approval: immutable-строки не менялись, backfill не делался. Под 0026 такие ревизии fail-closed и не могут быть одобрены; нужно owner-решение/T2-T3 (author-bootstrap или явный отказ), не молчаливый backfill.
- Подробности — `audit.txt`.

## Head / probes

- `alembic upgrade head` → 0026; `m3-e2e-prepare` → 0026.
- SQL-пробы 0018–0026 — все exit 0 (`M3-01-T4-evidence/sql-probes.log`).
- Red-on-0025 log: `0026-red-on-0025.log` (exit 3).
- Green log: `t1-green.log` (exit 0); 0020 regression: `0020-regression.log` (exit 0).
- Downgrade log: `guard-downgrade.log` (1 → 0 → 3 → 0).
- Full gate: `full-gate.log`.

## Изменённые файлы сверх списка T1

- `backend/tests/test_customer_approvals.py` — два существующих теста теперь сеют author-audit (раньше approval проходил без него; на 0026 это fail-closed 42501). Поведение приложения не менялось.
- `M3-01-T4-evidence/run-sql-probes.ps1` — добавлены 0025/0026 и порядок cleanup; это evidence-скрипт, не прод-код.
- Перегенераций контрактов/приложения нет: `contracts/*`, `main.py`, `operator_api` не менялись.

## Проверки / exit-коды

| Команда | Exit |
| --- | --- |
| `ruff check .` | 0 |
| `mypy app` | 0 (80 files) |
| `lint-imports` | 0 (2 kept) |
| `pytest -q` | 0 (282 passed) |
| SQL probes 0018–0026 | 0 |
| `m3-e2e-prepare` (`EXPECTED_HEAD=0026`) | 0 |
| `.\scripts\test.ps1 -DbTests -E2E` | 0 |
| 0026 probe на 0025 / 0026 | 3 / 0 |

## Rollback

`PGOPTIONS=-c app.allow_security_regression=true alembic downgrade -1` → 0025; probe 0026 снова exit 3; re-upgrade → 0026. Ни одна immutable-строка не менялась. Удалить 0026, SQL-пробы, вернуть 0020-пробу и head-пины.

## Evidence

`M3-02-T1-evidence/`: `report.md`, `audit.txt`, `fingerprints.txt`, `t1-green.log`, `0020-regression.log`, `0026-red-on-0025.log`, `guard-downgrade.log`, `full-gate.log`; SQL-пробы — `M3-01-T4-evidence/sql-probes.log`.
