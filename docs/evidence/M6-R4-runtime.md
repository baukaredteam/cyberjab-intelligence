# M6-R4 — Runtime, security and contract evidence (final fix)

- Ticket: M6-R4-A/B/C/D joined; this pass closes the docs-and-correctness rework after the second Reviewer pass.
- Code head/tip: `49aeb23e03c6c2b5cc4cb8e3fcff3e6634bae8b2` (`m6-r4-security-fix`: definer scope binding, discriminator-bound idempotency, navigation fix).
- Final branch: `m6-r4-final-fix`, cut from `49aeb23`; this pass adds the discriminator regression test, the `200` contract response, the read-after-write commit ordering in mutating analyst routes and this evidence document. The security/migration semantics stay at `49aeb23`.
- Parent chain: `main` = `origin/main` = `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9` (not modified); no merge, no PR, no push to `main`.
- Migration head: **0034** (`0033 -> 0034`, one head).
- Date: 2026-12-09, America/Los_Angeles (UTC-08:00).
- Environment: Windows Server 2022, PostgreSQL 18.4, Python 3.11.9, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Playwright Chromium. Delivery worktree: `C:\Users\b.tole\Desktop\cyberjab-m6r4-final-fix`.
- Database for this evidence: a dedicated disposable `cyberjab_m6r4final` (roles `cyberjab_migrator` / `cyberjab_app`), rebuilt reset -> `downgrade base` -> `upgrade 0034` -> seed -> fixtures -> relevance. The shared `cyberjab_test` was avoided because another teammate's run dropped its schema mid-suite; that collision is not evidence about this diff.

## 1. What `49aeb23` changed

- **Cross-tenant read (P1).** `m6.authorized_declarations`, `m6.authorized_proposals` and `m6.authorized_generation_runs` now intersect the caller-supplied ids with the server-set `app.current_customer_ids()`. A forged argument can no longer widen the session tenant scope.
- **AC-04 idempotency.** An identical content+discriminator repeat answers `200` with the stored proposal id; a same-content request under a different discriminator is `409` and never returns the stored discriminator.
- **Navigation.** `Гипотезы` points at `/hypotheses`; `/work` stays reachable by direct URL; the menu keeps exactly seven items.

## 2. Security reproduction (old definer vs shipped definer)

Method: on the disposable database, the three projections were replaced in place with the pre-fix definer body (the `AND <alias>.customer_id = ANY (app.current_customer_ids())` intersection removed), then probed as `cyberjab_app` with `app.customer_ids` = tenant A and the tenant-B ids passed as the argument. The shipped definitions were restored immediately afterwards and probed the same way.

| Projection | Old body, server tenant A + forged tenant B | Shipped body, server tenant A + forged tenant B | Shipped body, positive tenant A |
| --- | --- | --- | --- |
| `m6.authorized_declarations` | **1 row** | **0 rows** | **2 rows** |
| `m6.authorized_proposals` | **1 row** | **0 rows** | **1 row** |
| `m6.authorized_generation_runs` | **1 row** | **0 rows** | **1 row** |

The old body leaked exactly `1/1/1` rows; the shipped body returns `0/0/0` for the same forged argument and still returns `2/1/1` for the real tenant A. Pytest `test_definer_projections_intersect_the_server_scope` covers the same negative and positive paths, and the 0034 SQL probe asserts the forged tenant-B cases for all three projections.

## 3. AC-04 / AC-07 measured behaviour

- Twenty parallel identical generations: **1 × 201**, **19 × 200**, **0 × 500**.
- All 19 `200` responses carry the **same proposal id** as the single `201` response; the test asserts this equality explicitly.
- Exactly **1** `m6.hypothesis_proposals` row is written.
- Exactly **20** `m6.generation_runs` rows are journalled: **1** `generated 1 proposal` plus **19** `idempotent duplicate of <id>`. The run rows are the append-only journal of attempts, not extra proposals.
- Same title/sources/technique with a **different discriminator**: `409`, one proposal row, and the stored discriminator is never returned.
- Same discriminator with different content: `409` via the exact DB unique key, never a `500`.

## 4. Navigation

- `apps/analyst-web/src/App.tsx`: `NAV_ITEMS` has exactly **7** entries; `Гипотезы -> /hypotheses`.
- `/work` remains a registered route (`MemoryPage`) and is reachable by direct URL; it is not an eighth menu item.

## 5. Read-after-write ordering in mutating analyst routes (CI e2e fix)

**Root cause** (Verifier, run `48275711288` step 14, failing at `m2-customer-knowledge.spec.ts:374`): `POST /revisions/profile:approve` answered `200` in 36 ms, the client's `GET /profile` five ms later read `approval: null`, and the transaction's `COMMIT` landed roughly 250 ms after the response. `backend/app/interfaces/analyst_api/deps.py:22-32` opens `with session.begin(): yield session`, so the commit ran in dependency teardown, after the response body had already been sent; `customer_routes.py:204-226` returned the in-memory `revision_out(...)` without committing. Not RLS, not the definer projections, not a stale query key.

**Fix (ordering only):** every mutating analyst route now follows the operator-API pattern (`operator_api/deps.py:25-35,51`) — build the response model from in-memory service state, `session.commit()`, then return it:

| Area | Routes converted |
| --- | --- |
| Profile | `POST /revisions/profile:approve`, `POST /revisions/profile:reject`, `POST /profile-imports` (commit), `PATCH /profile` |
| Customer knowledge | `POST /pir` (commit), `POST /inventory` (commit), `POST /deliveries`, `POST /exports` |
| Relevance | `POST /matches/{id}:override`, `POST /matches/{id}:reassess` |
| Analysis | `POST /analyses`, `PATCH /hypotheses/{id}`, `POST /hypotheses/{id}:submit`, `POST /observations`, `POST /hypothesis-validations` |
| Assessment / review | `POST /claims`, `POST /claims/{id}:review`, `POST /evidence`, `POST /ratings`, `POST /review-decisions`, `POST /ratings/{id}:review`, `POST /products` |
| Memory / hunting | `POST /memory-records`, `POST /hypothesis-generations`, `POST /hypothesis-proposals/{id}/decisions` |

No DTO, status code, response body or permission changed. Read-only `POST` operations (`profile-imports` preview, revision diff, `/search`) and all `GET` routes are untouched; they never wrote. `deps.py` keeps its teardown commit as a safety net — after the route commit it is a no-op. Nothing needed to stay open past the response: every response model in these routes is built from in-memory state, so no route was left out.

**Regression test:** `apps/analyst-web/e2e/m6-r4-commit-before-response.spec.ts` installs a deferred constraint trigger (`pg_sleep(0.25)` after insert on `customers.revision_approvals`), imports a profile revision, approves it, and issues the very next `GET` with no polling or wait.

- Red proof: with only the `approve_revision` commit reverted, the spec fails at its own line 142 (`expect(view.current_revision?.approval?.active).toBe(true)` → received `undefined`), exit **1**; the run trace is `test-results/2026-12-09T11-31-47-067Z/...`.
- Green proof: with the fix restored, the same single spec passes, exit **0** (811 ms); in the full gate it passes as one of 3 Playwright tests.

## 6. Analyst contract (additive only)

`contracts/analyst/openapi.json` was regenerated with `uv run --directory backend python export_openapi.py`; `generated.ts` with `pnpm --dir apps/analyst-web generate:api`.

| Change class | Count | Detail |
| --- | --- | --- |
| Removed operations | **0** | — |
| Changed operations | **0** | byte-equal operation objects against `5252a2d` |
| Added operations | **3** | generation, proposal list, decision |
| Removed component schemas | **0** | — |
| Changed component schemas | **0** | the frozen M5 schemas are intact |
| Added component schemas | **6** | `HypothesisDraftIn`, `HypothesisDraftOut`, `GenerationOut`, `GenerationRunOut`, `DecisionRequest`, `DecisionOut` |

The generation operation now documents **`200`** as well as `201`: idempotent repeat (stored proposal) and `BLOCKED_TELEMETRY`/failed runs (journalled run with no proposal) answer `200` with `GenerationOut`. This is additive inside the operation that this branch introduces; no operator or pre-existing analyst operation changed.

Operator surface: `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json` = **0**. No `/api/operator` path and no operator-only property (`dedupe_key`, `adapter_key`, `invoke_count`, `budget`, `usage`, `spend`, `raw_error`) appears in the analyst snapshot.

## 7. Gate and static checks (exit codes are the commands' own)

| # | Command | Exit | Result |
| --- | --- | --- | --- |
| 1 | `.\scripts\test.ps1 -DbTests -E2E` on `cyberjab_m6r4final` | **0** | **514 pytest** (355.53 s), **47 vitest** (10 files), **3 Playwright** (49.9 s); SQL probes 0027–0034 all PASS; DB rebuilt before pytest and again before Playwright; `alembic current = 0034 (head)` |
| 2 | `uv run --directory backend pytest -q -k "m6r4 or 0034"` | **0** | **80 passed**, 434 deselected (12.86 s) |
| 3 | `uv run --directory backend ruff check .` | **0** | All checks passed |
| 4 | `uv run --directory backend mypy app` | **0** | 106 source files, no issues |
| 5 | `uv run --directory backend lint-imports` | **0** | 2 contracts kept, 0 broken |
| 6 | `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** / **0** | regenerated bytes are identical (SHA-256 stable) and the committed file matches the contract |
| 7 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)` |
| 8 | `pnpm --dir apps/analyst-web build` | **0** | tsc + vite production build (dist used by the scan) |
| 9 | `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json` | **0** | untouched |
| 10 | `git diff --check` | **0** | no whitespace errors |
| 11 | `git ls-remote origin refs/heads/main` | **0** | `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9` |

The 0034 SQL probe re-verified the schema surface non-vacuously: unknown run status and a >3 proposal list are rejected (23514), UPDATE/DELETE on declarations/proposals/runs are rejected (42501), and no forbidden column exists. It also now asserts the positive tenant-B scope for declarations, proposals and runs.

## 8. AC evidence

| AC | Status | Evidence |
| --- | --- | --- |
| **AC-01** (INV-M6-R4-01) | **PASS** | `test_m6r4a_declaration.py`: valid `version: 1`, oversize/depth/keys/alias/duplicate/unsafe text -> `BoundedParseError`, digest stable, append-only revision. |
| **AC-02** (INV-M6-R4-02) | **PASS** | `test_m6r4b_environment_check.py` + join: `BLOCKED_TELEMETRY` with named gaps, 0 model/provider/socket calls; `test_m6r4c_generator.py` records a paused run with a reason and 0 proposals. |
| **AC-03** (INV-M6-R4-03) | **PASS** | `test_m6r4c_generator.py` prompt fixture = TTP + declared fields + discriminator; `extra="forbid"`; provider-shaped fields 422; denylist 0 in contract/dist. |
| **AC-04** (INV-M6-R4-04) | **PASS** | `test_m6r4c_generator.py`: blank discriminator/unknown source 422; valid -> 201 `PROPOSED`; exact repeat -> 200 same id; different discriminator with same content -> 409; 20 parallel -> 1x201/19x200/0x500, same id, 1 proposal row, 20 run rows. |
| **AC-05** (INV-M6-R4-05) | **PASS** | Foreign `customer_id` -> 404; definer projections intersect with `app.current_customer_ids()`; SQL 0034 probe: direct SELECT/UPDATE/DELETE boundaries, RLS `ENABLE+FORCE`, forged tenant-B returns no row. |
| **AC-06** (INV-M6-R4-06) | **PASS** | `test_m6r4c_generator.py`: author=reviewer -> 403 + denial audit, second decision -> 409, 0 auto-actions/notifications/outbox. UI only issues a decision on an explicit click. |
| **AC-07** (INV-M6-R4-07) | **PASS** | `test_m6r4c_generator.py`: cap <=3, exact dedup, near-duplicate recorded, parallel lock/uniqueness behaviour; every attempt journalled as its own run row. |
| **AC-08** (INV-M6-R4-08) | **PASS** | This document: base/code SHA, exact exit codes, holdout composition, INV-01…09 table; F1 `0.44 -> 0.85` is marked as the authors' metric, and the M5 `p95` stays **PARTIAL**. |
| **AC-09** (INV-M6-R4-09) | **PARTIAL** | `main` stayed `4ae7cc6`; no merge/PR was made. The separate written GO on merge is still pending, so AC-09 cannot be marked PASS yet. |

Frozen holdout as exercised: the synthetic `m6r4_synthetic_environment_valid.yaml` declaration; `READY` and `BLOCKED_TELEMETRY` cases; foreign-customer probe (`0` proposals + 404); different-discriminator conflict; near-duplicate and parallel cases. The evidence does not invent a live provider, SIEM, egress or model run.

## 9. Denylist baseline (not this ticket's diff)

- Base `m6-r4-integration`: **36 occurrences** of the five terms in **3 pre-existing M5 files** (`backend/tests/sql/0032_fts_probe.sql`, `backend/tests/test_m5a_export.py`, `backend/tests/test_m5c_search.py`). These are intentional scope probes written by M5 and are unchanged here.
- This branch: the same **36 occurrences in the same 3 files**; **0 hits** in the new M6-R4 files and **0 hits** in `contracts/analyst/openapi.json`, `contracts/operator/openapi.json` and `apps/analyst-web/dist`.
- M5 files were not touched. No denylist term appears in an analyst DTO, UI, contract or evidence text.

## 10. Open items and what this pass did not change

Fixed here:

- **P2-1 (discriminator-bound idempotency).** The idempotent `200` branch is entered only when the stored `discriminator_digest` matches; same content under a different discriminator stays `ConflictError 409`. Tests: pure plan test plus a DB regression test.
- **P2-4 (contract `200`).** `200` is declared for generation (idempotent repeat and paused/failed run); `openapi.json` and `generated.ts` regenerated; additive diff, operator/main untouched.
- **P3 (assertions).** The parallel test asserts all 19 `200` ids equal the `201` id and that 20 run rows exist (1 generated + 19 idempotent). The 0034 probe adds positive tenant-B scope cases for declarations and proposals.
- **P2-2 (migration edited in place).** `0034` was amended at `49aeb23` rather than followed by `0035`. A database that already ran the pre-fix `0034` needs a recreate/re-upgrade (or `CREATE OR REPLACE` of the three projections); a plain `upgrade head` does not rewrite them. Future changes of this kind must go into a new revision (`0035`).
- **P2-3 (run rows on parallel attempts).** The 20 rows are the append-only journal of attempts: one generated run and 19 idempotent duplicates. They are not proposals and do not violate the one-proposal invariant.
- **E2E read-after-write race.** Mutating analyst routes commit before the response body; the deferred-trigger Playwright regression fails on the old ordering and passes on the fix (section 5). No response semantics changed.

Deliberately untouched (unchanged semantics):

- P2 public declaration import, production seed of `technique_requirements`, the real join route -> `EnvironmentCheck`, O(n) limits, CI SQL probes 0027-0029, M5 files, denylist baseline (36 hits), operator surface/`main`, the human gate, and the seven menu items.

Other carry-over (not closed by M6-R4):

- **SLA window UTC 09:00–17:00** (M5-B): not decided; M6-R4 introduces no SLA.
- **Separate `GET /deliveries/{id}`**: not implemented, not in this contract.
- **M4-D P2-4 / P2-6 and P3 tracking**: remain open, operator-only; no operator mutation here.
- **M7 waiver** (second source, credibility `'1'`, `confirmed_by_other_sources`): outside M6-R4.
- **HuntSmart (IEEE)**: source still unverified; not cited as a result.
- **F1 0.44 -> 0.85 (AHLERT §IV RQ4)**: the authors' metric, not our KPI; baseline only.
- **AC-08 `p95` from M5**: remains **PARTIAL** and is not silently closed.
- **Live Threat-Intel MCP / egress / credentials**: forbidden here; separate GO, ticket and evidence.
- **Closure, backpressure, positive control, SIEM/EDR**: M6-R5+.
- **ADEF CLI/MCP runtime and vendor connectors**: non-scope, anti-goal in ADEF.
- **CI run URL**: pending; the Chief runs CI after this result and records the real URL.
- **Merge GO**: pending; `main` is untouched and no PR was opened.

## 11. Reproduce

```
git status --short --branch
uv run --directory backend pytest -q -k "m6r4 or 0034"
uv run --directory backend ruff check .
uv run --directory backend mypy app
uv run --directory backend lint-imports
$env:EXPECTED_HEAD="0034"; node scripts\m3-e2e-prepare.mjs
node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist
pnpm --dir apps/analyst-web generate:api
git diff --exit-code -- apps/analyst-web/src/api/generated.ts
git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json
.\scripts\test.ps1 -DbTests -E2E
```

The denylist scan needs `DENYLIST_TERMS`, `DENYLIST_FILE` or a gitignored `.denylist-terms`; it was run with the five terms and is not committed.

## 12. No merge / no push to main

Implementation ran on the isolated `m6-r4-final-fix` branch only. `main` and `origin/main` stayed at `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9`; no PR was opened and no merge or deploy was performed. The 0034 migration is irreversible without `app.allow_m6_r4_drop=true`, and head pins/GUC must roll back together with the contract.
