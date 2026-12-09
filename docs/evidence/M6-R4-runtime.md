# M6-R4-D — Contract & evidence join (0034, additive analyst surface)

- Ticket: M6-R4-D (join of M6-R4-A/B/C; routes, contract, head pins, evidence).
- Integration base: `m6-r4-integration` = `5252a2deabc387efef4db86de1643402a54e22a9` (A `9ae5367`, B `984588f`, C `5b232d7` already merged).
- Code head: `4c48b26ce22f44f63cafa5ec6274a618f74a9936` (`m6-r4-ci-fix`); the CI-pin fix is this commit.
- Parent chain: `main` = `origin/main` = `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9` (not modified).
- Branch: `m6-r4-ci-fix`, cut from the cleaned `m6-r4-clean` = `ceec1252df145184f9604fe74c534a69c65cf3c9` (the original join branch was `m6-r4-d-contract-evidence`); no merge to `main`, no PR, no push to `main`.
- Migration head: **0034** (`0033 -> 0034`, one head; `down_revision = "0033"`).
- Date: 2026-12-09, America/Los_Angeles (UTC-08:00).
- Environment: Windows Server 2022, PostgreSQL 18.4, Python 3.11.9, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Playwright Chromium. The delivery worktree is `C:\Users\b.tole\Desktop\cyberjab-m6r4-ci-fix`; worktrees are kept at the top level because the nested path broke pnpm junctions past Windows `MAX_PATH` for `vitest`.
- Database: disposable `cyberjab_test` (roles `cyberjab_migrator` / `cyberjab_app`), rebuilt from reset → `downgrade base` → `upgrade 0034` → seed → fixtures → relevance.
- **Verdict: M6-R4-D complete on the branch — routes registered, additive contract exported, B port joined, 0034 head pins and SQL probes in place, full local gate green. The P1 CI-pin (`EXPECTED_HEAD` was still `0033`) is fixed in `4c48b26`: the workflow now expects `0034` and passes `app.allow_m6_r4_drop=true` on the downgrade. The real GitHub run URL is still pending (the Chief runs CI); merge to `main` requires a separate written GO.**

## 1. What M6-R4-D joined

- `backend/app/interfaces/analyst_api/router.py` now registers `hunting_routes` under `/api/analyst/v1` exactly once. The three operations appear once in the frozen snapshot:
  - `POST /api/analyst/v1/customers/{customer_id}/hypothesis-generations` — 201 `GenerationOut`;
  - `GET /api/analyst/v1/customers/{customer_id}/hypothesis-proposals` — `HypothesisDraftOut[]`;
  - `POST /api/analyst/v1/customers/{customer_id}/hypothesis-proposals/{proposal_id}/decisions` — `DecisionOut`.
- `backend/app/interfaces/analyst_api/hunting_routes.py` joins the frozen M6-R4-B implementation: `get_environment_port` builds `EnvironmentCheck.from_session(session, customer_id=..., allowed_customer_ids=identity.customer_ids)` from the request session. One app-level snapshot cannot answer for more than one tenant, so the port is per request. `app.state.environment_port` remains the explicit override seam that the M6-R4-C slice tests and fixtures set; when set, it wins and no database build runs. The `EnvironmentResultPort` contract itself is unchanged.
- The generated contract exposes the C DTO names (`HypothesisDraftIn/Out`, `GenerationOut`, `GenerationRunOut`, `DecisionRequest`, `DecisionOut`). The ticket's `HypothesisProposalOut` label is conceptual; renaming the delivered models would break the additive diff, so no rename was made.
- `apps/analyst-web/src/features/hunting/HypothesisPanel.tsx` (new) lists `PROPOSED` proposals read-only and sends one explicit human `ACCEPT`/`REJECT` through the generated types and shared client. Decided rows are shown read-only. There is no automatic action, notification or outbox write. `App.tsx` registers `/hypotheses`.
- `scripts/m3-e2e-prepare.mjs` defaults to `EXPECTED_HEAD=0034` and passes `app.allow_m6_r4_drop=true` to the disposable downgrade path.
- `scripts/test.ps1` runs `0034_environment_seed/probe/cleanup.sql` after the 0033 probes and says `0027–0034`. It also wraps native commands in `Invoke-Native`: Windows PowerShell 5.1 turns a child's stderr (`alembic` INFO) into an error record, and `ErrorActionPreference=Stop` ended the gate before the explicit `$LASTEXITCODE` checks. Every call site still checks the command's own exit code.
- Head pins moved from `0033` to `0034` in `test_0023…0033` and `test_0025_budget_grant.py`, and the intervening 0034 guard waiver was added. Tests that already stepped to their guard revision (0023, 0024, 0029) are unchanged semantically; `test_0033_downgrade_guard.py` now explicitly steps to 0033 before `downgrade -1`, so the 0023/0024/0029/0033 guards still exercise their own step and not the new head.

## 2. Analyst contract (additive only)

`contracts/analyst/openapi.json` was regenerated with `uv run --directory backend python export_openapi.py`; `generated.ts` with `pnpm --dir apps/analyst-web generate:api`.

| Change class | Count | Detail |
| --- | --- | --- |
| Removed operations | **0** | — |
| Changed operations | **0** | byte-equal operation objects |
| Added operations | **3** | generation, proposal list, decision |
| Removed component schemas | **0** | — |
| Changed component schemas | **0** | the frozen M5 schemas are intact |
| Added component schemas | **6** | `HypothesisDraftIn`, `HypothesisDraftOut`, `GenerationOut`, `GenerationRunOut`, `DecisionRequest`, `DecisionOut` |

The structured comparison against `m6-r4-integration:contracts/analyst/openapi.json` returned empty removed/changed sets for both paths and schemas.

Operator surface: `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json` = **0**. No `/api/operator` path and no operator-only property (`dedupe_key`, `adapter_key`, `invoke_count`, `budget`, `usage`, `spend`, `raw_error`) appears in the analyst snapshot.

## 3. Gate and static checks (exit codes are the commands' own)

| # | Command | Exit | Result |
| --- | --- | --- | --- |
| 1 | `.\scripts\test.ps1 -DbTests -E2E` (Windows PowerShell 5.1, no redirection, explicit `$LASTEXITCODE`) | **0** | **511 pytest** (352.10 s), **47 vitest** (10 files), **2 Playwright** (44.3 s); SQL probes 0027–0034 all PASS; DB rebuilt before pytest and again before Playwright; `alembic current = 0034 (head)` |
| 2 | `uv run --directory backend pytest -q -k "m6r4 or 0034"` | **0** | 77 passed (DB tests included) |
| 3 | `uv run --directory backend ruff check .` | **0** | All checks passed |
| 4 | `uv run --directory backend mypy app` | **0** | 106 source files, no issues |
| 5 | `uv run --directory backend lint-imports` | **0** | 2 contracts kept, 0 broken |
| 6 | `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** / **0** | byte-stable after commit |
| 7 | `$env:EXPECTED_HEAD="0034"; node scripts\m3-e2e-prepare.mjs` | **0** | `0034 (head)` |
| 8 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 6 text file(s)` |
| 9 | `pnpm --dir apps/analyst-web build` | **0** | tsc + vite production build (dist used by the scan) |
| 10 | `git diff --exit-code -- backend/app/main.py backend/app/operator_main.py contracts/operator/openapi.json` | **0** | untouched |
| 11 | `git diff --stat ceec125...HEAD` | — | CI fix: 3 files (`ci.yml`, `m3-e2e-prepare.mjs`, this evidence file); the original join against `m6-r4-integration` remains 22 files, 1641/39 plus this evidence |

The 0034 SQL probe re-verified the schema surface non-vacuously: unknown run status and a >3 proposal list are rejected (23514), UPDATE/DELETE on declarations/proposals/runs are rejected (42501), and no forbidden column exists. Cleanup confirmed the 0034 fixture family is gone.

## 4. AC evidence

| AC | Status | Evidence |
| --- | --- | --- |
| **AC-01** (INV-M6-R4-01) | **PASS** | `test_m6r4a_declaration.py`: valid `version: 1`, oversize/depth/keys/alias/duplicate/unsafe text → `BoundedParseError`, digest stable, append-only revision. |
| **AC-02** (INV-M6-R4-02) | **PASS** | `test_m6r4b_environment_check.py` + join: `BLOCKED_TELEMETRY` with named gaps, 0 model/provider/socket calls; `test_m6r4c_generator.py` records a paused run with a reason and 0 proposals. |
| **AC-03** (INV-M6-R4-03) | **PASS** | `test_m6r4c_generator.py` prompt fixture = TTP + declared fields + discriminator; `extra="forbid"`; provider-shaped fields 422; denylist 0 in contract/dist. |
| **AC-04** (INV-M6-R4-04) | **PASS** | `test_m6r4c_generator.py`: blank discriminator/unknown source 422, valid → 201 `PROPOSED`, repeat digest → 409/one row, 20 parallel → 1×201/19×409/0×500. |
| **AC-05** (INV-M6-R4-05) | **PASS** | Foreign `customer_id` → 404; SQL 0034 probe: app direct SELECT/UPDATE/DELETE boundaries, RLS `ENABLE+FORCE`; `test_m6r4d_contract.py` keeps the operator surface out. |
| **AC-06** (INV-M6-R4-06) | **PASS** | `test_m6r4c_generator.py`: author=reviewer → 403 + denial audit, second decision → 409, 0 auto-actions/notifications/outbox. UI only issues a decision on an explicit click. |
| **AC-07** (INV-M6-R4-07) | **PASS** | `test_m6r4c_generator.py`: cap ≤3, exact dedup, near-duplicate recorded, parallel lock/uniqueness behaviour. |
| **AC-08** (INV-M6-R4-08) | **PASS** | This document: base/code SHA, exact exit codes, holdout composition, INV-01…09 table; F1 `0.44 -> 0.85` is marked as the authors' metric, and the M5 `p95` stays **PARTIAL**. |
| **AC-09** (INV-M6-R4-09) | **PARTIAL** | `main` stayed `4ae7cc6`; `git status` was clean before the branch; no merge/PR was made. The separate written GO on merge is still pending, so AC-09 cannot be marked PASS yet. |

Frozen holdout as exercised: the synthetic `m6r4_synthetic_environment_valid.yaml` declaration; `READY` and `BLOCKED_TELEMETRY` cases; foreign-customer probe (`0` proposals + 404); near-duplicate and parallel cases. The evidence does not invent a live provider, SIEM, egress or model run.

## 5. Denylist baseline (not this ticket's diff)

- Base `m6-r4-integration`: **36 occurrences** of the five terms in **3 pre-existing M5 files** (`backend/tests/sql/0032_fts_probe.sql`, `backend/tests/test_m5a_export.py`, `backend/tests/test_m5c_search.py`). These are intentional scope probes written by M5 and are unchanged here.
- This branch: the same **36 occurrences in the same 3 files**; **0 hits** in the new M6-R4 files and **0 hits** in `contracts/analyst/openapi.json`, `contracts/operator/openapi.json` and `apps/analyst-web/dist`.
- M5 files were not touched. No denylist term appears in an analyst DTO, UI, contract or evidence text.

## 6. Carry-over and open items (not closed by M6-R4)

- **SLA window UTC 09:00–17:00** (M5-B): not decided; M6-R4 introduces no SLA.
- **Separate `GET /deliveries/{id}`**: not implemented, not in this contract.
- **M4-D P2-4 / P2-6 and P3 tracking**: remain open, operator-only; no operator mutation here.
- **M7 waiver** (second source, credibility `'1'`, `confirmed_by_other_sources`): outside M6-R4.
- **HuntSmart (IEEE)**: source still unverified; not cited as a result.
- **F1 0.44 → 0.85 (AHLERT §IV RQ4)**: the authors' metric, not our KPI; baseline only.
- **AC-08 `p95` from M5**: remains **PARTIAL** and is not silently closed.
- **Live Threat-Intel MCP / egress / credentials**: forbidden here; separate GO, ticket and evidence.
- **Closure, backpressure, positive control, SIEM/EDR**: M6-R5+.
- **ADEF CLI/MCP runtime and vendor connectors**: non-scope, anti-goal in ADEF.
- **CI run URL**: pending; the Chief runs CI after this result and records the real URL. **P1 CI-pin closed in `4c48b26`**: `.github/workflows/ci.yml` now sets `EXPECTED_HEAD: "0034"` and the downgrade step passes `app.allow_m6_r4_drop=true`.
- **P2 nav `/work` vs `/hypotheses`**: advisory, left as an open item; no navigation change was made in this fix.
- **Merge GO**: pending; `main` is untouched and no PR was opened.

## 7. Reproduce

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

## 8. No merge / no push to main

Implementation ran on the isolated `m6-r4-d-contract-evidence` branch only. `main` and `origin/main` stayed at `4ae7cc6b425963e31aa8b7eb82339ee2d5229bb9`; no PR was opened and no merge or deploy was performed. The 0034 migration is irreversible without `app.allow_m6_r4_drop=true`, and head pins/GUC must roll back together with the contract.
