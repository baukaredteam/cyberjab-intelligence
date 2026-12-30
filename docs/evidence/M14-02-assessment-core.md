# M14-02 — Pure assessment core: atoms/shapes, quality, coverage, novelty, score, starter hunt

- **Ticket:** M14-02 (`M14-tickets.md` §M14-02, lines 176–221; spec `M14-hypothesis-from-report-grill-spec.md` §5.2–5.5, §8.1).
- **Branch / worktree:** `m14-02-assessment-core` in `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m14-02`, based on `origin/main` = `8e90aff` (merge of M14-01 `ae79d4a`, whose base was `f896be9`).
- **CLEAN:** `refactor(M14-02): strip AC banners, dead constants and duplicate test args (CLEAN)` on top of candidate `74feb1d` — removed 13 decorative AC section banners, 5 inline imports, a tautological assertion and 3 verbose `assess_quality` call duplicates in the test; consolidated the duplicated `assess_proposal` argument dicts into `_proposal_args` and allowed `_quality` to override `allowed_techniques`; dropped unused `_RELEVANCE_SCORE`/`_SIGNAL_FIELDS`, a redundant `matched_fields = []`, an unused `_name` and `is False` in `hypothesis_evaluation.py`. Public API and function signatures are AST-identical; all lexicon phrases, codes, bounds and scoring math are unchanged. Post-CLEAN re-run in §2 row 12.
- **Date:** 2026-12-30 (America/Los_Angeles).
- **Touched files (all new, 4 files):**
  - `backend/app/modules/harness/shape_lexicon.py` — `shape-lexicon-v1`: published banned shapes + en/ru phrases, `ATOM_KINDS`, `DISCRIMINATOR_CODES`, atom regexes/exclusions, `NOVELTY_STOPWORDS`, `WHY_PLACEHOLDERS`, `CONTRAST_CUES`, `NEGATIONS`, `has_unsafe_text`, `matched_banned_shapes`, `novelty_tokens`.
  - `backend/app/modules/harness/hypothesis_evaluation.py` — pure evaluation functions: `extract_evidence_atoms`, `extract_discriminators`, `assess_quality`, `assess_coverage`, `assess_novelty`, `score_assessment`, `assess_proposal`, `plan_v2_requirements` (`V2PlanSpec`), `compose_starter_hunt`.
  - `backend/tests/test_m14_assessment_core.py` — 145 pure tests covering AC1–AC13.
  - `docs/evidence/M14-02-assessment-core.md` (this file).
- **Migrations / runtime / push:** none. Alembic head stays `0048`; no DB, HTTP, OpenAPI, generated TS, UI or live calls. `main` untouched; no push/merge.

## 1. TDD — RED → GREEN → REFACTOR

| Step | Command | Exit | Result / cause |
|---|---|---|---|
| RED | `uv run --directory backend pytest -q tests/test_m14_assessment_core.py` | **2** | Collection `ModuleNotFoundError: No module named 'app.modules.harness.hypothesis_evaluation'` — evaluation module did not exist yet. |
| GREEN 1 | `uv run --directory backend pytest -q tests/test_m14_assessment_core.py` | **1** | `123 failed, 20 passed` after first implementation; root causes: missing `EVENT_FIELD` pattern in `_ATOM_PATTERNS`, `_allowed_source_tokens` reading `TelemetryTechniqueSpec.source` instead of `spec.requirements[*].source`, `extract_discriminators` not accepting mappings, `_assessment`/`_grounded` test-helper contract violations, and two test math errors (Jaccard union 23 vs 16; coverage component 29.33 vs 29.67). |
| GREEN 2 | `uv run --directory backend pytest -q tests/test_m14_assessment_core.py` | **1** | `3 failed, 140 passed` — explicit empty `evidenceAtoms` silently re-extracted instead of failing closed; `_assessment` helper lacked `dataRequired`; gap prefix used `matchedSource` instead of requirement `source`. |
| GREEN final | `uv run --directory backend pytest -q tests/test_m14_assessment_core.py` | **0** | `145 passed, 1 warning in 7.05s` (warning is the pre-existing Starlette/FastAPI `httpx` testclient deprecation). |
| REFACTOR | Strict `AtomKind`/`DiscriminatorCode` literals, self-contained `_legacy_available` (no import of `stages/planner.py`), regex-based restatement detection, extra `LENGTH_BOUND` checks on optional assessment sections | **0** | All 145 tests, ruff, mypy and lint-imports green. |

## 2. Verification commands (final tree)

| # | Command | Exit | Output / counts |
|---|---|---|---|
| 1 | `uv run --directory backend pytest -q tests/test_m14_assessment_core.py` | **0** | `145 passed, 1 warning in 7.05s` |
| 2 | `uv run --directory backend pytest -q tests/test_m14_contracts_catalogs.py` | **0** | `29 passed, 1 warning in 2.70s` |
| 3 | `uv run --directory backend pytest -q tests/test_m14_assessment_core.py tests/test_m14_contracts_catalogs.py` | **0** | `174 passed, 1 warning in 9.29s` |
| 4 | `uv run --directory backend pytest -q tests/test_m10_hunt_card.py tests/test_m11_core.py tests/test_m11_outcome.py tests/test_m11_report_memory.py tests/test_m11_s0_s2.py tests/test_m11_s3_s4_h1.py tests/test_m11_runtime_probes.py tests/test_m13_contracts.py` | **0** | `96 passed, 95 skipped, 1 warning in 5.55s` (DB/HTTP tests skipped: `TEST_DATABASE_URL(_MIGRATOR)` not set) |
| 5 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| 6 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 217 source files` |
| 7 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` (`Analyzed 217 files, 868 dependencies`) |
| 8 | `git diff --exit-code 8e90aff -- backend/app/modules/harness/contracts.py backend/app/modules/hunting/contracts.py backend/alembic` | **0** | empty diff (branch base `8e90aff` = current `main`) |
| 9 | `git diff --stat f896be9 8e90aff -- backend/app/modules/harness/contracts.py backend/app/modules/hunting/contracts.py backend/alembic` | **0** | `contracts.py \| 138 +++-` — entirely merged M14-01, no M14-02 changes to frozen/contract files |
| 10 | Static forbidden-import scan of the two new modules (`sqlalchemy\|httpx\|requests\|urllib\|aiohttp\|socket\|psycopg\|cloud_model_adapter\|memory\.\|technique_requirements`) | **1** (rg: no hits) | `hits=0` in both modules; enforced by `test_new_modules_are_pure` under `socket_guard` |
| 11 | `socket_guard()` around `assess_proposal` (integration test) and around import of both new modules | **0** | no network calls; functions accept no model text and no SQLAlchemy session |
| 12 | post-CLEAN: `pytest` ×2, `ruff check .`, `mypy app`, `lint-imports`, frozen `git diff --exit-code 8e90aff` | **0** | `145 passed in 7.10s`; `29 passed in 2.04s`; `All checks passed!`; `217 source files`; `2 kept, 0 broken`; frozen diff empty |

## 3. Implementation notes / decisions for review

- **Atoms:** exact substrings of `evidence[quoteIndex].quote`; overlapping candidates resolved by earliest start, longest span, then kind priority, so a full path wins over its embedded executable name; dedup by `casefold` + collapsed whitespace; capped at 8. Exclusions cover technique IDs, bare tool names, generic/login/suspicious words, bare time windows, backtick-wrapped spans, technique names from the pinned catalog and unsafe link strings.
- **Discriminators:** deterministic 1:1 mapping from atom kind to closed `DISCRIMINATOR_CODES`, with `atomIndexes` pointing into `evidenceAtoms` (not `evidence`); statement includes the atom value, stays 1..300 chars.
- **Quality:** all 16 code families implemented; failures sorted by `(code, field, detail)`, deduplicated and capped at 10 (`QualityCheck.failures` bound); `detail` ≤300 and `field` ≤200. Banned-shape phrase matching normalizes case/whitespace and uses word-boundary regex plus the en/ru restatement pattern; only `statement`, `able.behavior`, `able.evidenceToLookFor` and `discriminator.statement` trigger `BANNED_SHAPE_*`, plus structural `IOC_ONLY` / `TECHNIQUE_RESTATEMENT` / `ADVISORY_SUMMARY` rules on `statement`. `why` length and atom-grounding produce `WEAK_WHY`; `legitimateContrast` length/cue/negation produce `MISSING_LEGITIMATE_CONTRAST`.
- **Coverage:** aliases derived from `ATTACK_TELEMETRY` rows matching the requirement source; `log_sources` and `fields` matched by normalized `scope`/`source` (and `name` for log sources), exact case-sensitive field `name`, and `status_code ∈ {source_sampled, verified}`; `declared` never matches. `matchedSource` = lexicographically first sampled/verified `log_sources[].name`, else raw `fields[].source` of the first matched field, else `None`. `gapCodes` sorted unique from `MISSING_SOURCE`, `DECLARED_ONLY`, `MISSING_FIELD`, `UNKNOWN_CATALOG`.
- **Score:** `Decimal` + `ROUND_HALF_UP` throughout: components 2 decimals, total integer, bands 75/45; `reasons` use `RELEVANCE_G0_MATCH=20`, `COVERAGE=<STATUS>`, `NOVELTY_MAX_SIMILARITY=<0.000>` plus `LOW_NOVELTY_WARNING`; `modelScoreAudit` validated 0..100 and ignored by the formula.
- **Novelty:** `[a-z0-9]{3,}` minus `NOVELTY_STOPWORDS`, Jaccard rounded HALF_UP to 3 decimals, tenant+primary-technique-scoped, `report_id !=` current, `now-180d <= created_at <= now`, no status filter, `matchedHypothesisIds` = sorted IDs at `maxSimilarity > 0`, capped at 5.
- **Plan spec:** `requirements` follow `proposals × coverage.requirements` without deduplication; `UNKNOWN` emits one legacy source-only requirement per proposal (`fields=()`); gaps use the normalized requirement `source` (`source:field` for `PARTIAL`, `source` for `BLOCKED`), conditions `PROVIDE_TELEMETRY:<gap>` truncated to 200, sorted unique; feasibility `NO-GO` when no requirements or no available requirement, `CONDITIONAL` when any gap with ≥1 available, else `GO`.
- **Starter hunt:** English template with `technique_id`, methodology and atom values only; links/zero-width/bidi stripped; word-boundary truncation to ≤800; no `Precedent:`.

## 4. AC coverage map

| AC | Tests |
|---|---|
| 1 | `test_atom_kinds_are_exact_substrings` (8 kinds), `test_atom_exclusions_and_deduplication`, `test_atoms_keep_valid_quote_index_across_multiple_quotes` |
| 2 | `test_quality_positive_baseline`, `test_quality_fabricated_atom_and_bad_quote_index`, `test_quality_insufficient_distinct_atoms`, `test_quality_discriminator_bounds_and_grounding`, `test_quality_deterministic_failure_order` |
| 3 | `test_banned_shapes_trigger_on_signal_fields` (8 codes × 2 languages × 4 fields = 64), `test_banned_shapes_do_not_trigger_on_why_or_contrast` (16), `test_unsafe_text_codes` (6), `test_structural_banned_shapes`, `test_lexicon_contracts` |
| 4 | `test_weak_why` (3), `test_why_without_atom_is_weak`, `test_why_boundaries_pass` (3), `test_missing_legitimate_contrast` (4), `test_contrast_boundaries_pass` (3) |
| 5 | `test_attack_primary_and_related_rules`, `test_related_grounded_in_verified_quote_passes` |
| 6 | `test_able_quote_fields_require_quote_basis` (2), `test_able_context_fields_allow_non_quote_basis` (2), `test_able_text_length_bound`, `test_quality_pin_and_verification_codes` |
| 7 | `test_coverage_full_ready`, `test_coverage_missing_field_is_partial`, `test_coverage_declared_only_is_blocked`, `test_coverage_same_field_name_in_other_source_does_not_match`, `test_coverage_alias_and_scope_normalization`, `test_coverage_empty_fields_and_empty_inventory`, `test_coverage_unknown_for_empty_data_required` |
| 8 | `test_novelty_exact_jaccard_and_half_up`, `test_novelty_filters_tenant_technique_report_and_window`, `test_novelty_threshold_boundaries_and_top_five` |
| 9 | `test_score_table`, `test_score_partial_half_up_and_boundaries` |
| 10 | `test_assess_proposal_full_and_deterministic`, `test_assess_proposal_unknown_technique_and_no_atoms_fail_closed`, `test_extract_discriminators_are_grounded` |
| 11 | `test_plan_spec_ready_partial_blocked_unknown`, `test_plan_spec_gap_sorting_uniqueness_and_condition_prefix` |
| 12 | `test_compose_starter_hunt` |
| 13 | `test_new_modules_are_pure`, `test_length_bound_on_optional_assessment_sections`, plus shell freeze/lint gates in §2 |

## 5. Unverified / open items

- No seeded PostgreSQL, no DB-gated tests (`TEST_DATABASE_URL(_MIGRATOR)` unset), no live Threadlinqs/Vault/OIDC/LLM, no staging or deploy — per OQ-14A and ticket §M14-02 «Вне scope».
- Runtime consumers S2/G2/S3/G3/S4/H1 (M14-03…M14-05) and UI (M14-06) are not wired yet; the assessment core is called only by pure tests.
- Downstream integration decision for M14-04: `PlanRequirementV2.source` uses `matchedSource` (inventory name, bounded 1..200) while `telemetryGaps`/`conditions` use the normalized requirement `source`; this keeps conditions stable across inventory display names.
- Ticket AC13 literally names `git diff --exit-code f896be9 -- ...`, but the current base is `8e90aff` (M14-01 merged). Against `f896be9` there is a 135-line/3-deletion diff in `backend/app/modules/harness/contracts.py` coming exclusively from merged M14-01; against the actual base `8e90aff` the frozen-scope diff is 0.
