# M14-01 — v2 contracts, pinned ATT&CK Enterprise v20.2, ATTACK_TELEMETRY v1

- **Ticket:** M14-01 (`M14-tickets.md` §M14-01, lines 102–135; spec `M14-hypothesis-from-report-grill-spec.md` §5.1–5.2, §8.1).
- **Branch / worktree:** `m14-01-contracts-catalogs` in `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m14-01`, based on `origin/main` = `f896be924f4a3605afe5d7ac6e37d11ba3190345`.
- **CLEAN:** `refactor(M14-01): strip test banners, dead alias and wrapper (CLEAN)` on top of candidate `bc8d75a` — removed 8 decorative AC section banners and two redundant `Frozen` labels from the test, corrected two misleading test comments, dropped the unused `AttackCatalog.catalog_version` alias and the `_reject` pass-through wrapper in `attack_catalog.py`. Assertions, payloads, production validation logic, the JSON catalog and its SHA-256 are unchanged (test AST is identical). Post-CLEAN re-run is in §3.
- **Date:** 2026-12-30.
- **Touched files:**
  - `backend/app/modules/hunting/hypothesis_assessment.py` (new) — frozen `HarnessAssessmentModel` v2 assessment contracts, closed lists and constants.
  - `backend/app/modules/hunting/attack_catalog.py` (new) — offline fail-closed ATT&CK catalog model/loader (`ATTACK_CATALOG`).
  - `backend/app/modules/hunting/attack_telemetry.py` (new) — `attack-telemetry-v1` starting catalog, `lookup_telemetry`, `normalize_source_token`, catalog validator.
  - `backend/app/modules/hunting/data/attack_enterprise_v20_2.json` (new) — distilled pinned ATT&CK Enterprise v20.2 snapshot (867 techniques).
  - `backend/app/modules/harness/contracts.py` — added `HypothesisProposalV2`, `seal_hypothesis_proposal_v2`, `PlanRequirementV2`, `HuntPlanV2`, `HuntCardViewV2`; extended `HypothesisProposalBatch` (`schemaVersion: Literal[1, 2]`, `proposals` union, homogeneity validator). v1 model classes unchanged.
  - `backend/tests/test_m14_contracts_catalogs.py` (new) — pure tests for AC1–AC9.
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

## 3. Verification commands (final candidate)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `21 passed, 1 warning in 2.02s` |
| 2 | `uv run --directory backend pytest -q tests/test_m11_core.py` | **0** | `4 passed, 25 skipped, 1 warning in 0.13s` (DB/HTTP tests skipped: `TEST_DATABASE_URL(_MIGRATOR)` not set) |
| 3 | `uv run --directory backend pytest -q tests/test_m10_hunt_card.py tests/test_m11_core.py tests/test_m11_outcome.py tests/test_m11_report_memory.py tests/test_m11_s0_s2.py tests/test_m11_s3_s4_h1.py tests/test_m11_runtime_probes.py tests/test_m13_contracts.py` | **0** | `96 passed, 95 skipped, 1 warning in 3.34s` (DB/HTTP tests skipped: env not set) |
| 4 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 5 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 215 source files` |
| 6 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (`Analyzed 215 files, 862 dependencies`) |
| 7 | `git diff --exit-code f896be9 -- backend/alembic backend/app/modules/hunting/contracts.py backend/app/modules/hunting/technique_requirements.py backend/app/integrations/model_port/cloud_model_adapter.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | empty diff |
| 8 | Frozen-scope broad check: `git diff --exit-code f896be9 --` all §1 frozen files (`backend/alembic`, `hunting/{contracts,technique_requirements,generation_service,review_service,few_shot,hunt_card_generator}.py`, frozen harness files, `relevance/**`, `memory/**`, `products/**`, `copilot/**`, `integrations/**`, `interfaces/analyst_api/**`, both OpenAPI JSONs, `generated.ts`, `HuntHypothesisCardView.tsx`, `App.tsx`) | **0** | empty diff |
| 9 | Static scan of the three new modules for `httpx\|requests\|urllib\|aiohttp\|socket\|psycopg\|sqlalchemy\|technique_requirements` | **0** | `hits=0` in each of `hypothesis_assessment.py`, `attack_catalog.py`, `attack_telemetry.py`; also covered by pytest static test. |
| 10 | Distilled snapshot probe: SHA-256 / size / counts (`867 149 12 497 149`) | **0** | `0ecbb136b7d07c3cff4d9a7c3c3a6005144709d83e415c87dfcc841907208f1b`, 134,114 bytes |

CLEAN re-run after the cleanup: `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` → exit **0**, `21 passed, 1 warning in 2.12s` (same pre-existing warning); `ruff check .` → exit **0**, `All checks passed!`; `mypy app` → exit **0**, `Success: no issues found in 215 source files`; `lint-imports` → exit **0**, `Contracts: 2 kept, 0 broken.`; frozen-scope `git diff --exit-code f896be9 -- backend/alembic backend/app/modules/hunting/contracts.py backend/app/modules/hunting/technique_requirements.py backend/app/integrations/model_port/cloud_model_adapter.py contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` → exit **0** (empty). Distilled JSON SHA-256 unchanged (`0ecbb136…f1b`); parsed AST of the test file is identical to candidate `bc8d75a`.

## 4. What the tests cover

- **AC1 v1 compatibility:** golden digests captured on `f896be9` for `HypothesisProposal` (`b2e31dfd…`), `HypothesisProposalBatch` (`e9160f75…`), `HuntPlan` (`f5cddc05…`), `HuntCardView` (`09d02040…`); round-trips, canonical body digest, no v2 keys in v1 dumps; v1 batch default `schemaVersion=1`; `parse_hypothesis_batch` (untouched `gates.py`) parses both v1 and v2 batches via the union.
- **AC2 v2 digest:** `seal_hypothesis_proposal_v2` deterministic, round-trip, stale `contentDigest` ignored, `runId` excluded, 18 mutation paths (statement, whole assessment fields, catalog versions, profile/inventory pins, reasons, atoms, rule versions, calculatedBy) rejected; `schemaVersion` defaults to 2.
- **AC3 batch homogeneity:** v1↔v2 mixing rejected in both directions (explicit and defaulted batch version), empty v1/v2 batches accepted, 10 accepted / 11 rejected, customer/run binding, v1 extra-key rejection and invalid `schemaVersion` rejection.
- **AC4 assessment invariants:** frozen/extra=forbid on every model; `tenantFeasibility == coverage.status`; coverage count sums (single and multi requirement); quality `PASS` iff empty failures and fixed rule version; score formula `ROUND_HALF_UP` (including `98.5 → 99`), 2-decimal component storage, band thresholds 75/45; novelty 0.80 boundary, 3-decimal max, sorted unique IDs ≤5, fixed window/threshold/corpus; `modelScoreAudit` 0..100 strict or None; `precedentDigests` 0..3; closed atom kinds and discriminator codes; empty `dataRequired` only with `UNKNOWN`; ABLE basis/index rules; all boundary lengths (statement 40/600, why 80/420, contrast 20/420, atoms 2/20, discriminators 1/5, dataRequired 0/10, starter 1/800) and `relatedTechniqueIds` 0..3.
- **AC5 plan/card v2:** `PlanRequirementV2` fields 0..20, `HuntPlanV2` round-trip and default version, v1 plan rejects v2 schema/fields; `HuntCardViewV2` round-trip, non-empty assessment/starterHunt, card tenant binding, reportId compatibility, v1 card view rejects `assessment`/`starterHunt`/`schemaVersion=2`.
- **AC6 catalog:** repo snapshot loads offline, version/source metadata, 867 entries, required lookups (`T1566.001`, `T1059.001`, `T1053.005`, `T1071.001`, `T1003.001`), unknown/malformed IDs → `None`, revoked and deprecated records, 23 malformed-file mutations → `AttackCatalogIntegrityError`, direct `validate()` recheck.
- **AC7 telemetry:** exact 5 starting rows with source/aliases/purpose/fields, active catalog membership, `lookup_telemetry` hit/miss, `normalize_source_token` cases, model rejection of bad version/ID/purpose/source/alias/field/duplicates/counts, and catalog-copy tampering rejected by `validate_telemetry_catalog` (unknown, revoked, deprecated, duplicate rows, key mismatch, injected invalid field).
- **AC8/AC9:** new modules contain no forbidden I/O/legacy imports, do not import `technique_requirements`; fresh-interpreter import under `socket_guard` succeeds and in-process validation/sealing/loading under `socket_guard` succeeds (exit 0).

## 5. Implementation notes / decisions for review

- `HypothesisProposalV2` subclasses the unchanged `HypothesisProposal` so existing typed consumers (`gates.py`, `orchestrator.py`, owned by later M14 tickets) accept the union without editing those out-of-scope files. It overrides `schemaVersion: Literal[2]`, narrows `statement`/`evidence`, adds `relatedTechniqueIds` and `assessment`, and inherits the canonical `contentDigest` validator (which hashes the full v2 dump minus `contentDigest`/`runId`).
- `HypothesisProposalBatch` keeps v1 byte-compatible serialization and digest; the homogeneity validator compares `proposal.schemaVersion` to `batch.schemaVersion` and keeps the tenant/run binding.
- `ATTACK_CATALOG` is loaded and validated at import time from the local JSON; `AttackCatalog` is an immutable dataclass mapping exact IDs to frozen `AttackTechnique` records.
- `TelemetryTechniqueSpec` enforces structural rules plus active membership in `ATTACK_CATALOG`; `validate_telemetry_catalog` revalidates a copied mapping/sequence and also checks an explicitly supplied catalog copy. `ATTACK_TELEMETRY` is an immutable mapping of 5 validated rows.
- `DataRequirement.fields`/`RequirementCoverage` fields are bounded exact-name strings (not forced to the telemetry identifier regex); field pattern `[A-Za-z_][A-Za-z0-9_.-]{0,119}` is enforced on `ATTACK_TELEMETRY` entries as required.

## 6. Not verified / open items

- No PostgreSQL/HTTP run for M14-01: the ticket is pure contracts/catalogs; DB-dependent tests in the regression selection were skipped because `TEST_DATABASE_URL(_MIGRATOR)` are not set in this worktree (25 skipped in `test_m11_core.py`, 95 skipped in the combined selection). No DB migrations/DDL were added or needed.
- No live Threadlinqs/Vault/OIDC/staging/LLM calls; none are used by these modules.
- Downstream behavior (M14-02 assessment functions, G2/G3 branching, S2 emission, UI, pilot) is out of scope and not implemented here; the new modules are not yet called by runtime paths.
- Rollback: revert this single commit; v1 contracts, main and database state are untouched.
