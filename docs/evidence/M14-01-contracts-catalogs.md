# M14-01 — v2 contracts, pinned ATT&CK Enterprise v20.2, ATTACK_TELEMETRY v1

- **Ticket:** M14-01 (`M14-tickets.md` §M14-01, lines 102–135; spec `M14-hypothesis-from-report-grill-spec.md` §5.1–5.2, §8.1).
- **Branch / worktree:** `m14-01-contracts-catalogs` in `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m14-01`, based on `origin/main` = `f896be924f4a3605afe5d7ac6e37d11ba3190345`.
- **Review rework:** commit `fix(M14-01): ...` on top of CLEAN commit `bb253e5` (reviewed candidate `bb253e539173457d2474169e15913a187056e4a7`): closes Reviewer P2-1, P2-2 and P3-2/P3-3/P3-4/P3-5/P3-6; records the P3-1 downstream requirement. Details in §7. Final polish commit `fix(M14-01): align telemetry bounds, idempotent source token, evidence` closes P2-3 and P3-1/P3-R3 and corrects P3-R1/Verifier P3-4 evidence counts. Details in §8.
- **CLEAN:** `refactor(M14-01): strip test banners, dead alias and wrapper (CLEAN)` on top of candidate `bc8d75a` — removed 8 decorative AC section banners and two redundant `Frozen` labels from the test, corrected two misleading test comments, dropped the unused `AttackCatalog.catalog_version` alias and the `_reject` pass-through wrapper in `attack_catalog.py`. Assertions, payloads, production validation logic, the JSON catalog and its SHA-256 are unchanged (test AST is identical). Post-CLEAN re-run is in §3.
- **Date:** 2026-12-30.
- **Touched files:**
  - `backend/app/modules/hunting/hypothesis_assessment.py` (new) — frozen `HarnessAssessmentModel` v2 assessment contracts, closed lists and constants.
  - `backend/app/modules/hunting/attack_catalog.py` (new) — offline fail-closed ATT&CK catalog model/loader (`ATTACK_CATALOG`).
  - `backend/app/modules/hunting/attack_telemetry.py` (new) — `attack-telemetry-v1` starting catalog, `lookup_telemetry`, `normalize_source_token`, catalog validator.
  - `backend/app/modules/hunting/data/attack_enterprise_v20_2.json` (new) — distilled pinned ATT&CK Enterprise v20.2 snapshot (867 techniques). Untouched by the rework (SHA-256 `0ecbb136…f1b`).
  - `backend/app/modules/harness/contracts.py` — added `HypothesisProposalV2`, `seal_hypothesis_proposal_v2`, `PlanRequirementV2`, `HuntPlanV2`, `HuntCardViewV2`; extended `HypothesisProposalBatch` (`schemaVersion: Literal[1, 2]`, `proposals` union, homogeneity validator). v1 model classes unchanged.
  - `backend/tests/test_m14_contracts_catalogs.py` (new) — pure tests for AC1–AC9 plus rework tests.
  - `docs/evidence/M14-01-contracts-catalogs.md` (new, this file).
- **Migrations / runtime / push:** none. Alembic head stays `0048`; no DB, HTTP, OpenAPI, generated TS, UI or live calls. `main` untouched; no push/merge.

## 1. Pinned ATT&CK Enterprise v20.2 source

| Field | Value |
|---|---|
| Official release | `ATT&CK-v20.2` (published `2026-12-23T18:06:09Z`, https://github.com/mitre/cti/releases/tag/ATT%26CK-v20.2) |
| Asset | `enterprise-attack.json` (49,614,819 bytes) |
| `sourceUrl` | `https://github.com/mitre/cti/releases/download/ATT%26CK-v20.2/enterprise-attack.json` |
| `sourceRelease` | `ATT&CK-v20.2` |
| `sourceSha256` (official asset) | `82ad877c34aa191782b1792af212b0efdd01c6bbe3d11fb570ad6765138bec49` |
| Distilled repo file SHA-256 | `0ecbb136b7d07c3cff4d9a7c3c3a6005144709d83e415c87dfcc841907208f1b` |
| Distilled repo file size | 134,114 bytes |
| `catalogVersion` | `attack-enterprise-20.2` |

- The SHA-256 of the downloaded official asset was also checked against the GitHub release API asset digest: `sha256:82ad877c34aa191782b1792af212b0efdd01c6bbe3d11fb570ad6765138bec49` (match).
- Network was used only to download the official release asset into a temp folder before distilling. The repository modules load only the local JSON file.
- Distillation: every `attack-pattern` with a MITRE ATT&CK `external_id` matching `^T[0-9]{4}(\.[0-9]{3})?$` (867 unique IDs), `kill_chain_phases` (`mitre-attack`) → `tactics`, `x_mitre_is_subtechnique` → `isSubTechnique`, `revoked` → `revoked`, `x_mitre_deprecated` → `deprecated`, and technique-to-technique `revoked-by` STIX relationships → sorted `successors` (149 revoked techniques, all with a known successor). Deprecated entries are kept with `deprecated=true`; `x_mitre_deprecated` is `false`/absent for all other entries.
- Snapshot counts: 867 techniques, 149 revoked, 12 deprecated, 497 sub-techniques, 149 entries with successors. Spot checks: `T1566.001` Spearphishing Attachment, `T1099` Timestomp (revoked → `T1070.006`), `T1153` Source (deprecated).

## 2. TDD — RED → GREEN

| Step | Command | Exit | Result / cause |
|---|---|---|---|
| RED | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **1** | Collection `ImportError`: `cannot import name 'HuntCardViewV2' from 'app.modules.harness.contracts'` — v2 models/catalog modules did not exist yet. |
| GREEN | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `21 passed, 1 warning in 2.02s` (warning is the pre-existing Starlette/FastAPI `httpx` testclient deprecation). |
| Rework RED | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` after tightening bounds (before test updates) | **1** | `2 failed, 19 passed` — new upper bounds rejected old 20-atom/10-dataRequired fixtures. |
| Rework GREEN | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `27 passed, 1 warning in 2.10s` (§7). |
| Final rework RED | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` after new alignment/boundary tests and true-max fixture, before code | **1** | `4 failed, 25 passed, 1 warning in 3.36s` — assessment `ExactFieldName`/telemetry bounds not aligned yet, normalize truncation not idempotent. |
| Final rework GREEN | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `29 passed, 1 warning in 2.51s` (§8). |

## 3. Verification commands (base candidate, before rework)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `21 passed, 1 warning in 2.02s` |
| 2 | `uv run --directory backend pytest -q tests/test_m11_core.py` | **0** | `4 passed, 25 skipped, 1 warning in 0.13s` (DB/HTTP tests skipped: `TEST_DATABASE_URL(_MIGRATOR)` not set) |
| 3 | `uv run --directory backend pytest -q tests/test_m10_hunt_card.py tests/test_m11_core.py tests/test_m11_outcome.py tests/test_m11_report_memory.py tests/test_m11_s0_s2.py tests/test_m11_s3_s4_h1.py tests/test_m11_runtime_probes.py tests/test_m13_contracts.py` | **0** | `96 passed, 95 skipped, 1 warning in 3.34s` (DB/HTTP tests skipped: env not set; superseded by seeded run in §7) |
| 4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 215 source files` |
| 6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (`Analyzed 215 files, 862 dependencies`) |
| 7 | `git diff --exit-code f896be9 -- backend/alembic backend/app/modules/hunting/contracts.py backend/app/modules/hunting/technique_requirements.py backend/app/integrations/model_port/cloud_model_adapter.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | empty diff |
| 8 | Frozen-scope broad check: `git diff --exit-code f896be9 --` all §1 frozen files (`backend/alembic`, `hunting/{contracts,technique_requirements,generation_service,review_service,few_shot,hunt_card_generator}.py`, frozen harness files, `relevance/**`, `memory/**`, `products/**`, `copilot/**`, `integrations/**`, `interfaces/analyst_api/**`, both OpenAPI JSONs, `generated.ts`, `HuntHypothesisCardView.tsx`, `App.tsx`) | **0** | empty diff |
| 9 | Static scan of the three new modules for `httpx\|requests\|urllib\|aiohttp\|socket\|psycopg\|sqlalchemy\|technique_requirements` | **0** | `hits=0` in each of `hypothesis_assessment.py`, `attack_catalog.py`, `attack_telemetry.py`; also covered by pytest static test. |
| 10 | Distilled snapshot probe: SHA-256 / size / counts (`867 149 12 497 149`) | **0** | `0ecbb136b7d07c3cff4d9a7c3c3a6005144709d83e415c87dfcc841907208f1b`, 134,114 bytes |

CLEAN re-run after the cleanup: `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` → exit **0**, `21 passed, 1 warning in 2.12s` (same pre-existing warning); `ruff check .` → exit **0**, `All checks passed!`; `mypy app` → exit **0**, `Success: no issues found in 215 source files`; `lint-imports` → exit **0**, `Contracts: 2 kept, 0 broken.`; frozen-scope `git diff --exit-code f896be9 -- backend/alembic backend/app/modules/hunting/contracts.py backend/app/modules/hunting/technique_requirements.py backend/app/integrations/model_port/cloud_model_adapter.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` → exit **0** (empty). Distilled JSON SHA-256 unchanged (`0ecbb136…f1b`); parsed AST of the test file was identical to candidate `bc8d75a` before the review rework.

## 4. What the tests cover (after rework)

- **AC1 v1 compatibility:** golden digests captured on `f896be9` for `HypothesisProposal` (`b2e31dfd…`), `HypothesisProposalBatch` (`e9160f75…`), `HuntPlan` (`f5cddc05…`), `HuntCardView` (`09d02040…`); round-trips, canonical body digest, no v2 keys in v1 dumps; v1 batch default `schemaVersion=1`; `parse_hypothesis_batch` (untouched `gates.py`) parses both v1 and v2 batches via the union. v1 class definitions are unchanged.
- **AC2 v2 digest:** `seal_hypothesis_proposal_v2` deterministic, round-trip, stale `contentDigest` ignored, `runId` excluded, 18 mutation paths rejected; `schemaVersion` defaults to 2. Defaults are populated before hashing: the minimal fixture omits 23 defaulted keys; each of the 25 independently omittable defaulted paths in this fixture also seals when omitted alone (the remaining defaulted fields are coupled to coverage count invariants or forced non-empty by `QUOTE`); explicit defaults produce the same bytes/digest; repeated seal and re-seal of the dump are idempotent; missing required fields and invariant violations fail closed.
- **AC3 batch homogeneity:** v1↔v2 mixing rejected in both directions (explicit and defaulted batch version), empty v1/v2 batches accepted, 10 accepted / 11 rejected, customer/run binding, v1 extra-key rejection and invalid `schemaVersion` rejection.
- **AC4 assessment invariants / tightened bounds:** frozen/extra=forbid on every model; `tenantFeasibility == coverage.status`; coverage count sums; quality `PASS` iff empty failures; score formula `ROUND_HALF_UP`, 2-decimal components, band thresholds 75/45; novelty 0.80 boundary, 3-decimal max, sorted unique IDs ≤5, fixed window/threshold/corpus; `modelScoreAudit` 0..100 strict or None; `precedentDigests` 0..3; closed atom kinds/discriminator codes; empty `dataRequired` only with `UNKNOWN`; ABLE basis/index rules. Boundary values after rework: statement 40/600, why 80/420, contrast 20/420, atoms 2/8 (value 1..500), discriminators 1/3 (atomIndexes 1..10), dataRequired 0/5, evidence 1/5, `fields` 0..10 (name 1..100, pattern `^[A-Za-z_][A-Za-z0-9_.-]{0,99}$`), quality failures 0..10 (detail ≤300), score reasons 0..10, coverage requirements 0..5, gapCodes 0..10, starter 1/800, relatedTechniqueIds 0..3. Just-outside values rejected.
- **AC5 plan/card v2:** `PlanRequirementV2` fields 0..20 (unchanged, not part of assessment budget), `HuntPlanV2` round-trip/default version, v1 plan rejects v2 schema/fields; `HuntCardViewV2` round-trip, required non-empty assessment/starterHunt, card tenant binding, reportId compatibility, v1 card view rejects `assessment`/`starterHunt`/`schemaVersion=2`.
- **AC6 catalog:** repo snapshot loads offline, version/source metadata, 867 entries, required lookups, unknown/malformed IDs → `None`, revoked/deprecated records, malformed-file mutations → `AttackCatalogIntegrityError`, direct `validate()` recheck.
- **AC7 telemetry:** exact 5 starting rows with source/aliases/purpose/fields, active catalog membership, `lookup_telemetry` hit/miss, `normalize_source_token` cases, model rejection of bad version/ID/purpose/source/alias/field/duplicates/counts, catalog-copy tampering rejected, empty catalog `{}`/`[]` rejected, injected `attack_catalog` only narrows (missing/revoked row rejected). Telemetry field bounds equal assessment (`TelemetryField` is `ExactFieldName`): ≤10 fields, each 1..100 chars with the shared pattern; every catalog row converts to `DataRequirement`/`RequirementCoverage`, while 11 fields or a 101-char name is rejected by both the row model and `validate_telemetry_catalog`.
- **New rework tests:** body-budget test (reads `262144` from `0045_harness_schema.py`, builds three true-maximum v2 proposals including 100-char catalog versions and `modelScoreAudit=100`, asserts canonical bytes ≤ 240 000 and < 262 144 plus jsonb separator estimate); strict numeric/bool rejection on `WorkflowScore`/`ScoreComponents`/`Novelty`; source-token fixed points vs `normalize_source_token`; boundary/idempotency tests for source-token normalization (leading/trailing underscore, 80/81 chars, empty result); telemetry→assessment consistency test; native UUID sealing/v1 parity; documented v2 inheritance hazard for M14-03/M14-05.
- **AC8/AC9:** new modules contain no forbidden I/O/legacy imports, do not import `technique_requirements`; fresh-interpreter import under `socket_guard` succeeds and in-process validation/sealing/loading under `socket_guard` succeeds (exit 0).

## 5. Implementation notes / decisions for review

- `HypothesisProposalV2` subclasses the unchanged `HypothesisProposal` so existing typed consumers (`gates.py`, `orchestrator.py`, owned by later M14 tickets) accept the union without editing those out-of-scope files. It overrides `schemaVersion: Literal[2]`, narrows `statement`/`evidence` (`1..5`), adds `relatedTechniqueIds` and `assessment`, and inherits the canonical `contentDigest` validator (hashes the full v2 dump minus `contentDigest`/`runId`).
- `seal_hypothesis_proposal_v2` validates the payload once against a private draft model with the same fields minus `contentDigest` (`create_model`, so defaults and field constraints cannot drift from `HypothesisProposalV2`), dumps it in JSON mode, removes `runId`, hashes it, then validates the full model with the computed digest. `_jsonable` converts native `uuid.UUID` to `str`, so top-level/nested UUIDs work for both seal helpers; v1 JSON-shaped payloads are unchanged.
- `HypothesisProposalBatch` keeps v1 byte-compatible serialization and digest; homogeneity compares `proposal.schemaVersion` to `batch.schemaVersion` and keeps tenant/run binding.
- `ATTACK_CATALOG` is loaded and validated at import time from the local JSON; `AttackCatalog` is an immutable dataclass mapping exact IDs to frozen `AttackTechnique` records.
- `TelemetryTechniqueSpec` enforces structural rules plus active membership in `ATTACK_CATALOG`; `validate_telemetry_catalog` revalidates a copied mapping/sequence, rejects an empty result, and also checks an explicitly supplied catalog copy (injected catalog can only narrow). `ATTACK_TELEMETRY` is an immutable mapping of 5 validated rows.
- `DataRequirement.source` / `RequirementCoverage.source` use `^[a-z0-9]+(?:_[a-z0-9]+)*$` (1..80), the exact fixed-point set of `normalize_source_token`; telemetry source/alias pattern aligned to the same shape. Dots, dashes, leading/trailing underscores and doubled underscores are rejected.
- `TelemetryField` is the same annotated type as assessment `ExactFieldName` (`^[A-Za-z_][A-Za-z0-9_.-]{0,99}$`, 1..100 chars), and `TelemetrySourceSpec.fields` is capped at 10, so catalog rows cannot exceed what `DataRequirement`/`RequirementCoverage` accept.
- `normalize_source_token` keeps `.strip("_")` beyond the literal ticket steps (documented deviation, chosen so canonical tokens have no leading/trailing underscore) and applies `.rstrip("_")` after the 80-character cut: `"__Sysmon__" → "sysmon"`, `"___---!!!" → ""`, `"a..b" → "a_b"`, `"windows.sysmon-v1" → "windows_sysmon_v1"`, `"a"*79 + "_" + "b"*10 → "a"*79`. Every non-empty result is a fixed point and valid `SourceToken`; empty is returned only when the input has no alphanumeric content and is rejected by every `SourceToken` consumer. Docstring and tests record this.
- `WorkflowScore.value` is strict `int`; `ScoreComponents` and `Novelty.maxSimilarity`/`threshold` are strict `float` (reject numeric strings/bools; ints convert losslessly); `Novelty.lowNovelty` is strict `bool`. `windowDays` remains `Literal[180]` (Pydantic does not support strict on literals; `180.0` is still accepted as `180`).

## 6. Not verified / open items

- Base candidate had no PostgreSQL/HTTP run (skipped). The rework ran the 8 adjacent harness files on a disposable migrated+seeded DB: **191 passed, 0 skipped** (§7), DB dropped afterwards (`REMAINING []`). No migrations/DDL were added; head stays `0048`.
- No live Threadlinqs/Vault/OIDC/staging/LLM calls; none are used by these modules.
- Downstream behavior (M14-02 assessment functions, G2/G3 branching, S2 emission, UI, pilot) is out of scope and not implemented here; the new modules are not yet called by runtime paths.
- **M14-03 obligation (P3-1):** `gates.py` and `stages/card_composition.py` are frozen for M14-01. M14-03 MUST branch G2 on `schemaVersion` before any v2 emission and MUST add a regression test that a v2 batch cannot receive a v1-only PASS (`HYPOTHESIS_QUALITY_OK`); M14-04/M14-05 MUST add equivalent `schemaVersion` branches for plan/card/query consumers. A documenting test in `test_m14_contracts_catalogs.py` pins the current hazard (`HypothesisProposal.model_validate(v2_instance)` returns the same v2 object; JSON path rejects), without touching frozen code.
- **Body-budget measurement model (P2-2):** measurements use single-byte ASCII fill at all upper bounds (same convention as the Reviewer probe). `canonical_body` uses `ensure_ascii=False`; non-ASCII characters take 2–4 UTF-8 bytes and control characters up to 6 JSON bytes, so a payload filled with multibyte/escaped characters could exceed the budget. If v2 must guarantee the limit for arbitrary Unicode at maxima, a later ticket needs a byte-level check or tighter text bounds; with ASCII synthetic maxima the budget has >44 KB headroom (§7).
- Rollback: revert this single commit; v1 contracts, main and database state are untouched.

## 7. Review rework (2026-12-30, on top of `bb253e5`)

| Finding | Resolution | Tests / evidence |
|---|---|---|
| **P2-1** valid payload without defaulted fields failed seal | `seal_hypothesis_proposal_v2` validates a digest-free draft (`_V2_SEAL_DRAFT`, same fields via `create_model`), hashes the JSON-mode dump minus `runId` after defaults are populated, then validates the full model | minimal payload (omits 23 defaulted keys) + 25 individually omitted default paths + explicit-defaults byte/digest equality + repeat/idempotency/`runId` independence; missing required/invariant violations still fail |
| **P2-2** 3 max v2 proposals exceeded 262 144 B | tightened upper bounds (table below); v1 classes/bounds untouched; `StarterHunt.summary` stays 1..800; minima from OQ-09 unchanged | `test_v2_max_three_proposal_batch_fits_artifact_body_budget` |
| **P3-3** numeric/bool coercion | strict int/float/bool on `WorkflowScore`, `ScoreComponents`, `Novelty` | `test_score_and_novelty_reject_numeric_and_bool_coercion` |
| **P3-4** source token regex vs normalizer | `SourceToken` = fixed points of `normalize_source_token` (`^[a-z0-9]+(?:_[a-z0-9]+)*$`, 1..80); telemetry pattern aligned | `test_source_tokens_are_fixed_points_of_normalize_source_token` |
| **P3-5** empty telemetry catalog accepted | `validate_telemetry_catalog` rejects empty result with `TelemetryCatalogIntegrityError`; injected `attack_catalog` only narrows | empty `{}`/`[]`, missing/revoked under injected catalog |
| **P3-6** native UUID raised `TypeError` | `_jsonable` converts `uuid.UUID` to `str`; v2 draft accepts native UUIDs top-level and nested; v1 seal handles them with golden digest unchanged | `test_seal_and_validate_accept_native_uuid_values` |
| **P3-2** `.strip("_")` beyond literal steps | kept and documented (docstring, evidence, tests) | `test_normalize_source_token`, `test_source_tokens_are_fixed_points_of_normalize_source_token` |
| **P3-1** inheritance hazard | frozen files untouched; downstream obligation recorded in §6 and in a documenting test | `test_v2_inheritance_hazard_is_documented_for_m14_03_and_m14_05` |

### New upper bounds (v2 only; v1 unchanged)

| Field | Before | After |
|---|---|---|
| `HypothesisProposalV2.evidence` | 1..10 | **1..5** |
| `HypothesisAssessment.dataRequired` | 0..10 | **0..5** |
| `HypothesisAssessment.discriminators` | 1..5 | **1..3** |
| `HypothesisAssessment.evidenceAtoms` | 2..20 | **2..8** |
| `EvidenceAtom.value` | ≤2000 | **≤500** |
| `ExactFieldName` (requirement/coverage/telemetry field names) | ≤200, any text | **≤100, `^[A-Za-z_][A-Za-z0-9_.-]{0,99}$`** |
| `TelemetryField` / `TelemetrySourceSpec.fields` | ≤120 chars, ≤20 fields | **same as `ExactFieldName` (≤100), ≤10 fields** |
| `DataRequirement.fields` | ≤20 | **≤10** |
| `RequirementCoverage.requiredFields/matchedFields/missingFields` | ≤20 | **≤10** |
| `TelemetryCoverage.requirements` | ≤10 | **≤5** |
| `TelemetryCoverage.gapCodes` | ≤20 | **≤10** |
| `Discriminator.atomIndexes` | 1..20 | **1..10** |
| `QualityCheck.failures` | ≤100 | **≤10** |
| `QualityFailure.detail` | ≤1000 | **≤300** |
| `WorkflowScore.reasons` | ≤20 | **≤10** |

Kept: statement 40..600, why 80..420, legitimateContrast 20..420, able text ≤500, discriminator statement ≤300, relatedTechniqueIds 0..3, precedentDigests 0..3, matchedHypothesisIds ≤5 (128 chars), StarterHunt.summary 1..800, coverages counts/gap codes strings ≤200.

### Worst-case body measurement (`test_v2_max_three_proposal_batch_fits_artifact_body_budget`)

- Method: all bounded strings at their upper bounds with single-byte ASCII fill (including 100-character `attackCatalogVersion`/`telemetryCatalogVersion`), `modelScoreAudit=100`, all arrays at upper bounds, invariants satisfied (`PARTIAL` coverage, 5 requirements × 10 fields, quality `FAIL` with 10 failures, etc.); sealed with `seal_hypothesis_proposal_v2`; batch validated as `HypothesisProposalBatch(schemaVersion=2, proposals=[max, max, max])`; `len(canonical_body(batch).encode("utf-8"))`.
- Before (base `bb253e5` bounds): single **395 534** bytes, triple **1 186 771** bytes (our probe with the same ASCII-fill convention; Reviewer measured 389 388 / 1 168 299 with a slightly different fill).
- Previous fixture (realistic catalog pins, `modelScoreAudit=None`): single 71 771, triple canonical 215 482, jsonb estimate 217 625.
- After (new bounds, true-maximum fixture): single **71 929** bytes (≤ 80 000), triple canonical **215 956** bytes (≤ 240 000 target by **24 044**; **46 188** bytes below 262 144). jsonb `body::text` estimate (one space after each `:`/`,`): **218 099** bytes, still **44 045** below the `0045` check `octet_length(body::text) <= 262144`. These numbers match Reviewer's independent worst-case construction (71 929 / 215 956) and actual PostgreSQL jsonb `body::text` measurement (218 099).
- The test reads the limit from `backend/alembic/versions/0045_harness_schema.py` (`262144`) instead of hard-coding it, asserts the batch is 3 validated `HypothesisProposalV2` items and asserts all counts/lengths (including the 100-char catalog versions and `modelScoreAudit=100`) are actually at the new maxima.

### Rework verification commands (final)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `27 passed, 1 warning in 2.10s` on the §7 rework; final polish `29 passed, 1 warning in 2.51s` (§8) |
| 2 | `uv run --directory backend pytest -q` over the 8 adjacent harness files on disposable seeded DB `cyberjab_m1401_rework_seed` (migrated `0048`) | **0** | `191 passed, 1 warning in 129.06s`; DB dropped, `REMAINING []` |
| 3 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 4 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 215 source files` |
| 5 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (`Analyzed 215 files, 863 dependencies` after telemetry imports the shared field type) |
| 6 | `git diff --exit-code f896be9 -- backend/alembic backend/app/modules/hunting/contracts.py backend/app/modules/hunting/technique_requirements.py backend/app/integrations/model_port/cloud_model_adapter.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | empty diff |
| 7 | `git diff --exit-code bb253e5 -- backend/app/modules/hunting/data/attack_enterprise_v20_2.json`; SHA-256 | **0** | JSON unchanged; `0ecbb136b7d07c3cff4d9a7c3c3a6005144709d83e415c87dfcc841907208f1b` |
| 8 | `git diff --check` | **0** | clean |
| 9 | `git diff --stat` (rework delta) | — | 5 files (4 code/test + evidence); touches only `contracts.py`, `hypothesis_assessment.py`, `attack_telemetry.py`, `test_m14_contracts_catalogs.py`, this evidence; `attack_catalog.py`, JSON catalog, frozen files untouched |

## 8. Final polish rework (P2-3, P3-1/P3-R3, P3-R1/Verifier P3-4)

| Finding | Resolution | Tests / evidence |
|---|---|---|
| **P2-3** telemetry bounds wider than assessment | `ExactFieldName` is now `^[A-Za-z_][A-Za-z0-9_.-]{0,99}$`, 1..100; `TelemetryField` is the same annotated type; `TelemetrySourceSpec.fields` max_length is 10 | `test_telemetry_catalog_rows_fit_assessment_and_catalog_rejects_wide_rows`: every `ATTACK_TELEMETRY` row (all requirements) converts to `DataRequirement` and `RequirementCoverage`; `validate_telemetry_catalog` rejects constructed 11-field and 101-char-name rows; row model rejects 10/100 outside bounds |
| **P3-1 / P3-R3** `normalize_source_token` trailing `_` after 80-char cut | returns `collapsed[:80].rstrip("_")`; non-empty result is always a fixed point and valid `SourceToken`; input without alphanumerics returns `""` and is rejected by all `SourceToken` consumers | `test_normalize_source_token_is_idempotent_and_valid_at_boundaries`: `"a"*79 + "_" + "b"*10 → "a"*79`, leading/trailing underscores, 80/81 chars, repeated normalization, empty cases; `test_normalize_source_token` updated |
| **P3-R1 / P3-4** evidence wording vs fixture | fixture `_max_v2_payload` now at true maxima: 100-char catalog versions, `modelScoreAudit=100`; evidence states 23 keys omitted by minimal fixture and 25 individually omittable defaulted paths tested (plus defaults coupled to invariants / forced by `QUOTE`); §7 wording corrected | budget test asserts the new maxima; measured single **71 929**, triple **215 956**, jsonb estimate **218 099** (§7) |

### Final polish verification commands

| # | Command | Exit | Output / counts |
|---|---|---:|---|
| 1 | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `29 passed, 1 warning in 2.51s` (pre-existing Starlette/httpx warning) |
| 2 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 3 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 215 source files` |
| 4 | `uv run --directory backend lint-imports` | **0** | `Analyzed 215 files, 863 dependencies`; `Contracts: 2 kept, 0 broken.` |
| 5 | `git diff --exit-code f896be9 -- backend/alembic backend/app/modules/hunting/contracts.py backend/app/modules/hunting/technique_requirements.py backend/app/integrations/model_port/cloud_model_adapter.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | empty diff |
| 6 | `git diff --exit-code -- backend/app/modules/hunting/attack_catalog.py backend/app/modules/hunting/data/attack_enterprise_v20_2.json`; SHA-256 / size | **0** | unchanged; `0ecbb136b7d07c3cff4d9a7c3c3a6005144709d83e415c87dfcc841907208f1b`, 134,114 bytes |
| 7 | `git diff --check` | **0** | clean |
| 8 | `git diff --stat f896be9` (full candidate) | — | 7 files; final polish delta touches `attack_telemetry.py`, `hypothesis_assessment.py`, `test_m14_contracts_catalogs.py`, this evidence only |

- Not rerun in §8: the seeded adjacent harness suite (191 passed in §7) and live/DB flows; M14-01 modules have no runtime callers and the polish delta touches only these contracts/tests/evidence. Unicode residual and `gates.py` inheritance obligation remain documented open outside M14-01 AC11 (P3-2 / P3-1 inheritance).
