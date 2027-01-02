# M14-08 — Pilot evidence: 3 reports × 3 inventory profiles, novelty, H1 flow

- **Branch:** `m14-08-pilot-evidence`
- **HEAD (verified code):** `27c102de22b04f231f033ee1e98e9a07173f1a16` — branch `m14-08-pilot-evidence` after CLEAN (base `6dcd897`; tree-equal to `main` = `origin/main` = `bbf618e`). This evidence file is committed docs-only on top of that code SHA.
- **CLEAN:** separate commit on top of `6fdd3c1` — removed the unused `_gate_triples` helper and the never-consumed second return value (`draft`) of `_start_run` in `test_m14_pilot_matrix.py` (all four call sites unpacked only `run`). Assertions, matrix values, fixtures and the inherited E2E-FAIL evidence are unchanged. Post-CLEAN: `uv run --directory backend pytest -q tests/test_m14_pilot_matrix.py` → `4 passed` (exit 0), `ruff check tests/test_m14_pilot_matrix.py` → exit 0, printed 9-Run matrix identical.
- **Date:** 2027-01-01 (America/Los_Angeles)
- **Migration head:** `0048` — 0 new migrations
- **Disposable DBs:** `cyberjab_m1408_seed` (targeted suite) and `cyberjab_m1408_full` (full gate), rebuilt from migrations (`m3-e2e-prepare.mjs`, `EXPECTED_HEAD=0048`).
- **Live egress:** 0. Every Run is wrapped in `tests.m8_llm_spy.socket_guard()`; the pilot makes no outbound connection and uses no live Threadlinqs / Vault / OIDC / staging / LLM.

All reports, quotes, inventory revisions, tenant ids and ledger rows are synthetic. No real PII, secrets or `vault://` references.

## Artifacts and digests

| Artifact | SHA-256 |
|---|---|
| `fixtures/reports/m14_synthetic_process_lineage.json` (new) | `1573c31343e22f0315b0955ec07ef92d2bbbb07a83d28fa0fc467f98abfe203d` |
| `fixtures/reports/m14_synthetic_scheduled_task.json` (new) | `e675a42fc137953897fbd2770093d7e765be731cc1edfa2568397ed0ea2d646c` |
| `fixtures/reports/v2_canonical_import_report.json` (read-only, byte-unchanged) | `3958f2884fec9f3d4fdca9e6756ba7b036bbbbde123bacafb884e7ed43068302` |
| `backend/tests/test_m14_pilot_matrix.py` (new, post-CLEAN) | `02b6b216cc34f42f8721b0cafc2e28fec36a5f345a09b5122a91557c5e9dbe0d` |

## Matrix — 9 Runs (3 reports × FULL / PARTIAL / EMPTY)

Each Run uses an isolated `customer_id` and an empty hunting ledger at start. G2/G3/G4 values are `outcome/reasonCode`; coverage is `status matched/required (missing)`; score is `components → value/band`; novelty is `maxSimilarity / lowNovelty`.

| # | report | profile | G2 | G3 | G4 | H1 | coverage | score | novelty | cards | S7 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | m14_synthetic_process_lineage | FULL | PASS/HYPOTHESIS_QUALITY_OK | GO/FEASIBILITY_OK | PASS/QUERY_SAFETY_OK | v2 PROPOSED | READY 4/4 (none missing) | rel=20.0 cov=55.0 nov=25.0 value=100/HIGH | max=0.0 low=False | 1 | - |
| 2 | m14_synthetic_process_lineage | PARTIAL | PASS/HYPOTHESIS_QUALITY_OK | CONDITIONAL/TELEMETRY_GAP | PASS/QUERY_SAFETY_OK | v2 PROPOSED | PARTIAL 3/4 (User missing) | rel=20.0 cov=45.38 nov=25.0 value=90/HIGH | max=0.0 low=False | 1 | - |
| 3 | m14_synthetic_process_lineage | EMPTY | PASS/HYPOTHESIS_QUALITY_OK | NO_GO/TELEMETRY_GAP | - | - | BLOCKED 0/4 (Image,CommandLine,ParentImage,User missing) | rel=20.0 cov=0.0 nov=25.0 value=45/MEDIUM | max=0.0 low=False | 0 | VISIBILITY_GAP_DRAFT |
| 4 | m14_synthetic_scheduled_task | FULL | PASS/HYPOTHESIS_QUALITY_OK | GO/FEASIBILITY_OK | PASS/QUERY_SAFETY_OK | v2 PROPOSED | READY 4/4 (none missing) | rel=20.0 cov=55.0 nov=25.0 value=100/HIGH | max=0.0 low=False | 1 | - |
| 5 | m14_synthetic_scheduled_task | PARTIAL | PASS/HYPOTHESIS_QUALITY_OK | CONDITIONAL/TELEMETRY_GAP | PASS/QUERY_SAFETY_OK | v2 PROPOSED | PARTIAL 3/4 (User missing) | rel=20.0 cov=45.38 nov=25.0 value=90/HIGH | max=0.0 low=False | 1 | - |
| 6 | m14_synthetic_scheduled_task | EMPTY | PASS/HYPOTHESIS_QUALITY_OK | NO_GO/TELEMETRY_GAP | - | - | BLOCKED 0/4 (Image,CommandLine,ParentImage,User missing) | rel=20.0 cov=0.0 nov=25.0 value=45/MEDIUM | max=0.0 low=False | 0 | VISIBILITY_GAP_DRAFT |
| 7 | v2_canonical_import_report | FULL | FAIL/EMPTY_HYPOTHESES | - | - | - | - | - | - | 0 | - |
| 8 | v2_canonical_import_report | PARTIAL | FAIL/EMPTY_HYPOTHESES | - | - | - | - | - | - | 0 | - |
| 9 | v2_canonical_import_report | EMPTY | FAIL/EMPTY_HYPOTHESES | - | - | - | - | - | - | 0 | - |

Result matches the pre-registration in `M14-tickets.md` § M14-08 exactly, including:

- FULL synthetic: coverage READY, G3 `GO`, G4 PASS, score components `{relevance:20, coverage:55, novelty:25}` → value **100/HIGH**.
- PARTIAL (missing `User`): coverage PARTIAL, G3 `CONDITIONAL` with `PROVIDE_TELEMETRY:windows_sysmon:User`, coverage component **45.38** = `55 × (0.30 + 0.70 × 3/4)` quantized HALF_UP, value **90/HIGH** (below FULL), H1 v2 card present.
- EMPTY: coverage BLOCKED (0/4), coverage component 0, G3 `NO_GO` → S7 visibility-gap `HUNT_REPORT_DRAFT` (status `DRAFT`); no v2 H1 card, `hunting.hunt_hypotheses` 0, `hunting.hunt_hypothesis_feedback` 0, `harness.execution_approvals` absent, no `exec` run events, AQL not executed.
- V1-imported `v2_canonical_import_report` (T1566.001 / T1059.001, sparse text): G2 FAIL `EMPTY_HYPOTHESES` on all three profiles, `RUNNING`/`S2` then `NO_GO`/`DONE`, 0 cards, 0 fabricated atoms. Pins differ per profile (G0 PASS).

### Pins per Run

| # | report | profile | reportRevisionId | reportDigest | profileDigest | inventoryDigest |
|---|---|---|---|---|---|---|
| 1 | m14_synthetic_process_lineage | FULL | `e3a4cba7-54e5-4a8a-940b-246269339d55` | `4bac84c5f260a4cddaa96755e84625a0fa83dfb777e73aaa6ecd3f38c4cc4628` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `cb529b9a8b40154cdf63714a52565324d418963af4b7586268374c31a07cbf5c` |
| 2 | m14_synthetic_process_lineage | PARTIAL | `8d50d794-2eda-4958-b37a-72cea0db3d40` | `230ff9f2409874990b789493dd6ad47fc611b3c8f4b3314f1622f5a9dce2969d` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `1835195a291d4d98fa9feebabde1db03003f2dd54d942e67cec1f9cb0b97d937` |
| 3 | m14_synthetic_process_lineage | EMPTY | `e6e6c25c-c1f3-43ea-9bab-3a2dc9829aa2` | `77b34319f55ad4db62edc9a04bf84902517e98c33245cd035c49f4c4c024c675` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `d1ac117afdfe9cb17cd9b42e78f295b31f2a938265c59aa6f9343a9b6b64b2b1` |
| 4 | m14_synthetic_scheduled_task | FULL | `7a9eaf44-1061-485f-a7b7-f9236dde9a5c` | `ee0eabe74e38f5792e4edac0222eb4f7555763d6e127f259b6027c7c8c581877` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `cb529b9a8b40154cdf63714a52565324d418963af4b7586268374c31a07cbf5c` |
| 5 | m14_synthetic_scheduled_task | PARTIAL | `5c38db07-ee92-4cf4-bb48-9952ed849799` | `f48344d6b3df32d3a24b605e87bd707452970885cc781798e95ca11ce5dc2845` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `1835195a291d4d98fa9feebabde1db03003f2dd54d942e67cec1f9cb0b97d937` |
| 6 | m14_synthetic_scheduled_task | EMPTY | `539d061a-0ce1-44da-ac9e-be280025f422` | `3a69b64874e0d0c2e7d43d9f3f13d51eece8531f86ea13da55b2211ace1096ac` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `d1ac117afdfe9cb17cd9b42e78f295b31f2a938265c59aa6f9343a9b6b64b2b1` |
| 7 | v2_canonical_import_report | FULL | `b5e524e7-af6a-4d4c-8cd1-0c8b6ec001a7` | `702080f19bf93e1841ed4b856edb7009c189640a2e53411fd4787eec34c832f6` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `cb529b9a8b40154cdf63714a52565324d418963af4b7586268374c31a07cbf5c` |
| 8 | v2_canonical_import_report | PARTIAL | `898954c6-f01f-42a0-ae92-c61d0ef9f14b` | `01a664aae6f133f6298d633fbe1e68fefca0449ce12aaa6e4ea7821972a10651` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `1835195a291d4d98fa9feebabde1db03003f2dd54d942e67cec1f9cb0b97d937` |
| 9 | v2_canonical_import_report | EMPTY | `5f3857e3-3141-4069-87a3-75ea7765d3b3` | `dbb51938f825f9680784933b1d5980e0332175d2b5987dc7e7c32d32dc6a23b6` | `47f08acd8e28f9029f8c00e41a01f12eca8426e5fa7f297e55572054cd7bd9d7` | `d1ac117afdfe9cb17cd9b42e78f295b31f2a938265c59aa6f9343a9b6b64b2b1` |

## Novelty (warn-only) and H1 human flow

- `test_novelty_warn_only_and_negative_filters`: after a first FULL Run's hypothesis is ACCEPTED, a second report's near-identical hypothesis (same tenant/technique, Jaccard ≥ 0.80) yields `lowNovelty=true`, `LOW_NOVELTY_WARNING` in score reasons, novelty component < 25, value < 100; G2/G3/G4 still PASS and the card reaches H1. Negatives — other tenant, other technique, report older than 180 d, and a 0.79-similarity row — do not trigger. `memory.records` row count unchanged (SQL canary).
- `test_h1_human_flow_rework_and_score_audit_only`: self-review ACCEPT is denied (403, `HARNESS_SELF_REVIEW_DENIED`/`SELF_REVIEW`); `REQUEST_CHANGES` creates a new v2 S2/assessment (`reworkRound=1`, `reviewNote` preserved), old card superseded, ≤ 2 rounds; a second ACCEPT by the reviewer gives `ACCEPTED` + feedback + audit and moves to S6; S6 → H2 → S7 → H3 completes with `HUNT_REPORT` `DRAFT`, `memoryDeferred=true`, **0 deliveries for the tenant**, 0 `memory.records`. Score is audit-only/non-gating: `modelScoreAudit` 0 vs 100 yields identical value/band.

**Fix applied in this Run.** The initial gate failure was `assert _count(seeded, "SELECT count(*) FROM products.deliveries") == 0` → `20 == 0`: an *unscoped global* count that picked up deliveries left by unrelated suites. The assertion is now tenant-scoped (`WHERE customer_id = :c`), matching `test_m11_report_memory.py`. The AC-6 requirement ("доставок 0") is unchanged and strictly stronger: it now counts the deliveries of the Run's own isolated tenant.

## Commands and exit codes

| # | Command | Exit | Output |
|---|---|---|---|
| 1 | `uv run --directory backend pytest -q tests/test_m14_pilot_matrix.py tests/test_m14_contracts_catalogs.py tests/test_m14_assessment_core.py tests/test_m14_s2_g2.py tests/test_m14_s3_g3.py tests/test_m14_s4_g4_h1.py tests/test_m14_cutover_v1.py` (seed DB) | **0** | `281 passed` |
| 2 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **1** | see below (E2E stage only) |
| 2a | ↳ backend `uv run pytest` (full suite, fresh DB) | 0 | `2512 passed, 2 warnings` (0 failed, 0 skipped) |
| 2b | ↳ SQL probes 0027–0048 (`psql -v ON_ERROR_STOP=1`) | 0 | `ALL 00xx … CHECKS PASSED` for every probe |
| 2c | ↳ `pnpm vitest run` (frontend unit) | 0 | `33 files / 366 tests passed` |
| 2d | ↳ `pnpm playwright test` | **1** | `5 failed, 2 did not run, 17 passed` — **pre-existing, out of M14-08 scope; see below** |
| 3 | `uv run --directory backend ruff check .` | 0 | `All checks passed!` |
| 4 | `uv run --directory backend mypy app` | 0 | `Success: no issues found in 219 source files` |
| 5 | `uv run --directory backend lint-imports` | 0 | `Contracts: 2 kept, 0 broken` |
| 6 | `pnpm --dir apps/analyst-web lint` | 0 | eslint clean |
| 7 | `pnpm --dir apps/analyst-web test` | 0 | `366 passed` |
| 8 | `pnpm --dir apps/analyst-web build` | 0 | `built in 1.77s` |
| 9 | `git diff --exit-code f896be9 -- backend/alembic contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/src/api/generated.ts` | 0 | empty (frozen) |
| 10 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist` | 0 | `DENYLIST PASS: 0 hits` |
| 11 | `alembic_version` on the gate DB | 0 | `0048` |

**DB-env skips:** 0 for the final run — both `TEST_DATABASE_URL` and `TEST_DATABASE_URL_MIGRATOR` were set, so no test was skipped.

## Playwright E2E — FAIL, INHERITED (proved on a clean base run)

The full gate stops at the E2E stage. This is an **inherited defect on `main` (`bbf618e`)** — proved by running the E2E stage on a clean worktree with **no M14-08 change**.

**Base-run proof (Step 1).** Clean worktree `…\m14-08-base\wt` at `bbf618e` (detached, no M14-08 files); DB `cyberjab_m1408_full` rebuilt:

| Command | Exit | Result |
|---|---|---|
| `node scripts/m3-e2e-prepare.mjs` | **0** | DB rebuilt to head `0048` |
| `pnpm playwright test` (from `apps/analyst-web`) | **1** | `5 failed, 2 did not run, 17 passed` |

- **Same 5 specs:** `m11-demo`, `m11-runtime.probe`, `m12-copilot`, `ui-pass-v2`, `ui-pass`.
- **Same first failure:** `m11-demo.spec.ts:691` expects `S3`, receives `S2 · Гипотезы`.
- **Same DB evidence:** `harness.gate_results` = **5 × (`G2`, `FAIL`, `EMPTY_HYPOTHESES`)**, runs stuck at `RUNNING`/`S2`.
- **Identical tracked trees:** `bbf618e^{tree}` = `6dcd897^{tree}` = `b34c23bde9c5dd711ee859fc9e7856d408414ffd` (`git diff --quiet bbf618e 6dcd897` → 0).

**Verdict: INHERITED** (not introduced by M14-08). Root cause: the M14-07 cutover made **v2 the default** (merged in `bbf618e`); the E2E demo reports are sparse (no `.exe` / command flags / event fields), so under v2 the S2 stage produces **0 contract-valid proposals** (`EMPTY_HYPOTHESES`). The demo expects S2→S3 and gets a permanent S2, and `seedH1Run` gets `409 CONFLICT` advancing past S2. M14-07's own evidence records E2E/Playwright as **not run** ("вне scope"), so the cutover was merged without an E2E check. `ui-pass` / `ui-pass-v2` fail on UI copy/state expectations (e.g. `/run` renders `Выберите run или запустите новый` while `ui-pass.spec.ts:261` expects `Запусков пока нет`).

Per AC-11 this is recorded as **FAIL** (inherited, not masked). It is a **follow-up ticket**, not an M14-08 gate. M14-08 itself is green on the backend, SQL probes, frontend unit/lint/build, static checks, frozen diff and denylist.
