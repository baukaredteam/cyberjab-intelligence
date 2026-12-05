# M1-03 Runtime Evidence

- Date: 2026-12-05
- Environment: Windows Server 2022, PostgreSQL 18.4, roles `cyberjab_migrator` (owner) and `cyberjab_app` (runtime).

## Delivered

- `fixtures/organizations/*.yaml` (2 organizations, organization-context/v1 subset) and `fixtures/reports/R1.yaml`, `R2.yaml`.
- Migration `0003`: `customers.profile_revisions`, `intelligence.reports/report_revisions/source_refs`, named constraints and checks, `app.forbid_mutation()` trigger on every revision table, forced RLS on `profile_revisions`, read-only grant to the runtime role.
- Bounded YAML parsing (`core/parsing.py`): 1 MiB, depth 20, 10k keys, no aliases, duplicate-key rejection.
- Importers and CLI (`scripts/import_fixtures.py`): digest-based dedupe, stable report identity, new revision only when content changes.
- Shared reports are not directly readable by the runtime role; access goes through an authorized match context (M1-04).

## Verified

| Check | Result |
|---|---|
| `alembic upgrade head` (0003) on `cyberjab_test` | PASS |
| Import twice | Second run reports `unchanged` for all 4 files; row counts identical |
| Report identity | Same `report_id` on repeated import |
| Changed body | Creates exactly one new report revision |
| UPDATE/DELETE on revision tables as migrator | Rejected by trigger |
| `profile_revisions` as app role without scope | 0 rows |
| `profile_revisions` with one customer scope | >= 1 row, other customer hidden |
| Shared reports readable by app role | Denied (no grant) |
| YAML limits (oversize, depth, alias bomb, duplicate keys, non-mapping) | All rejected |
| `ruff`, `mypy --strict`, `lint-imports` | PASS |
| `pytest` with real PostgreSQL | **59 passed** |

## Notes

- The immutability trigger applies to every role, including the schema owner, so history cannot be rewritten even by mistake.
- `organizations` rows are upserted by name; the stable UUID namespace is synthetic-only and must not be used in production.
