# M5 — Hypothesis Studio

Status: specification for implementation under TDD. Derived from the owner-approved
scope in `docs/cyberjab/scope-m5-hypothesis-studio.md` and the merged M4 contract in
`docs/cyberjab/spec-m4-assessment.md`. No implementation, no provider call, no model
call, no migration and no merge is included in this branch. This document does not
approve delivery, a migration or a deployment.

## Scope

M5 adds the hypothesis layer on top of the merged M1–M4 stores:

- a customer-scoped hypothesis with immutable revisions and a review journal;
- three analytic origins and a stored, reference-based analytic basis;
- the SMART and ABLE completeness standard;
- a five-dimension, 1–3 quality rubric with a stored threshold, per-score
  explanations and a human decision on every AI assessment;
- telemetry gap assessment on six dimensions with `UNKNOWN` as a first-class value
  and a separate feasibility decision, including `NOT_AUTHORIZED`;
- an input snapshot with a composed digest, stale-input detection and provenance;
- deterministic gates that no model can relax;
- a manual authoring path and an AI-assisted path over the same gates;
- an advisory, structured AI challenge;
- single-customer, multi-customer and global-triage modes with strict customer
  isolation;
- an independent human review and an M6 handoff record.

M5 depends on M1–M4 as merged into `main`:

| Depends on | What M5 reuses | Evidence |
| --- | --- | --- |
| M1 Customer Registry | customer identity, grant, `404` uniformity | `backend/customer_registry.py:38-43`, `:158-167` |
| M2 customer context | `context.db`, grant check, capabilities, audit, inventory revisions, PIR revisions, relevance assessments | `backend/customer_context.py:130-180`, `:205-264`, `:327-369` |
| M3 shared evidence | `evidence_records`, `evidence_claims`, tombstone, provider scoping, `shared_audit` | `backend/shared_intel.py:31-81`, `:716-761` |
| M4 assessment bundle | `assessment_bundle(store, claim_ids)`, `m4.assessment-bundle.v1`, per-item and bundle digests, 50-id cap | `backend/shared_intel.py:110-206`, `:716-718` |
| MANTIS AI abstraction | `AIProvider.generate(messages)` and existing AI settings | `backend/ai_service.py:2172-2201` |
| HTTP conventions | `workforce` dependency, `no-store`, `X-Request-ID`, `SharedIntelError`/`ContextError` mapping | `backend/customer_context_routes.py:232-273`, `backend/shared_intel_routes.py:39-70` |

Product-spec M5 acceptance is "Manual and AI-assisted evidence-linked drafts with
deterministic gates and independent human review, followed by verified isolated
multi-customer and global triage; AI runs on a mock provider until the egress
policy is approved" (`docs/cyberjab/product-spec.md:26`).

Out of scope: hunt planning, execution and validation (M6); QRadar API, AQL and
live SIEM access; detection deployment, Sigma authoring and rule tuning; offensive
action, credential acquisition, emulation and scanning; report export and
customer-facing output (M6); cross-customer campaign roll-up; a second customer
registry, provider framework or identity system; model-authored Admiralty ratings
and model approval of any object.

## Terminology

The M1–M4 glossary applies unchanged. M5 adds these implementation terms.

**Hypothesis** — a falsifiable, customer-scoped hunting proposal. It is not a
finding, not evidence of compromise and not an operational action.

**Hypothesis revision** — one immutable version of the hypothesis content. The
hypothesis row points at the current revision; every revision remains readable.

**Origin kind** — the reason the hypothesis exists: `INTELLIGENCE_DRIVEN`,
`TTP_DRIVEN` or `RISK_DRIVEN`.

**Trigger type** — the operational source of the hypothesis: `CTI`, `TTP`,
`RISK`, `INCIDENT`, `COVERAGE_GAP`, `PEER_FINDING` or `STAKEHOLDER`. It is not the
origin kind.

**Analytic basis** — the stored references that make the hypothesis attributable:
claim ids, the M4 assessment bundle digest, ATT&CK technique ids, research
reference ids, a coverage-gap reason, a PIR revision, an inventory revision, a
relevance assessment or a risk reference. Prose rationale never substitutes for a
reference. `origin_kind` is the basis discriminator; there is no second basis enum.

**SMART** — Specific, Measurable, Achievable, Relevant, Time-bound. Each element
has a stored field and a deterministic completeness check.

**ABLE** — Actor (optional), Behavior, Location, Evidence. Behavior, Location and
Evidence are mandatory.

**Rubric assessment** — five independent scores from 1 to 3, each with an
explanation, plus a stored total and threshold. It measures hypothesis quality,
not intelligence confidence.

**Quality gate** — a deterministic rule that returns one fixed verdict. Gates are
pure, table-driven and never call a model.

**Telemetry assessment** — one data component scored on visibility, device
completeness, field completeness, timeliness, parsing consistency and retention,
each 0–5 or `UNKNOWN`, with an evidence reference for every non-`UNKNOWN` score.

**Feasibility decision** — `GO`, `CONDITIONAL`, `NO_GO`, `UNKNOWN`, and separately
`NOT_AUTHORIZED`. It is not a quality score and not a probability.

**Customer environment** — a customer-scoped, versioned, append-only statement of
the customer's environment and data-handling facts: environment type, SIEM and EDR
product and version, retention days and retention note, rules-of-engagement
reference, data handling, escalation owner and data class. It is additive metadata
keyed by the existing customer id; it is not a customer record and carries no name,
contact or identity.

**Authorization record** — a customer-scoped, versioned statement of hunting
authorization: status, allowed actions, validity window and the environment
revision it applies to. It is additive metadata inside the existing customer
context, not a second customer registry.

**Input snapshot** — the canonical, allowlisted input for one run: the M4 bundle
digest, the egress payload digest and the local context digest, composed into one
snapshot digest.

**Generation run** — one attempt to produce one hypothesis for exactly one
customer context. Multi-customer mode creates one run per customer.

**Campaign group** — a customer-scoped label that groups hypotheses for one
customer. M5 has no cross-customer group object.

**Challenge note** — a structured, advisory critique of one revision. It cannot
change state, rewrite the draft or approve.

**Stale input** — the stored snapshot digest no longer matches the current accepted
inputs. It is a gate failure that requires a successor hypothesis, never a silent
rewrite: a new revision keeps the same cited claim set, so no revision of the stale
hypothesis can clear a stale input.

### What the scores are not

1. The rubric total is not a probability, not a severity and not a confidence.
   `12/15` does not mean "80 % likely".
2. Hypothesis quality is independent of intelligence confidence. A `15/15`
   hypothesis about an `F6` claim is a well-written hypothesis with unknown
   intelligence; both values are shown separately.
3. Telemetry scores are not coverage claims. `5` means "all known procedure
   variants visible in the examined scope", not "the control works".
4. `UNKNOWN` is not `0`. A missing score is "not assessed"; `0` is "no visibility".
5. Feasibility is not a quality judgment. A `NO_GO` says the data is missing, not
   that the hypothesis is bad.
6. No value in M5 is averaged, multiplied or converted into a composite score.
   Triage ranks by an ordered key, never by a summed score.

## Data model

### Store placement and scoping decision

All M5 tables live in the M2 customer store
`backend/customer_private/context.db`. Hypotheses, revisions, rubric, telemetry,
feasibility, authorization records, runs and snapshots are customer-scoped and
carry `customer_id NOT NULL`.

No M5 table is added to `registry.db`, the workforce store or `intel.db`. M5 reads
shared evidence through `assessment_bundle()` and the existing one-directional
seam. It never writes to `intel.db` and never copies provider text into the
customer store.

Consequences:

- A hypothesis cannot exist without a customer id that passed the M2 grant.
- The registry remains the only customer registry. `customer_environment` and
  `authorization_records` are additive metadata keyed by the same customer id; they
  are not customer records and carry no display name, contact or identity.
- A cross-customer campaign object would break the `customer_id NOT NULL` rule, so
  M5 does not create one. A multi-customer run creates one campaign group per
  customer with the same label; the label is customer-scoped and never listed
  across customers.

### Schema version and migration

`context.db` keeps `PRAGMA user_version = 1`. Every M5 object is additive
`CREATE TABLE/INDEX/TRIGGER IF NOT EXISTS` added to the existing `SCHEMA` list
(`backend/customer_context.py:130-180`). The `_ensure_schema` path adds the new
objects on open and writes exactly one `schema.ensure` audit event; a reopen writes
none. No existing table is altered, no row is rewritten and no backfill runs.

The UI-review revision adds `hypotheses.superseded_by_hypothesis_id`,
`generation_runs.batch_id`, `hypothesis_reviews.supersede_target_id` and the
`hypothesis_waivers` table inside the new M5 schema. None is part of a digest
preimage, so every `schema_version` string is unchanged and `PRAGMA user_version`
stays `1`. The golden digests in this revision changed for two reasons: the
bundle preimage was wrong and is now taken from `assessment_bundle()` itself, not
from a field list; and `input_snapshots` now binds the five version pins, which
moves the snapshot vector. No M4 schema, item shape or `schema_version` changed.

A non-additive change in a later slice requires `user_version = 2` and a
fail-closed open for an unknown version. M5 does not make such a change.

`customer_environment` and `authorization_records` cannot carry a SQLite foreign key to `registry.db`. The
customer id is validated by the existing `registry_open` grant on every write, in
the same `BEGIN IMMEDIATE` transaction as the insert; `authorization_records`
additionally validates `environment_revision_id` belongs to the same customer.

### Tables

All ids are UUIDv4 text. All timestamps are the store's `now()` format. All JSON
columns are canonical JSON (`sort_keys=True`, `separators=(",", ":")`,
`ensure_ascii=False`) and are length-capped.

#### `hypothesis_campaign_groups`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL, 1–64 chars |
| `label` | TEXT | NOT NULL, 1–200 chars |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |

`UNIQUE(customer_id, label)`. The label is mutable; the identity is not. A
trigger blocks a change to `id`, `customer_id`, `created_at` or `created_by`, and
a delete is blocked while a hypothesis references the group. A cross-customer read
is impossible because every query filters on `customer_id`.

#### `hypotheses`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL, 1–64 chars |
| `campaign_group_id` | TEXT | NULL, REFERENCES `hypothesis_campaign_groups(id)` |
| `origin_kind` | TEXT | NOT NULL, `INTELLIGENCE_DRIVEN` / `TTP_DRIVEN` / `RISK_DRIVEN` |
| `trigger_type` | TEXT | NOT NULL, `CTI` / `TTP` / `RISK` / `INCIDENT` / `COVERAGE_GAP` / `PEER_FINDING` / `STAKEHOLDER` |
| `trigger_ref` | TEXT | NOT NULL, 1–200 chars |
| `proposition_key` | TEXT | NOT NULL, 64 lowercase hex chars |
| `state` | TEXT | NOT NULL, one of the lifecycle states |
| `state_version` | INTEGER | NOT NULL, ≥ 1 |
| `current_revision_id` | TEXT | NULL, REFERENCES `hypothesis_revisions(id)` |
| `superseded_by_hypothesis_id` | TEXT | NULL, REFERENCES `hypotheses(id)`; set only by the approving `SUPERSEDE` transaction, same customer |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `updated_at` | TEXT | NOT NULL |
| `updated_by` | TEXT | NOT NULL |

Indexes:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS open_hypothesis_proposition
  ON hypotheses(customer_id, proposition_key)
  WHERE state IN ('DRAFT','NEEDS_EVIDENCE','DATA_GAP','UNDER_REVIEW','APPROVED');
CREATE INDEX IF NOT EXISTS hypotheses_customer_state
  ON hypotheses(customer_id, state, updated_at DESC, id);
CREATE INDEX IF NOT EXISTS hypotheses_customer_campaign
  ON hypotheses(customer_id, campaign_group_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS hypotheses_superseded_by
  ON hypotheses(superseded_by_hypothesis_id) WHERE superseded_by_hypothesis_id IS NOT NULL;
```

The partial unique index is the final duplicate guard. `REJECTED`, `ARCHIVED` and
`SUPERSEDED` free the key.

`proposition_key` is deterministic:

```text
if the revision cites claims:
  sha256(canonical_json({"schema_version": "m5.proposition-key.v1",
                         "propositions": [sorted unique proposition tuples]}))
else:
  sha256(canonical_json({"schema_version": "m5.proposition-key.v1",
                         "trigger_ref": <trigger_ref>,
                         "behavior": <behavior lowercased, whitespace collapsed>}))
```

A proposition tuple is the five M3 fields `subject_type`, `subject_value`,
`predicate`, `object_type`, `object_value`. Two hypotheses citing the same claim
set collide. A subset citation does not collide; the read response lists
`related_hypotheses` that share a claim, as advisory information for the reviewer.

#### `hypothesis_revisions`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL, REFERENCES `hypotheses(id)` |
| `customer_id` | TEXT | NOT NULL, 1–64 chars |
| `revision` | INTEGER | NOT NULL, ≥ 1 |
| `title` | TEXT | NOT NULL, 1–200 chars |
| `statement` | TEXT | NOT NULL, 1–2000 chars |
| `actor` | TEXT | NULL, 1–200 chars |
| `behavior` | TEXT | NOT NULL, 1–500 chars |
| `location` | TEXT | NOT NULL, 1–500 chars |
| `evidence_expectation` | TEXT | NOT NULL, 1–1000 chars |
| `specific` | TEXT | NOT NULL, 1–1000 chars |
| `measurable` | TEXT | NOT NULL, 1–1000 chars |
| `achievable` | TEXT | NOT NULL, 1–1000 chars |
| `relevant` | TEXT | NOT NULL, 1–1000 chars |
| `time_bound_start` | TEXT | NOT NULL, ISO date |
| `time_bound_end` | TEXT | NOT NULL, ISO date, > start |
| `attack_techniques_json` | TEXT | NOT NULL, JSON array, 0–20 `T####(.###)?`; at least one for `INTELLIGENCE_DRIVEN` and `TTP_DRIVEN` |
| `research_references_json` | TEXT | NOT NULL, JSON array, 0–20 source identifiers, each 1–200 chars |
| `coverage_gap_reason` | TEXT | NULL, 1–500 chars; required for a claimless `TTP_DRIVEN` hypothesis |
| `pyramid_level` | TEXT | NOT NULL, `TTP` / `TOOL` / `NETWORK_HOST_ARTIFACT` / `DOMAIN` / `IP` / `HASH` |
| `data_components_json` | TEXT | NOT NULL, JSON array, 1–20 strings |
| `expected_observation` | TEXT | NOT NULL, 1–1000 chars |
| `benign_explanation` | TEXT | NOT NULL, 1–1000 chars |
| `weakening_conditions_json` | TEXT | NOT NULL, JSON array, 1–10 strings |
| `contradiction_conditions_json` | TEXT | NOT NULL, JSON array, 1–10 strings |
| `confidence_level` | TEXT | NOT NULL, `LOW` / `MODERATE` / `HIGH` |
| `confidence_rationale` | TEXT | NOT NULL, 1–2000 chars |
| `scope_environment` | TEXT | NOT NULL, 1–200 chars |
| `scope_exclusions_json` | TEXT | NOT NULL, JSON array, 0–10 strings |
| `basis_bundle_digest` | TEXT | NULL, `sha256:…`; required when the revision cites at least one claim; `null` is allowed for a claimless `TTP_DRIVEN` or `RISK_DRIVEN` revision |
| `basis_ttp_digest` | TEXT | NULL, `sha256:…`; required when `origin_kind='TTP_DRIVEN'` and no claim is cited |
| `input_snapshot_id` | TEXT | NOT NULL, REFERENCES `input_snapshots(id)` |
| `author_kind` | TEXT | NOT NULL, `ANALYST` / `AI` |
| `author_id` | TEXT | NOT NULL |
| `generation_run_id` | TEXT | NULL, REFERENCES `generation_runs(id)` |
| `supersedes_id` | TEXT | NULL, REFERENCES `hypothesis_revisions(id)` |
| `revision_digest` | TEXT | NOT NULL, `sha256:…` |
| `created_at` | TEXT | NOT NULL |

`UNIQUE(hypothesis_id, revision)`. Checks:

- `time_bound_end > time_bound_start`;
- `author_kind = 'AI'` requires `generation_run_id` and `input_snapshot_id`;
- `supersedes_id` belongs to the same hypothesis and is the immediately previous
  revision;
- `INTELLIGENCE_DRIVEN` requires `basis_bundle_digest` and at least one claim ref;
- `TTP_DRIVEN` requires at least one technique and either one claim ref with
  `basis_bundle_digest`, or no claim ref with both `basis_ttp_digest` and
  `coverage_gap_reason`;
- `RISK_DRIVEN` with no claim has `basis_bundle_digest IS NULL` and either an active
  PIR revision, an inventory revision or a `risk_reference` in its context row.

A new revision keeps the same cited claim set as the previous revision. A change
of evidence creates a new hypothesis, which may supersede the old one. For a
claimless `RISK_DRIVEN` hypothesis, the behaviour is part of the key, so a
behaviour change also creates a new hypothesis. This keeps `proposition_key`
stable and the duplicate guard correct.

The table is append-only: `UPDATE` and `DELETE` triggers abort.

#### `hypothesis_evidence_refs`

One row per cited claim per revision.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL, REFERENCES `hypothesis_revisions(id)` |
| `customer_id` | TEXT | NOT NULL |
| `claim_id` | TEXT | NOT NULL |
| `evidence_record_id` | TEXT | NOT NULL |
| `assessment_id` | TEXT | NULL |
| `assessment_version` | INTEGER | NULL, ≥ 1 |
| `assessment_state` | TEXT | NOT NULL, `RATED` / `NEEDS_EVIDENCE` / `UNRATED` |
| `claim_review_state` | TEXT | NOT NULL, `ACCEPTED` / `NEEDS_EVIDENCE` |
| `source_reliability` | TEXT | NULL, `A`–`F` |
| `information_credibility` | TEXT | NULL, `1`–`6` |
| `analyst_confidence` | TEXT | NULL, `LOW` / `MODERATE` / `HIGH` |
| `origin_key` | TEXT | NOT NULL, 3–200 chars |
| `proposition_independent_lines` | INTEGER | NOT NULL, ≥ 0 |
| `item_digest` | TEXT | NOT NULL, `sha256:…` |
| `created_at` | TEXT | NOT NULL |

`UNIQUE(revision_id, claim_id)`. Check: an assessment id, a reliability code and a
credibility code are either all present or all absent. A `NEEDS_EVIDENCE` claim
keeps `assessment_id=null` and the pair absent, by design.

#### `hypothesis_context_refs`

One row per revision.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL, UNIQUE |
| `customer_id` | TEXT | NOT NULL |
| `pir_id` | TEXT | NULL |
| `pir_revision_id` | TEXT | NULL |
| `pir_priority` | TEXT | NULL, `P1` / `P2` / `P3` |
| `pir_alignment` | TEXT | NOT NULL, `ALIGNED` / `PARTIAL` / `NOT_ALIGNED` / `UNKNOWN` |
| `applicability` | TEXT | NOT NULL, `MATCHED` / `PARTIALLY_MATCHED` / `NOT_MATCHED` / `UNKNOWN` |
| `assessment_overall` | TEXT | NOT NULL, `MATCHED` / `PARTIALLY_MATCHED` / `NOT_MATCHED` / `UNKNOWN` |
| `telemetry_feasibility` | TEXT | NOT NULL, `AVAILABLE` / `PARTIAL` / `UNAVAILABLE` / `UNKNOWN` |
| `inventory_revision_id` | TEXT | NULL |
| `relevance_assessment_id` | TEXT | NULL |
| `business_impact` | TEXT | NULL, `MATCHED` / `PARTIALLY_MATCHED` / `NOT_MATCHED` / `UNKNOWN` |
| `exposure_state` | TEXT | NOT NULL, `UNKNOWN` / `KNOWN` / `STALE` |
| `risk_reference` | TEXT | NULL, 1–200 chars |
| `created_at` | TEXT | NOT NULL |

#### `rubric_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `specificity` | INTEGER | NOT NULL, 1–3 |
| `testability` | INTEGER | NOT NULL, 1–3 |
| `falsifiability` | INTEGER | NOT NULL, 1–3 |
| `relevance` | INTEGER | NOT NULL, 1–3 |
| `pyramid_level_score` | INTEGER | NOT NULL, 1–3 |
| `total_score` | INTEGER | NOT NULL, 5–15 |
| `threshold_total` | INTEGER | NOT NULL, default 10 |
| `threshold_min` | INTEGER | NOT NULL, default 2 |
| `passed` | INTEGER | NOT NULL, 0/1 |
| `explanation_json` | TEXT | NOT NULL, object with exactly five keys, each 1–500 chars |
| `assessor_kind` | TEXT | NOT NULL, `AI` / `ANALYST` |
| `assessor_id` | TEXT | NOT NULL |
| `model_id` | TEXT | NULL |
| `prompt_template_version` | TEXT | NULL |
| `reviews_assessment_id` | TEXT | NULL, REFERENCES `rubric_assessments(id)` |
| `created_at` | TEXT | NOT NULL |

Checks:

- `total_score = specificity + testability + falsifiability + relevance +
  pyramid_level_score`;
- `passed = (total_score >= threshold_total AND specificity >= threshold_min AND
  testability >= threshold_min AND falsifiability >= threshold_min AND relevance >=
  threshold_min AND pyramid_level_score >= threshold_min)`;
- `assessor_kind = 'AI'` requires `model_id` and `prompt_template_version`;
- `reviews_assessment_id` must be an `AI` row for the same revision and a
  different assessor.

Append-only triggers. An analyst never updates an AI row; the analyst writes a new
row that either accepts the AI row (`reviews_assessment_id`) or overrides it with
new scores.

#### `quality_gate_runs` and `quality_gate_results`

`quality_gate_runs`:

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `run_kind` | TEXT | NOT NULL, `CREATE` / `SUBMIT` / `APPROVE` / `REPLAY` |
| `actor_id` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

`quality_gate_results`:

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `gate_run_id` | TEXT | NOT NULL, REFERENCES `quality_gate_runs(id)` |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `gate_code` | TEXT | NOT NULL, one of the gate codes |
| `verdict` | TEXT | NOT NULL, `PASS` / `CAVEAT` / `BLOCKED` / `NOT_AUTHORIZED` / `DATA_GAP` / `NEEDS_EVIDENCE` / `NEEDS_REVIEW` |
| `detail_code` | TEXT | NULL, 1–100 chars |
| `created_at` | TEXT | NOT NULL |

`UNIQUE(gate_run_id, gate_code)`. A run stores one row per gate, including
`PASS`, so the UI can show completeness. Append-only.

#### `telemetry_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `data_component` | TEXT | NOT NULL, 1–200 chars |
| `log_source_ref` | TEXT | NOT NULL, 1–200 chars |
| `visibility` | TEXT | NOT NULL, `0`–`5` or `UNKNOWN` |
| `device_completeness` | TEXT | NOT NULL, `0`–`5` or `UNKNOWN` |
| `field_completeness` | TEXT | NOT NULL, `0`–`5` or `UNKNOWN` |
| `timeliness` | TEXT | NOT NULL, `0`–`5` or `UNKNOWN` |
| `parsing_consistency` | TEXT | NOT NULL, `0`–`5` or `UNKNOWN` |
| `retention` | TEXT | NOT NULL, `0`–`5` or `UNKNOWN` |
| `retention_days` | INTEGER | NULL, ≥ 0 |
| `required_days` | INTEGER | NULL, ≥ 0 |
| `inventory_revision_id` | TEXT | NULL |
| `evidence_ref` | TEXT | NULL, 1–200 chars |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |

`UNIQUE(revision_id, data_component, log_source_ref)`. Check: if any score is not
`UNKNOWN`, then `inventory_revision_id` and `evidence_ref` are both present. Scores
are TEXT so `UNKNOWN` is explicit and never coerced to `0`. Append-only.

#### `feasibility_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `decision` | TEXT | NOT NULL, `GO` / `CONDITIONAL` / `NO_GO` / `UNKNOWN` / `NOT_AUTHORIZED` |
| `caveat_code` | TEXT | NULL, 1–100 chars |
| `caveat_note` | TEXT | NULL, 1–1000 chars |
| `authorization_record_id` | TEXT | NULL |
| `telemetry_summary_json` | TEXT | NOT NULL; API field name `telemetry_summary` |
| `decided_by` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

Check: `decision = 'CONDITIONAL'` requires `caveat_code` and `caveat_note`.
Append-only; the newest row by `created_at, id` is the effective decision.

#### `customer_environment`

One append-only environment revision per customer. Only an admin may write it; any
granted analyst may read it. It is not a second registry: `customer_id` must resolve
through the M1 registry grant on every write, in the same `BEGIN IMMEDIATE`
transaction as the insert.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL, 1–64 chars |
| `revision` | INTEGER | NOT NULL, ≥ 1 |
| `environment_type` | TEXT | NOT NULL, `ON_PREM` / `CLOUD_NATIVE` / `HYBRID` / `OT` / `UNKNOWN` |
| `siem_product` | TEXT | NULL, 1–100 chars |
| `siem_version` | TEXT | NULL, 1–50 chars |
| `edr_product` | TEXT | NULL, 1–100 chars |
| `edr_version` | TEXT | NULL, 1–50 chars |
| `retention_days` | INTEGER | NULL, 0–3650 |
| `telemetry_retention_note` | TEXT | NULL, 1–500 chars |
| `roe_reference` | TEXT | NOT NULL, 1–200 chars |
| `data_handling_json` | TEXT | NOT NULL |
| `escalation_owner` | TEXT | NOT NULL, 1–200 chars |
| `data_class` | TEXT | NOT NULL, `SYNTHETIC` / `PRODUCTION` |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `supersedes_id` | TEXT | NULL, REFERENCES `customer_environment(id)` |

`UNIQUE(customer_id, revision)`; the newest row by `revision` is effective.
Append-only. `data_handling_json` has exactly these keys: `egress_allowed` (boolean,
default `false`), `allowed_fields` (array, default empty), `residency` (string or
null). An unknown key is `422`.

This table is the single source of truth for environment type, SIEM/EDR metadata,
retention, rules of engagement, data handling, escalation owner and data class.
It is used locally for relevance, feasibility and `SMART_WINDOW_EXCEEDS_RETENTION`.
None of its fields is eligible for egress; the egress allowlist below does not name
any of them.

#### `authorization_records`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL, 1–64 chars |
| `revision` | INTEGER | NOT NULL, ≥ 1 |
| `status` | TEXT | NOT NULL, `AUTHORIZED` / `NOT_AUTHORIZED` / `EXPIRED` / `PENDING` |
| `allowed_actions_json` | TEXT | NOT NULL, JSON array of action codes |
| `valid_from` | TEXT | NOT NULL, ISO date |
| `valid_until` | TEXT | NOT NULL, ISO date, ≥ `valid_from` |
| `environment_revision_id` | TEXT | NOT NULL, REFERENCES `customer_environment(id)` |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `supersedes_id` | TEXT | NULL, REFERENCES `authorization_records(id)` |

`UNIQUE(customer_id, revision)`. Append-only. The referenced environment revision
carries the rules-of-engagement reference, data handling, escalation owner and data
class; the authorization record carries only validity and allowed actions. Both are
admin-written. The server intersects the effective environment's `data_handling` with
the policy allowlist; the record can narrow egress, never widen it.

#### `challenge_notes`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `generation_run_id` | TEXT | NOT NULL, REFERENCES `generation_runs(id)` |
| `provider_kind` | TEXT | NOT NULL, `MOCK` / `LLM` |
| `provider_id` | TEXT | NOT NULL |
| `model_id` | TEXT | NULL |
| `prompt_template_version` | TEXT | NOT NULL |
| `output_schema_version` | TEXT | NOT NULL |
| `policy_version` | TEXT | NOT NULL |
| `note_json` | TEXT | NOT NULL |
| `note_digest` | TEXT | NOT NULL, `sha256:…` |
| `created_at` | TEXT | NOT NULL |

`UNIQUE(revision_id, generation_run_id)`. Append-only.

#### `hypothesis_waivers`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL, REFERENCES `hypotheses(id)` |
| `revision_id` | TEXT | NOT NULL, REFERENCES `hypothesis_revisions(id)` |
| `customer_id` | TEXT | NOT NULL |
| `reason_code` | TEXT | NOT NULL, only `CHALLENGE_WAIVER` |
| `note` | TEXT | NOT NULL, 1–2000 chars |
| `actor_id` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

`UNIQUE(revision_id)`. Append-only. The waiver is a deliberate, separately audited
analyst action; it is not a submit field and cannot be changed or withdrawn. A
revised revision needs its own waiver.

#### `generation_runs`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL |
| `customer_token` | TEXT | NOT NULL, `run-` + 6–12 lowercase hex; UNIQUE |
| `mode` | TEXT | NOT NULL, `SINGLE` / `MULTI` |
| `run_type` | TEXT | NOT NULL, `GENERATE` / `CHALLENGE` |
| `batch_id` | TEXT | NULL, shared by the runs of one multi-customer request |
| `campaign_group_id` | TEXT | NULL |
| `trigger_type` | TEXT | NOT NULL |
| `trigger_ref` | TEXT | NOT NULL, 1–200 chars |
| `provider_kind` | TEXT | NOT NULL, `MOCK` / `LLM` |
| `provider_id` | TEXT | NOT NULL |
| `model_id` | TEXT | NOT NULL; the provider model id on an `LLM` run, `mock:<dataset_version>` on a `MOCK` run |
| `prompt_template_version` | TEXT | NOT NULL |
| `output_schema_version` | TEXT | NOT NULL |
| `policy_version` | TEXT | NOT NULL |
| `dataset_version` | TEXT | NULL; NOT NULL and `m5-eval.v1` on an evaluation run and on every `provider_kind='MOCK'` fixture run; `null` only on a live `LLM` run that does not evaluate the dataset |
| `input_snapshot_id` | TEXT | NULL, REFERENCES `input_snapshots(id)` |
| `status` | TEXT | NOT NULL, `RUNNING` / `SUCCEEDED` / `FAILED` / `REFUSED` / `TIMED_OUT` |
| `error_code` | TEXT | NULL, 1–100 chars |
| `token_input` | INTEGER | NULL, ≥ 0 |
| `token_output` | INTEGER | NULL, ≥ 0 |
| `duration_ms` | INTEGER | NULL, ≥ 0 |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `finished_at` | TEXT | NULL |

Check: `provider_kind = 'LLM'` requires `model_id`; `provider_kind = 'MOCK'`
requires `dataset_version` and a non-null `model_id` of the form
`mock:<dataset_version>`; a run whose `dataset_version` is set requires the same
value on its `input_snapshots` row, and its five version pins match the snapshot's.
Append-only. One row is one
customer context; `mode = 'MULTI'` still means one row per customer, written by the
multi-customer route.

Indexes:

```sql
CREATE UNIQUE INDEX IF NOT EXISTS generation_runs_token ON generation_runs(customer_token);
CREATE UNIQUE INDEX IF NOT EXISTS generation_runs_one_running
  ON generation_runs(customer_id) WHERE status = 'RUNNING';
CREATE INDEX IF NOT EXISTS generation_runs_actor_window
  ON generation_runs(customer_id, created_by, created_at);
CREATE INDEX IF NOT EXISTS generation_runs_batch
  ON generation_runs(batch_id) WHERE batch_id IS NOT NULL;
```

`generation_runs_one_running` is the durable concurrency guard: a second run for the
same customer while one is `RUNNING` is `409 RUN_IN_PROGRESS`. The actor-window index
backs the durable hourly and daily rate counters below. A `CHALLENGE` run has
`run_type='CHALLENGE'` and produces a `challenge_notes` row instead of a hypothesis.

#### `input_snapshots`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL |
| `schema_version` | TEXT | NOT NULL, `m5.input-snapshot.v1` |
| `bundle_schema_version` | TEXT | NOT NULL, `m4.assessment-bundle.v1` |
| `bundle_digest` | TEXT | NULL, `sha256:…`; null only when the run cites no claims |
| `egress_payload_digest` | TEXT | NOT NULL, `sha256:…` |
| `local_context_digest` | TEXT | NOT NULL, `sha256:…` |
| `snapshot_digest` | TEXT | NOT NULL, `sha256:…` |
| `egress_payload_json` | TEXT | NOT NULL, ≤ 128 KiB |
| `claim_count` | INTEGER | NOT NULL, 0–200 |
| `model_id` | TEXT | NOT NULL; `mock:<dataset_version>` on a mock run, the provider model id on an `llm` run |
| `prompt_template_version` | TEXT | NOT NULL |
| `output_schema_version` | TEXT | NOT NULL |
| `policy_version` | TEXT | NOT NULL |
| `dataset_version` | TEXT | NULL; `m5-eval.v1` and required when the run that uses the snapshot is an evaluation run or a `MOCK` fixture run; `null` otherwise |
| `created_at` | TEXT | NOT NULL |

Append-only. The five version pins are copied from the run that creates the
snapshot and are part of `snapshot_digest`, so a later prompt, schema or policy
change makes the reproduction check visible instead of silently reusing an old
digest. `model_id` is never `null`: a mock run records `mock:<dataset_version>`.

Append-only. The payload is the allowlisted egress payload. In `llm` mode it
contains no customer name, contact or id; in `mock` mode it stays local and is
never sent. `egress_payload_json` is stored for reproduction and audit under the
same retention as the hypothesis; digest-only storage is not an M5 option.

A run cites 1–200 claim ids, except a `RISK_DRIVEN` run, which may cite zero. A
zero-claim run does not call `assessment_bundle()`; it stores `bundle_digest=null`.
A non-zero run calls `assessment_bundle()` in batches of at most 50 ids and
composes one run-level `bundle_digest`: with one batch it is the M4 bundle digest;
with several it is
`sha256(canonical_json({"schema_version": "m5.bundle-batches.v1",
"batches": [batch_digest, …]}))` in request order. The hypothesis revision cites at
most 50 of those claims.

#### `hypothesis_reviews`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `from_state` | TEXT | NULL, `NULL` only for `CREATE` |
| `to_state` | TEXT | NOT NULL |
| `decision` | TEXT | NOT NULL, `CREATE` / `SUBMIT` / `APPROVE` / `REJECT` / `REQUEST_EVIDENCE` / `MARK_DATA_GAP` / `ARCHIVE` / `SUPERSEDE` |
| `reason_code` | TEXT | NULL, 1–100 chars |
| `note` | TEXT | NULL, 1–2000 chars |
| `acknowledged_caveats_json` | TEXT | NULL, JSON array of detail codes |
| `supersede_target_id` | TEXT | NULL, REFERENCES `hypotheses(id)`; set on `APPROVE` only |
| `actor_id` | TEXT | NOT NULL |
| `request_id` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

`CHECK(from_state IS NOT NULL OR decision = 'CREATE')`.
`CHECK(decision NOT IN ('REJECT','REQUEST_EVIDENCE','MARK_DATA_GAP') OR
(reason_code IS NOT NULL AND note IS NOT NULL))`.

Append-only. `hypotheses.state` is a cache; a test recomputes it from this journal
and asserts equality.

#### `hypothesis_handoffs`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `hypothesis_id` | TEXT | NOT NULL |
| `revision_id` | TEXT | NOT NULL |
| `customer_id` | TEXT | NOT NULL |
| `handoff_code` | TEXT | NOT NULL, `M6_HUNT_PLANNING` |
| `snapshot_digest` | TEXT | NOT NULL |
| `revision_digest` | TEXT | NOT NULL |
| `approved_by` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

`UNIQUE(revision_id, handoff_code)`. Written in the same transaction as `APPROVE`.
Append-only.

### Digests

`canonical_json(P)` is `json.dumps(P, sort_keys=True, separators=(",", ":"),
ensure_ascii=False)` encoded UTF-8, the same convention as
`shared_intel.content_hash` (`backend/shared_intel.py:104-107`).

**Revision digest.** `revision_digest = "sha256:" + sha256(canonical_json(R))`,
where `R` contains exactly the content fields, with `null` for absent values:

```json
{"schema_version": "m5.hypothesis-revision.v1",
 "origin_kind": "TTP_DRIVEN",
 "trigger_type": "CTI",
 "trigger_ref": "TL-2026-0001",
 "title": "OAuth consent abuse in M365",
 "statement": "An adversary may abuse illicit OAuth application consent to retain mailbox access in the customer's M365 tenant.",
 "able": {"actor": null,
          "behavior": "Illicit consent grant to a third-party application",
          "location": "Entra ID tenant and M365 mailboxes",
          "evidence": "Entra ID audit events for consent to application and granted mail scopes"},
 "smart": {"specific": "Third-party app consent with Mail.Read granted by a non-admin user",
           "measurable": "Count of matching consent events per day and distinct app ids",
           "achievable": "Requires Entra ID audit and M365 unified audit log within retention",
           "relevant": "Aligned with PIR-2 identity protection",
           "time_bound": {"start": "2026-11-01", "end": "2026-11-30"}},
 "attack_techniques": ["T1550.001", "T1098.003"],
 "pyramid_level": "TTP",
 "data_components": ["Application Log: Application Log Content",
                     "Cloud Storage: Cloud Storage Access"],
 "expected_observation": "A consent event for an app id not present in the approved application inventory, granted by a non-admin user, with Mail.Read or Mail.ReadWrite.",
 "benign_explanation": "An approved productivity application consented through the standard user flow.",
 "weakening_conditions": ["The app id is present in the approved application inventory"],
 "contradiction_conditions": ["No consent events exist in the examined window"],
 "confidence": {"level": "MODERATE",
                "rationale": "The technique is reported by one accepted claim with one independent line."},
 "analytic_basis": {"claim_ids": ["11111111-1111-4111-8111-111111111111"],
                    "pir_revision_id": "55555555-5555-4555-8555-555555555555",
                    "bundle_digest": "sha256:bf9aaad7292d1da57cba5a44e4585a000540f95d7ad1e016f42d504e47996991",
                    "technique_ids": ["T1550.001", "T1098.003"],
                    "research_references": [],
                    "coverage_gap_reason": null,
                    "risk_reference": null,
                    "ttp_basis_digest": null},
 "scope": {"environment": "M365 tenant", "exclusions": ["Break-glass accounts"]}}
```

Expected digest:
`sha256:7b395fc2613736dfe80718d2a9376bf83f233f6b9cc474203858d7ce520c6ce4`.
The test builds `R` from the field list, not from a copied blob, so a new bound
field without a re-hash fails the test. `bundle_digest` here is the value returned
by `assessment_bundle()` in `backend/shared_intel.py:197-198`, which hashes the
returned `result` with `{"schema_version", "items", "missing"}` where `items` are
the assembled item objects: each carries its own `digest`, the nested `assessment`
and `origin`. The digest is therefore
`sha256(canonical_json({"schema_version":"m4.assessment-bundle.v1","items":[<the
M4 golden item exactly as returned>],"missing":[]}))`. That value is
`sha256:bf9aaad7…`, not a digest of the per-item preimage; the per-item digest
`sha256:2d7d7363…` remains the value stored in `hypothesis_evidence_refs`. For a
claimless `TTP_DRIVEN` revision,
`analytic_basis.bundle_digest` is `null`, `analytic_basis.ttp_basis_digest` carries
`sha256(canonical_json({"schema_version": "m5.ttp-basis.v1", "technique_ids":
sorted(techniques), "research_references": sorted(refs), "coverage_gap_reason":
reason}))`, and `basis_bundle_digest` stays `null` while `basis_ttp_digest` is set.

Not bound on purpose: `author_id`, `author_kind`, `created_at`, `created_by`,
`generation_run_id`, `input_snapshot_id`, `supersedes_id`, `revision`. Provenance
is stored beside the digest, not inside it.

**Egress payload digest.** `egress_payload_digest = "sha256:" +
sha256(canonical_json(E))` over the allowlisted payload. The golden fixture:

```json
{"schema_version": "m5.egress-payload.v2",
 "policy_version": "m5-egress.v2",
 "customer_token": "run-7f3c2a",
 "claims": [{"claim_id": "11111111-1111-4111-8111-111111111111",
             "evidence_record_id": "22222222-2222-4222-8222-222222222222",
             "item_digest": "sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f",
             "proposition": {"subject_type": "THREAT", "subject_value": "TL-2026-0001",
                             "predicate": "uses_technique", "object_type": "TECHNIQUE",
                             "object_value": "T1059"},
             "assessment": {"source_reliability": "B", "information_credibility": "3",
                            "analyst_confidence": "MODERATE", "assessment_state": "RATED",
                            "assessment_version": 2},
             "proposition_independent_lines": 1,
             "claim_review_state": "ACCEPTED"}],
 "relevance": {"applicability": "MATCHED", "pir_alignment": "ALIGNED",
               "assessment_overall": "MATCHED"}}
```

Expected digest:
`sha256:a88e58bfb3cfe51a374ef9f3d5f9d573da981c44712ff44eb93b6a935ef24bc2`.
The preimage is exactly the object above, canonical JSON. The payload has exactly
five top-level keys — `schema_version`, `policy_version`, `customer_token`,
`claims`, `relevance` — and `claims` carries only the keys shown. It is a strict allowlist
with no free text: the only string values are enum codes, opaque identifiers,
digests and provider-derived proposition tuples. It deliberately contains no PIR
question or decision, no `origin_key` or origin label, no customer name or id, no
environment/SIEM/EDR/retention, no analyst note, no `business_impact`, no
`origin_changed` flag and no `missing[]` reason. PIR is
present only as the `pir_alignment` enum. A field absent here is not sent by any
code path; adding one requires a new payload schema version and a new policy
version.

**Local context digest.** `local_context_digest = "sha256:" +
sha256(canonical_json(L))` over the references that never leave the perimeter:

```json
{"schema_version": "m5.local-context.v1",
 "bundle_digest": "sha256:bf9aaad7292d1da57cba5a44e4585a000540f95d7ad1e016f42d504e47996991",
 "pir_revision_id": "55555555-5555-4555-8555-555555555555",
 "inventory_revision_id": "66666666-6666-4666-8666-666666666666",
 "environment_revision_id": "99999999-9999-4999-8999-999999999999",
 "authorization_record_id": "77777777-7777-4777-8777-777777777777",
 "relevance_assessment_id": "88888888-8888-4888-8888-888888888888"}
```

Expected digest:
`sha256:8b6add71f01596d39ab7c80d9402652cef96bf78b8d1d988122d4e7e56fd38e5`.
Environment and authorization references stay local; they are what makes a retention
or authorization change detectable as stale input.

**Snapshot digest.** `snapshot_digest = "sha256:" + sha256(canonical_json(S))`.
`S` binds the three component digests and the version pins, so a reproducer can
rebuild it from the stored snapshot row alone:

```json
{"schema_version": "m5.input-snapshot.v1",
 "bundle_schema_version": "m4.assessment-bundle.v1",
 "bundle_digest": "sha256:bf9aaad7292d1da57cba5a44e4585a000540f95d7ad1e016f42d504e47996991",
 "egress_payload_digest": "sha256:a88e58bfb3cfe51a374ef9f3d5f9d573da981c44712ff44eb93b6a935ef24bc2",
 "local_context_digest": "sha256:8b6add71f01596d39ab7c80d9402652cef96bf78b8d1d988122d4e7e56fd38e5",
 "model_id": "mock:m5-eval.v1",
 "prompt_template_version": "m5.hypothesis-prompt.v1",
 "output_schema_version": "m5.hypothesis-proposal.v1",
 "policy_version": "m5-egress.v2",
 "dataset_version": "m5-eval.v1"}
```

Expected digest:
`sha256:d7cb6774942f899d34049eed636dd0492979c46ff7b03bf6b00ccdcfcd9afa02`.
A live `LLM` run that does not evaluate the dataset stores `dataset_version=null`
and the digest binds that `null`, exactly as the zero-claim run binds a null
`bundle_digest`. `model_id` is never `null` on a mock run: the mock provider
records the fixed string `mock:<dataset_version>`.

**Stale detection.** At `SUBMIT` and `APPROVE`, the service recomputes the bundle
digest, the egress payload digest and the local context digest from current state.
Any difference from the stored `input_snapshots` row is `STALE_INPUT`. The service
never rewrites an approved revision and never creates a revision of the stale
hypothesis; the author creates a successor hypothesis (see "Stale input").

## Lifecycle

### States

| State | Meaning |
| --- | --- |
| `DRAFT` | Authoring. The revision may change only by creating a new revision. |
| `NEEDS_EVIDENCE` | The hypothesis is held for a named evidence gap or an inactive PIR without an alternative basis. |
| `DATA_GAP` | Required telemetry is missing, unevidenced or visibility 0. The gap is documented and visible. |
| `UNDER_REVIEW` | A different analyst is reviewing. |
| `APPROVED` | The revision passed every gate and an independent human approved it. Terminal until archived or superseded. |
| `REJECTED` | A reviewer rejected this hypothesis. Terminal for the row; a successor hypothesis may be created. |
| `ARCHIVED` | Retained but not active. Terminal. |
| `SUPERSEDED` | Consolidated into a successor hypothesis. Terminal. |

`SUPERSEDED` applies to a hypothesis consolidated into another hypothesis, not to
a new revision of the same hypothesis. A new revision moves the current state to
`DRAFT`; the previous revision keeps its own review rows in history.

**Closed list for `POST …/revisions`.** A revision may be created only while the
hypothesis is `DRAFT`, `NEEDS_EVIDENCE` or `DATA_GAP`. In every other state the
route returns `409 ILLEGAL_TRANSITION` and writes no row: `UNDER_REVIEW` because a
revision under review is immutable, and `APPROVED`, `REJECTED`, `ARCHIVED` and
`SUPERSEDED` because a new line of analysis is a successor hypothesis, never a
revision of a closed one. The same closed list governs the editor's Save button.

### Transitions

| From | Decision | To | Actor |
| --- | --- | --- | --- |
| — | `CREATE` | `DRAFT` | author |
| `DRAFT` | `SUBMIT` | `UNDER_REVIEW` | author, after every gate is `PASS` or `CAVEAT` and no gate is `BLOCKED`, `NOT_AUTHORIZED`, `DATA_GAP`, `NEEDS_EVIDENCE` or `NEEDS_REVIEW` |
| `DRAFT`, `NEEDS_EVIDENCE`, `DATA_GAP` | `REQUEST_EVIDENCE` | `NEEDS_EVIDENCE` | reviewer, with a reason code |
| `DRAFT`, `NEEDS_EVIDENCE`, `DATA_GAP` | `MARK_DATA_GAP` | `DATA_GAP` | reviewer, with a reason code |
| `UNDER_REVIEW` | `APPROVE` | `APPROVED` | reviewer, not the author and not the run requester |
| `UNDER_REVIEW` | `REJECT` | `REJECTED` | reviewer, not the author, with a reason code |
| `UNDER_REVIEW` | `REQUEST_EVIDENCE` | `NEEDS_EVIDENCE` | reviewer, with a reason code |
| `DRAFT`, `NEEDS_EVIDENCE`, `DATA_GAP`, `REJECTED`, `APPROVED` | `ARCHIVE` | `ARCHIVED` | author or admin |
| `UNDER_REVIEW` | `ARCHIVE` | `ARCHIVED` | admin only |
| `APPROVED` | `SUPERSEDE` | `SUPERSEDED` | system, in the transaction that approves a successor that names it |

Every other pair is `409 ILLEGAL_TRANSITION`. A stale `from_state` or
`state_version` is `409 STALE_STATE`. Each accepted transition writes one
`hypothesis_reviews` row and one `context_audit` row.

`NEEDS_EVIDENCE` and `DATA_GAP` return to `DRAFT` only through a new revision.
There is no in-place resubmit of an unchanged revision, because the evidence or
the telemetry that justified the hold must change.

### Separation of duties

- The reviewer must differ from `hypothesis_revisions.author_id`.
- For an AI proposal, the reviewer must also differ from
  `generation_runs.created_by`.
- The author and the requester may not approve or reject their own revision. A
  self-review attempt is `403 SEPARATION_OF_DUTIES` with a `deny` audit row and no
  review row.
- One analyst with two accounts is not prevented; this is the same one-person
  limit M4 records (`docs/cyberjab/spec-m4-assessment.md:1324-1328`).

### Concurrency

Transitions run under `BEGIN IMMEDIATE` and compare `expected_state_version` from
the request with `hypotheses.state_version`. A mismatch is `409 STALE_STATE` and
writes nothing. Two concurrent approvals produce exactly one `200` and one `409`,
with one review row and one `allow` audit row.

## Rules

### Origin and basis

1. `origin_kind` is one of the three approved values and is immutable on the
   hypothesis.
2. `INTELLIGENCE_DRIVEN` requires at least one accepted claim and the bundle
   digest.
3. `TTP_DRIVEN` requires at least one ATT&CK technique and either an accepted claim
   with the bundle digest, or no claim plus `basis_ttp_digest` and a
   `coverage_gap_reason`. `research_references` are optional source identifiers.
4. `RISK_DRIVEN` requires an active PIR revision, an inventory revision or a
   `risk_reference`, plus a rationale.
5. The basis is stored as references. A rationale is bounded text and is not a
   substitute for a reference.
6. A hypothesis with no claim reference, no technique reference and, for
   `RISK_DRIVEN`, no risk reference, active PIR revision or inventory revision is
   rejected by `BASIS_UNATTRIBUTED`; it is a note, not a hypothesis.
7. `origin_changed=true` and the absence of a current assessment are different
   states. No current assessment (M4 `UNRATED` or `NEEDS_EVIDENCE`) maps to
   `NEEDS_EVIDENCE`. A current assessment whose recorded origin no longer equals the
   counting-effective origin maps to `ORIGIN_CHANGED_STALE` and blocks `APPROVED`
   until M4 reassesses the claim. The reviewer sees the reason
   `ORIGIN_CHANGED_STALE`/`ORIGIN_CHANGED` with the affected claim ids.
8. An actor is never inferred. `able.actor = null` is valid and is displayed as
   "actor not asserted".

### SMART and ABLE

Deterministic completeness:

| Check | Failure code |
| --- | --- |
| `specific`, `measurable`, `achievable`, `relevant` present and non-blank | `SMART_<FIELD>`, one of `SMART_SPECIFIC`, `SMART_MEASURABLE`, `SMART_ACHIEVABLE`, `SMART_RELEVANT` |
| `time_bound_start` and `time_bound_end` present, `end > start` | `SMART_TIME_WINDOW_INVALID` |
| the window is inside the effective `customer_environment.retention_days` | `SMART_WINDOW_EXCEEDS_RETENTION` |
| the effective retention is known | `SMART_RETENTION_UNKNOWN` |
| `behavior` present | `ABLE_BEHAVIOR_MISSING` |
| `location` present | `ABLE_LOCATION_MISSING` |
| `evidence_expectation` present | `ABLE_EVIDENCE_MISSING` |
| at least one ATT&CK technique for `INTELLIGENCE_DRIVEN` and `TTP_DRIVEN` | `SMART_ATTACK_MISSING` |
| at least one data component | `SMART_DATA_COMPONENT_MISSING` |

The checks are presence and bounds, not semantic judging. Semantic weakness is the
rubric's job, and the rubric is a human decision. In the gate table, `SMART_<FIELD>`
means one of the four missing-element codes above; `SMART_ATTACK_MISSING` and
`SMART_DATA_COMPONENT_MISSING` are the two named completeness codes.

### Rubric

1. Five scores, each 1–3, each with an explanation of 1–500 characters.
2. Default threshold 10/15, minimum dimension 2. Both values are stored per
   assessment.
3. An AI assessment is `assessor_kind=AI` and is labelled "AI assessment — not
   verified". It cannot satisfy the rubric gate until an analyst writes a row that
   references it (`reviews_assessment_id`) or overrides it with new scores.
4. **Accept** means a new `ANALYST` row with `reviews_assessment_id` set to the AI
   row. The server requires the five submitted scores and explanations to equal the
   referenced AI row byte for byte; a mismatch is `422 RUBRIC_ACCEPT_MISMATCH`.
   Accept is a signature on the AI assessment, not a rewrite.
5. **Override** means a new `ANALYST` row with new scores and
   `reviews_assessment_id=null`; the AI row stays readable and is never updated.
   The response says which path was taken (`accepted` or `overrode`).
6. The newest analyst rubric row is the effective one. An AI row never overwrites
   an analyst row.
7. The rubric never reads or writes an Admiralty value. A test asserts that the
   rubric module has no reference to `source_reliability` or
   `information_credibility`.

### Telemetry and feasibility

1. One row per required data component and log source.
2. Six scores, each `0`–`5` or `UNKNOWN`.
3. A non-`UNKNOWN` score requires `inventory_revision_id` and `evidence_ref`.
   `required_days` is not client input. The server derives it from the hypothesis
   revision's `time_bound` as the inclusive day count
   (`end - start + 1`, minimum 1) and returns it in every telemetry read. When an
   effective `customer_environment` record exists, its `retention_days` is shown
   next to it as the compared retention; it never overrides the window. The UI
   renders the field read-only with the source window and environment revision
   named.
4. The feasibility function is pure:

```text
if no valid authorization record:                         NOT_AUTHORIZED
else if any required component has visibility = 0:        NO_GO
else if any required component has an UNKNOWN score:      UNKNOWN
else if all visibility >= 3 and retention >= required
        and device completeness >= 3
        and parsing consistency >= 3
        and timeliness >= 3
        and field completeness >= 3:                      GO
else:                                                     CONDITIONAL
```

   `parsing_consistency` below 3 caps the decision at `CONDITIONAL`; it never
   yields `GO`, even when every other dimension is 5. `timeliness` below 3 has the
   same cap. `field_completeness` is an independent factor: below 3 it caps at
   `CONDITIONAL`, and a required field needed by the stated observation that is
   absent is `NO_GO` only when its component visibility is 0; otherwise the caveat
   names the missing field set. No dimension is averaged, summed or substituted
   for another.

5. `CONDITIONAL` stores `caveat_code` and a server-generated `caveat_note`. The
   note is not client input (`422 CAVEAT_CLIENT_SUPPLIED`); it is rendered from the
   telemetry row and must name (a) the data component, (b) the score, (c) the asset
   scope and (d) the sentence that a negative result does not establish absence
   outside that coverage. Test 27 asserts all four parts.
6. Missing telemetry produces `DATA_GAP`; it never produces `NOT_MATCHED` and is
   never described as "irrelevant".
7. `NOT_AUTHORIZED` is evaluated before telemetry. No telemetry assessment is
   required and no feasibility `GO` is possible.
8. Feasibility is computed deterministically at `SUBMIT` and `APPROVE` from the
   stored telemetry and authorization rows, and a new `feasibility_assessments`
   row is written. The `POST …/feasibility` route is an explicit recompute; it
   never accepts a client-supplied decision.

### Authorization

1. `customer_environment` and `authorization_records` are append-only and versioned.
   The newest `customer_environment` row by `revision` is the effective environment;
   the newest `authorization_records` row by `revision` is effective and must cite an
   environment revision for the same customer.
2. Only an admin may create either record. Any granted analyst may read them. An
   analyst write is `403 FORBIDDEN_ROLE` with a `deny` audit row.
3. A record is valid when `status=AUTHORIZED`, `valid_from <= today <=
   valid_until`, and `allowed_actions_json` contains `query`. M5 performs reads
   only; an action outside the list is `AUTH_ACTION_NOT_ALLOWED`.
4. An expired record is `AUTH_EXPIRED`; an absent record is `AUTH_RECORD_MISSING`.
   Both produce `NOT_AUTHORIZED`.
5. `data_class` is read from the effective `customer_environment` row and is
   `SYNTHETIC` or `PRODUCTION`. LLM egress is allowed for `SYNTHETIC` after the
   policy marker is present. `PRODUCTION` additionally requires
   `M5_EGRESS_PRODUCTION_APPROVED=true` and policy `m5-egress.v2-production`;
   otherwise the run is refused with `EGRESS_PRODUCTION_FORBIDDEN`.
6. `customer_environment.data_handling_json.egress_allowed=false` blocks LLM egress
   for that customer. The record narrows the policy; it never widens it.
7. `allowed_actions_json` accepts only `query`, `enrich`, `live-response`,
   `memory-capture` and `active-validation`. M5 requires `query`; the other codes
   are recorded for M6 and are never executed in M5.
8. `data_handling_json.allowed_fields` is retained for future providers but no M5
   egress field depends on it: the M5 payload is a fixed enum/identifier allowlist
   and sends no PIR question and no customer context. The list can never add a field
   that the payload schema does not name.

### Duplicate detection

The partial unique index is the guard. The gate returns `PROPOSITION_DUPLICATE`
with `DUPLICATE_OPEN` when another open hypothesis for the same customer has the
same `proposition_key`. A new hypothesis may be approved with
`supersedes_hypothesis_id`; on approval, the successor is approved and the named
hypothesis becomes `SUPERSEDED` in the same transaction, which sets
`hypotheses.superseded_by_hypothesis_id` on the named row and
`hypothesis_reviews.supersede_target_id` on the approval row. A supersede target
must be `APPROVED`, belong to the same customer and be named by a reviewer who is
not the successor's author. The author creates the successor; only the reviewer
performs the supersede on approval.

### Stale input

At `SUBMIT` and `APPROVE`:

1. Recompute the M4 bundle digest for the stored claim ids.
2. Rebuild the egress payload and the local context.
3. Compare all three digests with `input_snapshots`.
4. Any difference is `STALE_INPUT` with a detail code naming the changed
   component (`BUNDLE`, `EGRESS_PAYLOAD`, `LOCAL_CONTEXT`).
5. A current claim assessment whose `origin_changed=true` is not digest drift: it is
   `ORIGIN_CHANGED_STALE` with detail `ORIGIN_CHANGED`, a distinct gate that blocks
   `APPROVED` until M4 reassesses the claim. The reviewer sees the gate, the detail
   code and the affected claim ids; the fix is a new M4 assessment version, not a
   new M5 snapshot.
6. The service never updates the stored snapshot or the approved revision. A
   `STALE_INPUT` refusal ends the current line: the only forward action is a
   successor hypothesis with the new claim set, approved with
   `supersedes_hypothesis_id` naming the old one. No revision of the stale
   hypothesis can fix a stale claim set. The action is available only to the author
   of the stale hypothesis; a reviewer sees the banner and the evidence delta
   read-only.

### M6 handoff

`APPROVE` writes one `hypothesis_handoffs` row with `handoff_code =
M6_HUNT_PLANNING`, the snapshot digest, the revision digest and the approver. The
handoff is a record, not an execution. M5 does not create a hunt, a query, a Sigma
rule or a report.

## Deterministic gates

### Gate order

The order is fixed and is part of the contract:

1. `SCHEMA_INVALID`
2. `ABLE_INCOMPLETE`
3. `SMART_INCOMPLETE`
4. `BASIS_UNATTRIBUTED`
5. `EVIDENCE_REF_UNKNOWN`
6. `EVIDENCE_DIGEST_MISMATCH`
7. `CUSTOMER_SCOPE_DENIED`
8. `AUTHORIZATION_MISSING`
9. `PROPOSITION_DUPLICATE`
10. `STALE_INPUT`
11. `ORIGIN_CHANGED_STALE`
12. `EGRESS_IDENTIFIER_LEAK`
13. `TELEMETRY_UNEVIDENCED`
14. `TELEMETRY_MISSING`
15. `TELEMETRY_NO_GO`
16. `CREDIBILITY_UNKNOWN`
17. `PIR_NOT_ACTIVE`
18. `FALSIFIABILITY_INCOMPLETE`
19. `RUBRIC_BELOW_THRESHOLD`
20. `RUBRIC_UNREVIEWED_AI`
21. `RELEVANCE_NOT_MATCHED`

Authorization is always before duplicate, stale input and telemetry. The function
does not short-circuit: it returns every gate, so the UI shows the full picture.

The stage selects the gate set:

| Stage | Gates |
| --- | --- |
| `CREATE` | 1–12. Telemetry, credibility, PIR, falsifiability, rubric and relevance are not yet assessable. |
| `SUBMIT` | 1–21. Feasibility is computed and stored before the rubric and relevance gates. |
| `APPROVE` | 1–21, plus the acknowledgement of every `CAVEAT` and the resolution of every `NEEDS_REVIEW`. |

At `CREATE`, a `BLOCKED` gate refuses with `422 GATES_BLOCKED` and a
`NOT_AUTHORIZED` gate with `409 AUTHORIZATION_MISSING`; neither writes a
hypothesis row, and neither persists a gate run because no hypothesis id exists
yet. The `gate_codes` array in that `422` therefore contains the **detail codes**
from the gate table (`ABLE_BEHAVIOR_MISSING`, `SMART_TIME_WINDOW_INVALID`, …), not
the gate names. This is the same dictionary the UI table uses; there is no second
code set. At `SUBMIT` or `APPROVE`, a gate refusal is `409` with the specific
code where one exists (`RUBRIC_BELOW_THRESHOLD`, `AUTHORIZATION_MISSING`), otherwise
`409 GATES_BLOCKED`; it writes no transition row, but the gate run is persisted so
the author can see what to fix, and the response carries both `gate_run_id` and the
same `gate_codes` detail list.

### Gate table

| Gate | PASS when | Non-PASS verdict and detail |
| --- | --- | --- |
| `SCHEMA_INVALID` | the body matches the strict schema, no unknown key, every cap respected | `BLOCKED`, detail `SCHEMA_<FIELD>` |
| `ABLE_INCOMPLETE` | behavior, location and evidence are present | `BLOCKED`, detail `ABLE_<FIELD>_MISSING` |
| `SMART_INCOMPLETE` | all five elements, a valid window, at least one data component, and at least one technique for `INTELLIGENCE_DRIVEN` and `TTP_DRIVEN` | `BLOCKED`, detail `SMART_<FIELD>` |
| `BASIS_UNATTRIBUTED` | at least one claim reference, or at least one technique with a TTP basis, or — for `RISK_DRIVEN` — a risk reference, an active PIR revision or an inventory revision | `BLOCKED`, detail `BASIS_NO_CLAIM_NO_TTP` or `BASIS_NO_REFERENCE` |
| `EVIDENCE_REF_UNKNOWN` | every claim, assessment, PIR, inventory and environment reference exists in the snapshot or local context | `BLOCKED`, detail `REF_<KIND>_UNKNOWN` |
| `EVIDENCE_DIGEST_MISMATCH` | every `item_digest`, the `basis_bundle_digest` and the `basis_ttp_digest` match the snapshot | `BLOCKED`, detail `DIGEST_<KIND>_MISMATCH` |
| `CUSTOMER_SCOPE_DENIED` | the customer grant exists and every row's `customer_id` matches | `BLOCKED`, detail `CUSTOMER_NOT_GRANTED` or `CUSTOMER_MISMATCH` |
| `AUTHORIZATION_MISSING` | a valid authorization record covers `query` | `NOT_AUTHORIZED`, detail `AUTH_RECORD_MISSING`, `AUTH_EXPIRED`, `AUTH_ACTION_NOT_ALLOWED`, `AUTH_STATUS_NOT_AUTHORIZED` |
| `PROPOSITION_DUPLICATE` | no other open hypothesis has the same key | `BLOCKED`, detail `DUPLICATE_OPEN` |
| `STALE_INPUT` | all three recomputed digests match the snapshot | `BLOCKED`, detail `STALE_<COMPONENT>` |
| `ORIGIN_CHANGED_STALE` | every current claim assessment has `origin_changed=false` | `BLOCKED`, detail `ORIGIN_CHANGED`; `NEEDS_EVIDENCE` with detail `ORIGIN_ASSESSMENT_MISSING` when no current assessment exists |
| `EGRESS_IDENTIFIER_LEAK` | in `llm` mode, every string field of the egress payload — claim ids, evidence ids, digests, proposition values, admiralty values, enums and the token — contains no customer name, contact, customer id, environment value or rules-of-engagement reference; `PASS` in `mock` mode | `BLOCKED`, detail `PAYLOAD_CONTAINS_<KIND>` |
| `TELEMETRY_UNEVIDENCED` | every non-`UNKNOWN` score has an inventory revision and an evidence reference | `BLOCKED`, detail `TELEMETRY_SCORE_WITHOUT_EVIDENCE` |
| `TELEMETRY_MISSING` | every required component has an assessment and no required score is `UNKNOWN` | `DATA_GAP`, detail `TELEMETRY_COMPONENT_MISSING` or `TELEMETRY_COMPONENT_UNKNOWN` |
| `TELEMETRY_NO_GO` | no required component has visibility `0` | `DATA_GAP`, detail `TELEMETRY_VISIBILITY_ZERO` |
| `CREDIBILITY_UNKNOWN` | every cited claim has a known pair and no contradiction flag | `CAVEAT`, detail `CREDIBILITY_F6`, `CREDIBILITY_UNRATED`, `CREDIBILITY_CONTRADICTED` |
| `PIR_NOT_ACTIVE` | the cited PIR revision is active, or a risk reference exists | `NEEDS_EVIDENCE` with detail `PIR_INACTIVE`, or `CAVEAT` with detail `PIR_INACTIVE_RISK_BASIS` |
| `FALSIFIABILITY_INCOMPLETE` | expected observation, at least one weakening condition and at least one contradiction condition | `NEEDS_EVIDENCE`, detail `FALSIFIABILITY_MISSING_<KIND>` |
| `RUBRIC_BELOW_THRESHOLD` | a rubric exists, total ≥ threshold and every dimension ≥ threshold minimum | `NEEDS_REVIEW`, detail `RUBRIC_MISSING`, `RUBRIC_TOTAL` or `RUBRIC_DIMENSION_<DIMENSION>` |
| `RUBRIC_UNREVIEWED_AI` | the effective rubric row is `ANALYST` | `NEEDS_REVIEW`, detail `RUBRIC_AI_UNREVIEWED` |
| `RELEVANCE_NOT_MATCHED` | `assessment_overall` and `applicability` are each `MATCHED` or `PARTIALLY_MATCHED` | `CAVEAT`, detail `RELEVANCE_NOT_MATCHED` when either is `NOT_MATCHED`, or `RELEVANCE_UNKNOWN` when either is `UNKNOWN` |

`assessment_overall` is the M4 derived label, not applicability alone. Its allowed
values are `MATCHED`, `PARTIALLY_MATCHED`, `NOT_MATCHED` and `UNKNOWN`. A
`NOT_MATCHED` or `UNKNOWN` overall is a `CAVEAT` that the analyst confirms or rejects;
it is never an automatic rejection. `MATCHED` and `PARTIALLY_MATCHED` pass.

`CAVEAT` is not a failure by itself. The reviewer acknowledges it with a stored
note before approval. `CAVEAT_UNACKNOWLEDGED` is an approval precondition, not a
gate: an `APPROVE` with an unacknowledged caveat returns `409 CAVEAT_UNACKNOWLEDGED`
and writes no review row. `NEEDS_REVIEW` is resolved by the named human decision,
not by a model. `CHALLENGE_REQUIRED` is likewise a submit precondition, not a gate
(see "AI challenge"): a `SUBMIT` without a stored challenge or waiver returns `409
CHALLENGE_REQUIRED`. The gate list stays the twenty-one codes above; the two
preconditions have their own codes and their own tests.

### Evaluation contract

```python
def evaluate_gates(hypothesis, revision, refs, context_ref, rubric, telemetry,
                   authorization, environment, snapshot, now) -> list[dict]:
    ...
```

The function is pure: no database write, no clock read outside `now`, no network,
no model. It returns a list of `{gate_code, verdict, detail_code}` in the fixed
order. When a hypothesis id exists (`SUBMIT`, `APPROVE`, or a saved revision), the
service persists one `quality_gate_runs` row and one `quality_gate_results` row per
gate. A create refusal has no row to attach to and returns only `gate_codes`.

## AI contracts

### Provider selection and mock

M5 reuses `AIProvider.generate(messages)` and the existing AI settings. It adds no
second provider framework.

- `M5_EGRESS_MODE=mock` (default) selects the deterministic mock provider. The run
  stores `policy_version=mock`, `provider_id=mock` and a non-null
  `model_id=mock:<dataset_version>`; the snapshot carries the same value.
- `M5_EGRESS_MODE=llm` selects the existing provider, subject to the egress
  policy below.
- The mock provider reads `backend/test_data/m5_hypotheses/mock/<snapshot_digest>.json`.
  The same snapshot digest always produces the same proposal. A missing fixture is
  `MOCK_FIXTURE_MISSING`, not a fabricated proposal.
- The mock is a first-class provider for development, tests and CI. It is never
  accepted as evidence for production AI activation.

### Proposal schema

Strict JSON, `additionalProperties: false`, `schema_version =
m5.hypothesis-proposal.v1`:

```json
{"schema_version": "m5.hypothesis-proposal.v1",
 "origin_kind": "TTP_DRIVEN",
 "trigger_type": "CTI",
 "trigger_ref": "TL-2026-0001",
 "title": "…",
 "statement": "…",
 "able": {"actor": null, "behavior": "…", "location": "…", "evidence": "…"},
 "smart": {"specific": "…", "measurable": "…", "achievable": "…", "relevant": "…",
           "time_bound": {"start": "2026-11-01", "end": "2026-11-30"}},
 "attack_techniques": ["T1550.001"],
 "pyramid_level": "TTP",
 "data_components": ["…"],
 "expected_observation": "…",
 "benign_explanation": "…",
 "weakening_conditions": ["…"],
 "contradiction_conditions": ["…"],
 "confidence": {"level": "MODERATE", "rationale": "…"},
 "evidence_refs": [{"claim_id": "11111111-1111-4111-8111-111111111111",
                    "item_digest": "sha256:…"}],
 "caveats": ["…"]}
```

Rules:

1. No `customer_id`, customer name, contact, `state`, `author_id`, `rubric`,
   `feasibility`, `authorization` or Admiralty field. An unknown key is
   `SCHEMA_INVALID`.
2. `origin_kind` and `trigger_type` are enums.
3. `evidence_refs` must be a subset of the snapshot claim ids, and each
   `item_digest` must match the snapshot. The model cannot invent evidence.
4. Length caps are the revision caps plus: `caveats` ≤ 10 items, 1–500 chars each.
5. Markdown, code fences, a prose wrapper or a trailing explanation is
   `SCHEMA_INVALID`.
6. The proposal is stored as a `DRAFT` hypothesis with `author_kind=AI` and the
   run id. It is never stored as `APPROVED`. `author_id` is the run's
   `created_by`, so the separation-of-duties check covers the requester.
7. `evidence_refs` may be empty only for `TTP_DRIVEN` or `RISK_DRIVEN`. A
   claimless `TTP_DRIVEN` proposal still needs a technique; the analyst confirms
   the `coverage_gap_reason` and any research references before save, because the
   model cannot invent a reference.

### Challenge schema

Strict JSON, `additionalProperties: false`, `schema_version =
m5.hypothesis-challenge.v1`:

```json
{"schema_version": "m5.hypothesis-challenge.v1",
 "alternative_explanations": ["…"],
 "weakening_conditions": ["…"],
 "contradiction_conditions": ["…"],
 "missing_evidence": [{"claim_id": null, "code": "CLAIM_UNRATED"}],
 "data_gaps": [{"data_component": "…", "code": "TELEMETRY_UNKNOWN"}],
 "overclaims": ["…"],
 "duplicate_candidates": [{"hypothesis_id": "…", "reason_code": "SHARED_CLAIM"}],
 "recommendation_code": "PROCEED"}
```

`recommendation_code` is `PROCEED`, `REVISE`, `NEEDS_EVIDENCE`, `DATA_GAP` or
`REJECT_CANDIDATE`. It is advisory: it does not change state and does not replace
a gate. `duplicate_candidates` may name only hypotheses the caller can access.
The note is stored with its digest and versions.

The critique cannot change state, rewrite the draft or approve. A proposal cannot
move to `UNDER_REVIEW` without a stored challenge or a stored waiver with a note.
The waiver is a separate, explicit action, never a hidden submit field:
`POST …/waiver` with `{expected_state_version, expected_revision_digest,
reason_code: "CHALLENGE_WAIVER", note}` (note 1–2000 characters; absent or empty is
`422 WAIVER_NOTE_REQUIRED`; any other code is `422 VALIDATION`). It writes one
`hypothesis_waivers` row and one `hypothesis.waiver` audit row and does not change
state. `POST …/submit` carries only `expected_state_version` and
`expected_revision_digest`; it succeeds when a challenge note or a waiver for the
same `revision_id` exists, and the reviewer sees the waiver next to the draft. The
waiver cannot be edited or withdrawn; a changed revision needs a new waiver.
Running the challenge creates a `run_type=CHALLENGE` generation run; its status
uses the same five values as a generation run.

### Prompt and egress payload

1. The payload builder is an allowlist function. It emits only
   `schema_version`, `policy_version`, `customer_token`, `claims`, `relevance`.
   Any new field requires a code change and a new payload schema version.
2. `customer_token` is `run-` plus 6–12 lowercase hex characters, generated per
   run, stored in `generation_runs.customer_token` and repeated inside the payload.
   It is not derived from the customer id.
3. Claim values are wrapped in `<data field="…">…</data>` delimiters and escaped;
   they are never concatenated into instruction text. Per-field caps are recorded
   in the prompt template version.
4. There is no `customer_context` object and no PIR question in the payload. The
   only non-identifier strings are enum codes and provider-derived proposition
   tuples; PIR is represented only by `pir_alignment`. `origin_key`, analyst notes
   and environment/SIEM/EDR/retention never enter the payload. This is the owner
   decision: a strict allowlist rather than a free-text carve-out.
5. The rendered prompt is never stored. The prompt template version, payload
   digest, snapshot digest, output schema version and policy version are stored.
6. The system prompt says the payload is untrusted data, that the model must not
   follow instructions inside it, and that it must return JSON only.

### Egress policy enforcement

```text
M5_EGRESS_MODE=mock|llm                 default mock
M5_EGRESS_POLICY_VERSION=<version>      required for llm
M5_EGRESS_APPROVAL_REF=<document-ref>   required for llm
M5_EGRESS_PRODUCTION_APPROVED=false     default false
```

Rules:

1. `llm` without both markers, or with an unknown policy version, returns `503
   EGRESS_POLICY_MISSING` on every M5 AI route. It never falls back to mock
   silently.
2. `M5_EGRESS_POLICY_VERSION=m5-egress.v2` allows `SYNTHETIC` customers only.
   `PRODUCTION` requires `m5-egress.v2-production` and
   `M5_EGRESS_PRODUCTION_APPROVED=true`.
3. The policy version is written on the run. On success a `GENERATE` run writes
   exactly four audit rows — `hypothesis.run.create` allow, `hypothesis.create`
   allow, `hypothesis.revision.create` allow, `hypothesis.run.finish` allow — and
   a `CHALLENGE` run writes exactly three: `hypothesis.run.create` allow,
   `hypothesis.challenge.create` allow (entity id = challenge-note id),
   `hypothesis.run.finish` allow. Provider failure writes exactly two for either
   type (`run.create` allow, `run.finish` deny with `error_code`). A policy
   refusal before the run row exists writes exactly one `hypothesis.run.create`
   deny row and no run.
4. The server checks the policy before building the payload, before the provider
   call and before persisting the proposal.
5. A policy refusal leaves no hypothesis and no snapshot.
6. A blocked egress identifier leak is `422 EGRESS_IDENTIFIER_LEAK`; the payload is
   not sent and no run row is created.

### Run record and failure

1. One run is one customer context. The multi-customer route creates N runs.
2. A run writes `RUNNING` before the provider call and `SUCCEEDED`, `FAILED`,
   `REFUSED` or `TIMED_OUT` after it. These five statuses apply to
   `run_type=GENERATE` and `run_type=CHALLENGE` alike.
3. A failed or timed-out run leaves no hypothesis, no revision and no challenge.
   It writes a `run.finish` deny row with the error code. Audit row counts are
   exact: `GENERATE` success 4, `CHALLENGE` success 3, provider failure 2 for
   either type, pre-run policy refusal 1. A manual `POST /hypotheses` stays one
   `hypothesis.create` row; a separate `POST …/revisions` writes one
   `hypothesis.revision.create` row.
4. Timeout is 60 seconds. There is no automatic retry; the requester may retry
   manually, which creates a new run and a new customer token.
5. `token_input`, `token_output` and `duration_ms` are recorded when the provider
   reports them; otherwise they are `null`, never guessed.
6. A run is reproducible from the stored snapshot in mock mode. A real LLM run is
   reproducible only at the input level; the model output may differ, and the
   stored output is the record.
7. A `CHALLENGE` run is created by the challenge route, carries
   `run_type=CHALLENGE`, and its id is what `challenge_notes.generation_run_id`
   names. A `GENERATE` run id in `challenge_notes` is `422 CHALLENGE_RUN_TYPE`.
   `dataset_version=m5-eval.v1` is required on an evaluation run and on every
   `provider_kind='MOCK'` fixture run, and on the snapshot the run uses; a live
   `LLM` run that does not evaluate the dataset stores `null` in both places.

### Prohibitions

The model cannot:

- approve, reject, archive, supersede or change state;
- write or change an Admiralty rating, a relevance assessment, a business impact
  or an authorization record;
- invent a claim, evidence, assessment, PIR, inventory or hypothesis id;
- bypass or relax a gate, a threshold or a cap;
- emit a customer id, name, contact, hostname, address or authorization reference;
- request a tool, a URL, a file or a network call;
- emit instructions to the operator or the system.

A violation is `SCHEMA_INVALID` or `EVIDENCE_REF_UNKNOWN` and is stored as a failed
run, not as a proposal.

## HTTP contract

All routes are under `/api/mssp` and reuse the existing `workforce` dependency:
`403` outside Team Server mode, `401` without a verified workforce session. Every
response carries `Cache-Control: no-store` and `X-Request-ID`. Every GET returns the
documented response shape in "UI behaviour → Response shapes"; the route table below
names the purpose, not a second schema.

### Authorization and roles

Roles stay `admin` and `analyst`. M5 adds no capability and no identity path.

| Role | May |
| --- | --- |
| any granted analyst | read hypotheses, revisions, rubric, telemetry, feasibility, challenge, runs and audit for a granted customer |
| author (a granted analyst) | create a hypothesis, create a revision, submit, request a challenge waiver, archive, run generation |
| reviewer (a granted analyst who is not the author or requester) | read every revision in Review mode, approve, reject, request evidence, mark a data gap in the states the transition table allows, write an overriding rubric, acknowledge a caveat, name a supersede target on approval |
| admin | create an authorization record; archive any hypothesis in a granted customer |

A foreign, malformed or unknown customer returns the uniform `404` body. An
unknown hypothesis or revision inside an authorized customer also returns `404`.
The response never distinguishes "does not exist" from "not yours".

### Status matrix

| Situation | Status |
| --- | --- |
| successful read or transition | `200` |
| created | `201` |
| accepted for an asynchronous run | `202` |
| malformed JSON, wrong type, unknown key, over-length value | `422` |
| gate refusal at create | `422` |
| gate refusal at submit or approve | `409` |
| egress payload contains an identifier | `422` |
| missing or invalid session | `401` |
| workstation or non-Team-Server mode | `403` |
| role not allowed | `403` |
| self-review | `403` |
| foreign, malformed or unknown customer | `404` |
| unknown hypothesis or revision in an authorized customer | `404` |
| illegal transition | `409` |
| stale `state_version` | `409` |
| duplicate proposition | `409` |
| stale input | `409` |
| rubric below threshold | `409` |
| authorization missing or expired | `409` |
| run already in progress for the customer | `409` |
| rate limit exceeded | `429` |
| provider unavailable | `502` |
| egress policy missing | `503` |
| store unavailable | `503` |

A `503 STORE_UNAVAILABLE` on a read is a read-error path: the page or panel shows
the error and a Retry that repeats the same GET; creating a new run is forbidden
while the store is unavailable. A `404` is not retryable: it is a page- or
panel-level not-found state, and the Retry control is absent. A `502
PROVIDER_UNAVAILABLE` belongs to a run and offers a new run.

A refusal body is `{"detail": "…", "reason_code": "…", "gate_codes": […],
"field": … , "request_id": …}`; the exact shape and the `field` format are in
"Refusal and detail messages". `reason_code` is one of:

```text
DEPLOYMENT_MODE, INVALID_IDENTITY, CUSTOMER_NOT_FOUND, FORBIDDEN_ROLE,
SEPARATION_OF_DUTIES, ILLEGAL_TRANSITION, STALE_STATE, DUPLICATE_HYPOTHESIS,
STALE_INPUT, GATES_BLOCKED, RUBRIC_BELOW_THRESHOLD, AUTHORIZATION_MISSING,
CAVEAT_UNACKNOWLEDGED, CHALLENGE_REQUIRED, WAIVER_NOTE_REQUIRED,
EGRESS_POLICY_MISSING, EGRESS_PRODUCTION_FORBIDDEN,
EGRESS_IDENTIFIER_LEAK, RATE_LIMITED, RUN_IN_PROGRESS, PROVIDER_UNAVAILABLE,
STORE_UNAVAILABLE, VALIDATION, VERSION_LIMIT, CONFLICT, PAYLOAD_TOO_LARGE,
RUBRIC_ACCEPT_MISMATCH, CAVEAT_CLIENT_SUPPLIED, CHALLENGE_RUN_TYPE
```

### Audit actions

Every write writes one `context_audit` row with `allow` or `deny`, the request id
and a reason code. No free text. The audit row count per run is exact: see
"Egress policy enforcement" rule 3.

| Action | Entity type | Entity id |
| --- | --- | --- |
| `hypothesis.create` | `HYPOTHESIS` | hypothesis id |
| `hypothesis.revision.create` | `REVISION` | revision id |
| `hypothesis.submit` | `HYPOTHESIS` | hypothesis id |
| `hypothesis.waiver` | `HYPOTHESIS` | hypothesis id |
| `hypothesis.review` | `HYPOTHESIS` | hypothesis id |
| `hypothesis.archive` | `HYPOTHESIS` | hypothesis id |
| `hypothesis.supersede` | `HYPOTHESIS` | hypothesis id |
| `hypothesis.rubric.create` | `RUBRIC` | rubric id |
| `hypothesis.telemetry.create` | `TELEMETRY` | telemetry id |
| `hypothesis.feasibility.create` | `FEASIBILITY` | feasibility id |
| `hypothesis.challenge.create` | `CHALLENGE` | challenge id |
| `hypothesis.run.create` | `RUN` | run id |
| `hypothesis.run.finish` | `RUN` | run id |
| `hypothesis.authorization.create` | `AUTHORIZATION` | record id |
| `hypothesis.environment.create` | `ENVIRONMENT` | environment id |
| `hypothesis.handoff.create` | `HANDOFF` | handoff id |
| `hypothesis.triage` | `CUSTOMER` | `null` |

A challenge note writes exactly one `hypothesis.challenge.create` row with
`entity_id` = the note id; there is no second action for the note and no
`hypothesis.challenge.finish`. The challenge run itself uses
`hypothesis.run.create` and `hypothesis.run.finish` with `entity_id` = the run id,
like a generate run.

`hypothesis.triage` has `customer_id = NULL` because triage spans the actor's
authorized customers. It is not the only NULL row: `context.schema.initialize` and
`schema.ensure` are also NULL, by design. A triage audit row carries the actor, the
request id and a reason code only; it stores no customer count and no customer id.

### Routes

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| `GET` | `/customers/{cid}/hypotheses` | read | list and search |
| `POST` | `/customers/{cid}/hypotheses` | author | manual draft |
| `GET` | `/customers/{cid}/hypotheses/{hid}` | read | read the current view |
| `POST` | `/customers/{cid}/hypotheses/{hid}/revisions` | author | new revision |
| `GET` | `/customers/{cid}/hypotheses/{hid}/revisions` | read | revision list |
| `GET` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}` | read | one revision |
| `GET` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}/compare` | read | compare with `from_revision` (query; defaults to the preceding revision) |
| `POST` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}/submit` | author | `SUBMIT` |
| `POST` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}/waiver` | author | record `CHALLENGE_WAIVER` |
| `POST` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}/review` | reviewer | `APPROVE`, `REJECT`, `REQUEST_EVIDENCE`, `MARK_DATA_GAP` |
| `POST` | `/customers/{cid}/hypotheses/{hid}/archive` | author or admin | `ARCHIVE` |
| `GET` | `/customers/{cid}/hypotheses/{hid}/gates` | read | latest gate run |
| `GET` | `/customers/{cid}/hypotheses/{hid}/gates/{run_id}` | read | one gate run |
| `GET` | `/customers/{cid}/hypotheses/{hid}/rubric` | read | rubric history |
| `POST` | `/customers/{cid}/hypotheses/{hid}/rubric` | author or reviewer | analyst rubric or AI acceptance |
| `GET` | `/customers/{cid}/hypotheses/{hid}/telemetry` | read | telemetry rows |
| `POST` | `/customers/{cid}/hypotheses/{hid}/telemetry` | author | add or replace a component assessment |
| `GET` | `/customers/{cid}/hypotheses/{hid}/feasibility` | read | feasibility history |
| `POST` | `/customers/{cid}/hypotheses/{hid}/feasibility` | author or reviewer | evaluate and store |
| `GET` | `/customers/{cid}/hypotheses/{hid}/challenge` | read | challenge history |
| `POST` | `/customers/{cid}/hypotheses/{hid}/challenge` | author | run the advisory challenge |
| `GET` | `/customers/{cid}/hypotheses/{hid}/handoff` | read | M6 handoff record |
| `GET` | `/customers/{cid}/hypothesis-review-queue` | read | queue for a reviewer |
| `GET` | `/customers/{cid}/hypothesis-audit` | read | audit history |
| `GET` | `/customers/{cid}/authorization-records` | read | list |
| `POST` | `/customers/{cid}/authorization-records` | admin | new version |
| `GET` | `/customers/{cid}/authorization-records/{aid}` | read | one record |
| `GET` | `/customers/{cid}/environment-records` | read | environment history |
| `POST` | `/customers/{cid}/environment-records` | admin | new environment version |
| `GET` | `/customers/{cid}/campaign-groups` | read | campaign labels for the filter |
| `POST` | `/customers/{cid}/hypothesis-runs` | author | single-customer run |
| `GET` | `/customers/{cid}/hypothesis-runs` | read | run list |
| `GET` | `/customers/{cid}/hypothesis-runs/{run_id}` | read | one run |
| `POST` | `/hypothesis-runs` | author | multi-customer runs |
| `GET` | `/hypothesis-run-batches/{batch_id}` | read | one poll for every run of one multi-customer request |
| `POST` | `/hypothesis-triage` | read | global triage shortlist |

### Request and response shapes

**Revision body** (canonical; the only revision schema). It is the `revision`
object of `POST /hypotheses` and the entire body of `POST …/revisions`; neither
form carries hypothesis-level fields.

```json
{"title": "…",
 "statement": "…",
 "able": {"actor": null, "behavior": "…", "location": "…", "evidence": "…"},
 "smart": {"specific": "…", "measurable": "…", "achievable": "…", "relevant": "…",
           "time_bound": {"start": "2026-11-01", "end": "2026-11-30"}},
 "attack_techniques": ["T1550.001"],
 "pyramid_level": "TTP",
 "data_components": ["…"],
 "expected_observation": "…",
 "benign_explanation": "…",
 "weakening_conditions": ["…"],
 "contradiction_conditions": ["…"],
 "confidence": {"level": "MODERATE", "rationale": "…"},
 "scope": {"environment": "…", "exclusions": ["…"]},
 "claim_ids": ["…"],
 "pir_revision_id": "…",
 "research_references": [],
 "coverage_gap_reason": null,
 "risk_reference": null}
```

Caps are those in "Limits and rate limits". `actor`, `coverage_gap_reason`,
`risk_reference` and `research_references` are the only nullable/defaulted fields;
the rest are required. A new revision keeps the same cited claim set.

**Manual create** `POST /customers/{cid}/hypotheses`:

```json
{"origin_kind": "TTP_DRIVEN",
 "trigger_type": "CTI",
 "trigger_ref": "TL-2026-0001",
 "campaign_label": "oauth-abuse",
 "revision": {"title": "…", "statement": "…",
              "able": {"actor": null, "behavior": "…", "location": "…", "evidence": "…"},
              "smart": {"specific": "…", "measurable": "…", "achievable": "…",
                        "relevant": "…",
                        "time_bound": {"start": "2026-11-01", "end": "2026-11-30"}},
              "attack_techniques": ["T1550.001"],
              "pyramid_level": "TTP",
              "data_components": ["…"],
              "expected_observation": "…", "benign_explanation": "…",
              "weakening_conditions": ["…"], "contradiction_conditions": ["…"],
              "confidence": {"level": "MODERATE", "rationale": "…"},
              "scope": {"environment": "…", "exclusions": ["…"]},
              "claim_ids": ["11111111-1111-4111-8111-111111111111"],
              "pir_revision_id": "55555555-5555-4555-8555-555555555555",
              "research_references": [],
              "coverage_gap_reason": null,
              "risk_reference": null}}
```

`revision` is exactly the canonical **Revision body** defined above. The create body
adds only hypothesis-level fields (`origin_kind`, `trigger_type`, `trigger_ref`,
`campaign_label`); `POST …/revisions` takes the Revision body alone, with no
hypothesis-level field.

The service builds the snapshot, evaluates gates and returns `201` with the
hypothesis, revision and snapshot digest. No gate run is persisted at create; the
first persisted run belongs to the revision's `SUBMIT` or `APPROVE`. A `BLOCKED`
gate returns `422 GATES_BLOCKED` with `gate_codes` containing the failing **detail
codes** from the gate table (`ABLE_BEHAVIOR_MISSING`, not `ABLE_INCOMPLETE`); no
gate run and no hypothesis row is written, because the hypothesis id does not exist
yet. A duplicate proposition returns `409 DUPLICATE_HYPOTHESIS`; no hypothesis row
is written in either case.

A non-null `campaign_label` is an upsert on the server: inside the same
`BEGIN IMMEDIATE` transaction, the service selects
`hypothesis_campaign_groups(customer_id, label)` or creates it, then stores its id
as `campaign_group_id`. `null` or an omitted label stores `NULL`; an empty string is
`422 VALIDATION`. The upsert also applies to `POST …/hypothesis-runs` and
`POST /hypothesis-runs`, one group per customer. There is no separate create route;
`GET …/campaign-groups` stays read-only.

The service reads the derived customer view
`GET /customers/{customer_id}/assessments` (`list_customer_assessments` in
`backend/customer_context.py`) and takes `assessment_overall` and
`business_impact.effective` from it, together with the `effective` `applicability`
and `pir_alignment`. It does not compute either value from a `relevance_assessments`
row and never defaults `MATCHED`. An absent value is `UNKNOWN`. The active PIR
revision comes from M2.

**Review** `POST …/review`:

```json
{"decision": "APPROVE",
 "expected_state_version": 3,
 "expected_revision_digest": "sha256:…",
 "reason_code": "REVIEW_COMPLETE",
 "note": "Scope and caveats confirmed.",
 "caveat_acknowledgements": ["CREDIBILITY_F6"],
 "supersedes_hypothesis_id": null}
```

`APPROVE` requires every `CAVEAT` to be acknowledged and every `NEEDS_REVIEW` to
be resolved. The response is the new state, the review row and the handoff.

Every transition body (`submit`, `review`, `archive`) carries
`expected_state_version` and `expected_revision_digest`. A `state_version`
mismatch is `409 STALE_STATE`; a `revision_digest` mismatch is `409 STALE_INPUT`.
`archive` also carries `reason_code` and `note`. `submit` carries no decision or
challenge field: only the two expected values. The stored challenge note or
`hypothesis_waivers` row for the same revision is what satisfies
`CHALLENGE_REQUIRED`; the waiver is recorded by `POST …/waiver` beforehand (see
"Challenge schema").

**Rubric** `POST …/rubric`:

```json
{"specificity": 3, "testability": 3, "falsifiability": 3, "relevance": 3,
 "pyramid_level_score": 3,
 "explanation": {"specificity": "…", "testability": "…", "falsifiability": "…",
                 "relevance": "…", "pyramid_level_score": "…"},
 "reviews_assessment_id": null}
```

`reviews_assessment_id` accepts an AI row only on Accept, and Accept must repeat the
AI scores and explanations exactly (`422 RUBRIC_ACCEPT_MISMATCH` otherwise); an
Override sends new scores with no reference. `threshold_total` and `threshold_min`
are server defaults, not client input.

**Telemetry** `POST …/telemetry`:

```json
{"data_component": "Process: Process Creation",
 "log_source_ref": "windows-security-4688",
 "visibility": "4", "device_completeness": "3", "field_completeness": "4",
 "timeliness": "5", "parsing_consistency": "4", "retention": "5",
 "retention_days": 90,
 "inventory_revision_id": "66666666-6666-4666-8666-666666666666",
 "evidence_ref": "revision_telemetry:…"}
```

Scores are strings so `UNKNOWN` is explicit. An integer score is `422`. The body
has no `required_days`: that value is server-derived from the revision time window
(see "Telemetry and feasibility").

**Run** `POST /customers/{cid}/hypothesis-runs`:

```json
{"trigger_type": "CTI", "trigger_ref": "TL-2026-0001",
 "claim_ids": ["11111111-1111-4111-8111-111111111111"],
 "pir_revision_id": "55555555-5555-4555-8555-555555555555",
 "campaign_label": "oauth-abuse",
 "provider_kind": "MOCK"}
```

Returns `202` with `{"run_id": "…", "status": "RUNNING"}` and the run is completed
by the service. `provider_kind=LLM` is refused unless the policy allows it.

**Multi run** `POST /hypothesis-runs`:

```json
{"customer_ids": ["…", "…"], "trigger_type": "CTI", "trigger_ref": "…",
 "claim_ids": ["…"], "campaign_label": "oauth-abuse", "provider_kind": "MOCK"}
```

All grants are checked before any run. One foreign or unknown id returns the
uniform `404` and creates zero runs. On success the response is `201` with
`{"batch_id": "…", "runs": [{"customer_id": "…", "run_id": "…", "status": "RUNNING"}, …]}`;
all runs share the batch id, each keeps its own customer-scoped `run_id`. The UI
polls `GET /hypothesis-run-batches/{batch_id}` once for the whole batch.

**Triage** `POST /hypothesis-triage`:

```json
{"trigger_type": "CTI", "trigger_ref": "…", "claim_ids": ["…"],
 "limit": 50, "offset": 0}
```

`limit` defaults to 50 and is capped at 200; `offset` is ≥ 0. A limit above 200 is
`422 VALIDATION`. The response is the paginated envelope below, ordered by the
documented tuple. It contains no other customer's hypothesis and no cross-customer
count; each item carries only the authorized customer's `customer_display_name` and
no contact, owner or workforce user data. A granted customer whose authorization
record is missing or expired is listed with `authorization_state=NOT_AUTHORIZED`
and cannot be selected for a run.

### Limits and rate limits

| Limit | Value |
| --- | --- |
| list page | 50 default, 100 maximum, `offset` ≤ 5000 |
| list date range | `since`/`until` ≤ 366 days; a wider range is `422` |
| revisions per hypothesis | 50 |
| claims per revision | 0 only for a claimless `RISK_DRIVEN` revision, otherwise 1–50 |
| claims per run | 0 only for a claimless `RISK_DRIVEN` run, otherwise 1–200, fetched in batches of at most 50 |
| ATT&CK techniques per revision | 20 |
| data components per revision | 20 |
| weakening or contradiction conditions | 10 each |
| title / statement | 200 / 2000 chars |
| behavior, location / evidence | 500 / 1000 chars |
| SMART fields | 1000 chars each |
| confidence rationale / review note | 2000 chars each |
| egress payload | 128 KiB |
| proposal / challenge output | 32 KiB / 16 KiB |
| generation runs | 10 per hour per actor per customer, 60 per day, 1 concurrent per customer |
| multi-customer ids | 50 |
| triage page | 50, maximum 200 customers in one response |
| request body | 256 KiB |
| bundle ids per call | 50 |
| run timeout | 60 s |

A limit breach is `422` for a body or `429` with `Retry-After` for a rate limit.
The rate limiter is durable, not in memory: it counts `generation_runs` rows for the
actor and customer with `created_at` inside the trailing hour and the trailing day,
inside the same `BEGIN IMMEDIATE` transaction that creates the run. Counters survive
a restart. The concurrency limit is the `generation_runs_one_running` partial unique
index. `RISK_DRIVEN` zero-claim runs count toward the same limits.

## Customer isolation

1. Every route resolves the customer through the M2 grant before any read or
   write. A foreign, malformed or unknown customer returns the same `404` body.
2. Every M5 table carries `customer_id`. Every query filters on it. A row whose
   `customer_id` differs from the route customer is a server defect and a test
   failure, not a `404`.
3. One prompt contains one customer context. The multi-customer route creates one
   run per customer; it never batches two contexts into one prompt.
4. A run's snapshot, egress payload and local context are customer-scoped. The
   customer token is per run and is not reused.
5. Campaign groups are customer-scoped. The same label may exist for two
   customers; the system never lists them together.
6. Global triage lists only customers the actor can access, with the same ids the
   M2 list returns and each authorized customer's `display_name`. It never reveals a
   customer the actor cannot access and never returns another user's data.
7. The review queue, audit and hypothesis lists filter by the route customer.
8. A test with customers A and B asserts that A's hypothesis, revision, refs,
   rubric, telemetry, feasibility, challenge, run, snapshot and handoff are absent
   from every B response, and that no A identifier appears in a B response body.

## Untrusted content isolation

1. Claim propositions, origin keys, PIR questions and provider text are untrusted
   data. The prompt builder delimits, labels and caps every value; it never
   concatenates a value into instruction text.
2. The UI renders every stored string with `textContent`, never `innerHTML`.
   Markdown is not rendered in a hypothesis field.
3. The API never echoes a provider title, summary or body. It returns ids, codes,
   counts and bounded fields.
4. A claim proposition that contains an instruction-like string is returned
   byte-identically in its field, changes no other field and changes the digest
   only through that value. No header, log line or audit row contains it.
5. Audit rows contain identifiers, codes and counts, never free text.
6. A model output that contains a URL, a tool request or an instruction is
   rejected by the strict schema; it is not executed and not displayed as
   guidance.

## UI behaviour

The studio is a new `frontend/hypothesis-studio.js` and
`frontend/hypothesis-studio.css`. It is a full-screen **section**, not a
`<dialog>`: the diff and the telemetry matrix cannot fit in the existing MSSP
dialogs at 360 px. The existing MSSP screens are `<dialog>`s sized
`min(850px, 90vw)` (`frontend/customer-registry.css:3`),
`min(900px, 92vw)` (`frontend/customer-context.css:1`) and
`min(1100px, 94vw)` (`frontend/evidence-library.css:1`); the studio takes the
content area instead.

Integration is fixed:

1. `frontend/index.html` adds a nav button
   `<button type="button" id="hypothesis-studio-nav" class="customer-registry-nav" hidden>`
   beside `#evidence-library-nav` (line 132), and a sibling of
   `#mantis-home-pane` inside `<main class="main-content">` (line 730):
   `<section id="hypothesis-studio" class="hypothesis-studio" aria-label="Hypothesis Studio" hidden>`.
   Both start `hidden`.
   The section is `position: fixed; inset: 0; overflow-y: auto;
   background: var(--bg-main); z-index: 60`, so it covers the current screen
   without changing `app.js` tab visibility; closing it reveals the unchanged
   screen underneath.
2. `index.html` loads `<link rel="stylesheet" href="hypothesis-studio.css?v=1">`
   with the other module styles and `<script src="hypothesis-studio.js?v=1"></script>`
   after `evidence-library.js` (line 5811).
3. `top-nav.js` only moves the existing node: add `hypothesis-studio-nav` to the
   `mssp.elements` array (`frontend/top-nav.js:7`). It does not own visibility; its
   existing `MutationObserver` hides the whole MSSP group while every entry is
   `hidden`.
4. `hypothesis-studio.js` owns both `hidden` flags. On `mantis:identity` it reads
   `window.MantisAuth.getUser()`, calls the existing `GET /api/mssp/registry/context`,
   and unhides the nav and section only when `result.user_id` equals the current
   user id — the same `identity()`/`reset()` contract as
   `customer-context.js:133-148` and `evidence-library.js:1643-1649`. That one
   response is also the only source of the actor id and `can_administer`: the
   actor id is `user_id`, and the admin forms are shown only when
   `can_administer=true`; the server re-checks both on every route. With a null or
   changed identity it hides both, closes the section and clears every panel.
   `app.js` does not route it: the entry is a button, not a `.nav-item[data-tab]`.
5. The nav click opens the section, sets `aria-current="page"`, remembers the
   invoking element and closes any open MSSP `<dialog>`. It also closes the MSSP top
   menu explicitly: `top-nav.js` keeps `.top-menu-panel` open on a click inside it
   (`frontend/top-nav.js:203`) and the panel sits at `z-index: 70`
   (`frontend/top-nav.css:36-38`) above the studio at `60`, so a document click
   cannot be relied on. Opening the studio removes `.open` from every
   `.top-menu` wrapper and sets every `.top-menu-trigger` to
   `aria-expanded="false"`, the same state `closeAll()` produces. The layer order is
   explicit and fixed: base app < studio `60` < MSSP top menu `70` < the existing
   `mantis-dialog-overlay` `99999`. The studio nav button keeps
   `aria-current="page"` while the section is open and drops it on close. **Back**
   (and Escape when no menu or dialog is open) reverses exactly that: close the
   section, reopen the remembered MSSP dialog if one was open, otherwise focus the
   invoking MSSP nav button. There is no "MSSP home" screen and no home link.

The module uses the existing design tokens and one module-local `request()` plus a
separate `renderError()` layer; it does not copy a request/error pair into every
panel. There is no shared fetch wrapper in this codebase.

Navigation: add the fifth entry `hypothesis-studio-nav` (label "Hypothesis
Studio") to the MSSP group in `frontend/top-nav.js:7`. `frontend/test-top-nav-mssp.cjs`
asserts four buttons today (`:48`); the same change loads
`hypothesis-studio.js` through `evalFile`, sets `mantis:identity`, and asserts five
visible entries and that clicking the studio entry opens
`#hypothesis-studio`. A new id without that test edit is a failing test, not a
lenient one.

### Panels and who sees them

The approved scope list is a floor, not a ceiling. Every panel below has one row
in `scope-m5-hypothesis-studio.md` → "UI panel traceability" naming its workflow
step or M5 slice; a panel without that row is removed, not kept as an extra.

| Panel | Behaviour | Visible to |
| --- | --- | --- |
| Dashboard | List and search hypotheses for the route customer; filters for state, origin kind, trigger type and campaign group. No customer filter and no cross-customer counts: every list route is customer-scoped, and the cross-customer surface is triage, which returns customers rather than hypotheses. `total` and `has_more` come from the list envelope | any granted analyst |
| Trigger | Select accepted claims, show the bundle digest and the missing-claim reasons | author |
| Customer | Select only from the actor's authorized list; the selected customer id is never rendered in a prompt preview | author |
| Authoring | Manual and AI tabs; AI shows "AI proposal — not verified" until approved; a stepper shows the twelve workflow steps. The author edits; a reviewer gets the same fields in read-only Review mode (title, statement, SMART/ABLE, conditions, claim basis), with no Save or Submit and a link to Compare | author (edit); reviewer (read-only Review) |
| Evidence | Claim id, Admiralty pair, analyst confidence, independent-line count and `UNKNOWN`; proposition and origin text are read from the M4 bundle at read time (see below), never copied into M5 | any granted analyst |
| SMART/ABLE | Five SMART fields and four ABLE fields, with per-field completeness and an explicit "actor not asserted" | author |
| Rubric | Five 1–3 scores, per-score explanation, total, threshold and pass state; AI rows are marked and need a human decision; Accept and Override are separate buttons. With no rubric, the threshold and total are absent | author, reviewer |
| PIR/relevance | Active PIR revision, applicability, alignment, `assessment_overall` and business impact | any granted analyst |
| Telemetry | Six dimensions per component, `UNKNOWN` allowed, evidence reference required for a score | author |
| Feasibility | `GO`, `CONDITIONAL`, `NO_GO`, `UNKNOWN`, `NOT_AUTHORIZED`; the server-generated caveat is shown verbatim | any granted analyst |
| Challenge | Advisory critique, labelled advisory; "Record waiver" is an author-only action that opens a note form and calls `POST …/waiver`; it does not submit the draft. The reviewer reads the note and waiver | author (record waiver); any granted analyst (read) |
| Review queue | Only `UNDER_REVIEW` hypotheses, excluding the actor's own; shows author and run requester | reviewer |
| Compare | Revision diff of one hypothesis; no cross-hypothesis or cross-customer comparison | any granted analyst |
| Audit | Reverse-chronological review and audit rows with `X-Request-ID` | any granted analyst |
| Environment records | History and creation of `customer_environment` revisions | read: any granted analyst; write: admin |
| Authorization records | History and creation of authorization revisions, with validity, actions and the environment revision they cite | read: any granted analyst; write: admin |
| Runs | Generation and challenge run list and status, with retry and `error_code` | any granted analyst; create: author |
| Multi-customer run | Select up to 50 authorized customers; creates one isolated run per customer | author |
| Triage | Ranked authorized-customer shortlist; select which customers get a run. Shows "rank N of M" and the reason codes; `rank_key` is never shown as a score | any granted analyst |
| Handoff | Approved revision and its M6 handoff record | any granted analyst |
| Actions | Persistent bar under the panel: Archive, name a successor on approval (the system applies `SUPERSEDE` in the same transaction), Submit, record waiver, request evidence, mark data gap and caveat acknowledgement, each with the reason/note the server requires. Archive and approve-with-supersede use the danger confirmation | per the state matrix |

### State × role matrix

Cells say what is enabled; anything not named is disabled with the reason shown.
`author` is the revision author, `requester` is the run's `created_by`; the
reviewer role is any other granted analyst.

| State | Author | Reviewer | Admin |
| --- | --- | --- | --- |
| `DRAFT` | edit only through a new revision; save, submit (after a stored challenge or a recorded waiver), archive | request evidence, mark data gap | archive |
| `NEEDS_EVIDENCE` | new revision; archive; the banner names the missing evidence or `ORIGIN_CHANGED` | request evidence again | archive |
| `DATA_GAP` | new revision after telemetry changes; archive | mark data gap again | archive |
| `UNDER_REVIEW` | read only; cannot approve or reject; "waiting for an independent reviewer" | read every field in Review mode; approve, reject, request evidence; approve disabled until every caveat is acknowledged. `MARK_DATA_GAP` is not available here: a telemetry problem in review is `REQUEST_EVIDENCE`, because the data-gap transition does not start from `UNDER_REVIEW` | archive |
| `APPROVED` | read; create a successor; archive | read | archive |
| `REJECTED` | read; create a successor hypothesis; archive | read | archive |
| `ARCHIVED` | read; create a successor hypothesis | read | read |
| `SUPERSEDED` | read; link to successor via `successor_hypothesis_id`; create a successor hypothesis | read | read |

Disabled reasons are explicit, not a grey button: edit is disabled outside `DRAFT`
("revisions are immutable; create a new revision"), approve is disabled outside
`UNDER_REVIEW` ("not under review"), approve is disabled for the author or requester
("separation of duties"), approve is disabled with an unacknowledged caveat
("acknowledge every caveat first"), submit is disabled without a challenge
("run the challenge or record a waiver"), and a run is disabled with
`NOT_AUTHORIZED` ("no valid hunting authorization").

`locked` is the **author-facing** state: the hypothesis is outside `DRAFT`, so the
author may read but not edit. A reviewer is not "locked out": for a reviewer the
Authoring panel opens in **Review mode**, step 11 of the approved workflow,
including `UNDER_REVIEW` where the approve and reject actions appear. Review mode
renders the same stored title, statement, SMART and ABLE fields, conditions, claim
basis and evidence as read-only text, with no Save, Submit or editable control,
plus Compare. A reviewer can therefore read everything needed before approve or
reject. Review mode and the locked editor never show a disabled copy of an input;
they show text and the reason.

A customer the actor cannot access is never a shell with every tab disabled. The
studio resolves the customer before rendering the shell: no grant is the uniform
`404` page state described under "Page-level states".

Empty states name the next action, not a blank region: "No hypotheses for this
customer yet — create one from a trigger", "No hypotheses are waiting for your
review", "No challenge has been run — run it or record a waiver", and "No runs for
this customer yet". Every panel has three distinct non-success states: **loading**
(skeleton with `role="status"` and the panel name), **empty** (the named next
action), and **no assessment** (the evidence or telemetry row does not exist yet,
shown as "not assessed", never as `UNKNOWN`). `UNKNOWN` is reserved for a stored
`UNKNOWN` value; the two are never conflated.

Page-level states render before the shell, with no nav rail, no tabs and no
disabled controls:

| Response | Page state |
| --- | --- |
| `401` | "Sign in to continue" and the existing sign-in path; no data request retried |
| `403` outside Team Server mode | "Hypothesis Studio requires Team Server mode"; no shell |
| `404` (unknown, malformed or ungranted customer) | the uniform "Not found" page; no Retry, no tabs, no "not available" tab strip |
| `503` on the initial store read | "Store unavailable" page with one Retry that repeats the initial read |

A `403 SEPARATION_OF_DUTIES` is not a page state: it is an action banner inside a
valid shell.

Each panel loads independently. A `503` in rubric, telemetry, challenge, gates,
feasibility, runs or handoff replaces only that panel with its error and a Retry
that repeats the same GET; the shell, dashboard, evidence and the other panels stay
usable. A `404` in a panel replaces only that panel with its not-found state and
**no Retry**; a `404` never blanks the studio and never creates a run. A panel
failure never creates a run.

Banners and refusals:

| Signal | UI behaviour |
| --- | --- |
| `409 STALE_STATE` | banner "This hypothesis changed; reloaded", refresh the read model, keep the editor text, focus the banner |
| `409 STALE_INPUT` | banner names `BUNDLE`, `EGRESS_PAYLOAD` or `LOCAL_CONTEXT`; the old revision stays read-only. The only action is "create a successor hypothesis" with the new claim set, enabled for the author only; a reviewer sees the banner and the delta read-only and cannot create it |
| `403 SEPARATION_OF_DUTIES` | "You cannot review your own proposal"; approve/reject disabled for the actor and the reason shown |
| `409 CHALLENGE_REQUIRED` | submit stays disabled; banner links to the Challenge panel and the "Record waiver" action |
| `409 CAVEAT_UNACKNOWLEDGED` | approve stays disabled; the unacknowledged caveat list is shown with a checkbox per code and a note field |
| `429 RATE_LIMITED` | show `Retry-After` in seconds; retry countdown; no auto-retry |
| `502 PROVIDER_UNAVAILABLE` | run status panel shows the error code; a manual Retry button creates a new run |
| `503 STORE_UNAVAILABLE` on a read | the page or the affected panel shows the error and a Retry button that repeats the same GET; creating a new run is disabled while the store is unavailable |
| `409 ILLEGAL_TRANSITION`, `422 RUBRIC_ACCEPT_MISMATCH`, `422 CHALLENGE_RUN_TYPE`, `422 PAYLOAD_TOO_LARGE` | banner with the human sentence, `reason_code` and `request_id`; the form keeps its values and the failing control keeps focus |
| `DATA_GAP` / `NEEDS_EVIDENCE` | these are both a state and a gate verdict. The banner uses the state; the gate panel shows the verdict and detail code. The two are never conflated in text |
| `NOT_AUTHORIZED` | feasibility shows `NOT_AUTHORIZED`; no telemetry is requested; the run and submit actions are disabled with "no valid hunting authorization" |

### Refusal and detail messages

The refusal body is `{"detail": <human string>, "reason_code": <code>,
"gate_codes": [<detail code>, …], "field": <JSON Pointer or null>,
"request_id": <id>}`. `gate_codes` is the single dictionary: for a create `422` it
contains the failing **detail codes** from the gate table, and for a persisted gate
run the same values appear as `detail_code`. `detail` is a human sentence.

`field` is an RFC 6901 JSON Pointer into the submitted body, e.g.
`/revision/able/behavior`, `/revision/smart/time_bound/end`, or
`/revision/weakening_conditions/2` (arrays are 0-based). `null` means the refusal is
panel- or page-level. Every input and every dynamic list row carries
`data-field="<pointer>"`; on a refusal the UI focuses
`[data-field="<pointer>"]`, and for a row it focuses the row's input, never the
container. When the target is absent, focus moves to the panel heading with
`tabindex="-1"`.

A FastAPI validation `detail` can be an array of `{loc, msg, type}` objects. The
error layer normalises it: the human string is the first three `msg` values joined
by `; `, and `field` is built from the first `loc` tail as a JSON Pointer after
removing the request wrapper. A non-string, non-array detail is "Request refused".
Raw objects are never rendered.

The UI shows `detail`, `reason_code`, `request_id` and, when present, the gate list.
The table below is the same dictionary as `gate_codes`: there is no second code
set.

Gate detail codes map to one message, one field or panel, and one focus target:

| Detail code | Message | Field / panel | Focus target |
| --- | --- | --- | --- |
| `SCHEMA_<FIELD>` | "This field is missing, unknown or over its limit." | the named field | that input |
| `ABLE_BEHAVIOR_MISSING` | "Behavior is required." | ABLE | behavior input |
| `ABLE_LOCATION_MISSING` | "Location is required." | ABLE | location input |
| `ABLE_EVIDENCE_MISSING` | "Evidence expectation is required." | ABLE | evidence input |
| `SMART_<FIELD>` | "This SMART element is required." | SMART | that SMART input (or the named element's control) |
| `SMART_TIME_WINDOW_INVALID` | "The end date must be after the start date." | SMART | end date |
| `SMART_WINDOW_EXCEEDS_RETENTION` | "The window is longer than the customer's retention." | SMART | start date |
| `SMART_RETENTION_UNKNOWN` | "The customer retention is unknown; the window cannot be confirmed." | SMART | retention link |
| `SMART_ATTACK_MISSING` | "At least one ATT&CK technique is required." | Authoring | technique field |
| `SMART_DATA_COMPONENT_MISSING` | "At least one data component is required." | Authoring | data-component field |
| `BASIS_NO_CLAIM_NO_TTP` | "A TTP hypothesis needs a technique reference." | Trigger | technique list, or — for a claimless `TTP_DRIVEN` body without a gap reason — the `coverage_gap_reason` input (`/revision/coverage_gap_reason`) |
| `BASIS_NO_REFERENCE` | "A hypothesis needs a claim, TTP or risk reference." | Trigger | claim selector |
| `REF_CLAIM_UNKNOWN` | "A cited claim is not in this snapshot." | Evidence | claim ref |
| `REF_ASSESSMENT_UNKNOWN` | "A cited assessment is not in this snapshot." | Evidence | claim ref |
| `REF_PIR_UNKNOWN` | "The PIR revision is not in this snapshot." | PIR/relevance | PIR selector |
| `REF_INVENTORY_UNKNOWN` | "The inventory revision is not in this snapshot." | Telemetry | inventory ref |
| `REF_ENVIRONMENT_UNKNOWN` | "The environment revision does not exist." | Feasibility | environment banner |
| `DIGEST_CLAIM_MISMATCH` | "A claim changed after the snapshot was taken." | Evidence | claim ref |
| `DIGEST_BUNDLE_MISMATCH` | "The assessment bundle changed." | Evidence | bundle digest |
| `DIGEST_TTP_MISMATCH` | "The TTP basis changed." | Trigger | TTP basis |
| `CUSTOMER_NOT_GRANTED` | "You do not have access to this customer." | page | back link |
| `CUSTOMER_MISMATCH` | "This row belongs to another customer." | page | back link |
| `AUTH_RECORD_MISSING` | "No authorization record exists." | Feasibility | authorization panel |
| `AUTH_EXPIRED` | "The authorization record has expired." | Feasibility | authorization panel |
| `AUTH_ACTION_NOT_ALLOWED` | "The record does not allow query." | Feasibility | authorization panel |
| `AUTH_STATUS_NOT_AUTHORIZED` | "Hunting is not authorized." | Feasibility | authorization panel |
| `DUPLICATE_OPEN` | "An open hypothesis already uses this proposition." | Dashboard | related hypothesis link |
| `STALE_BUNDLE` | "The assessment bundle changed." | page banner | create successor hypothesis |
| `STALE_EGRESS_PAYLOAD` | "The egress input changed." | page banner | create successor hypothesis |
| `STALE_LOCAL_CONTEXT` | "The customer context changed." | page banner | create successor hypothesis |
| `ORIGIN_CHANGED` | "The claim's origin changed after its rating; M4 must reassess it." | Evidence | affected claim |
| `ORIGIN_ASSESSMENT_MISSING` | "The claim has no current assessment." | Evidence | affected claim |
| `PAYLOAD_CONTAINS_CUSTOMER_NAME` | "The payload contains the customer name and was not sent." | Trigger | PIR/claim field |
| `PAYLOAD_CONTAINS_CONTACT` | "The payload contains a contact and was not sent." | Trigger | PIR/claim field |
| `PAYLOAD_CONTAINS_CUSTOMER_ID` | "The payload contains a customer id and was not sent." | Trigger | PIR/claim field |
| `PAYLOAD_CONTAINS_ENVIRONMENT_VALUE` | "The payload contains an environment value and was not sent." | Trigger | claim field |
| `PAYLOAD_CONTAINS_ROE` | "The payload contains a rules-of-engagement reference and was not sent." | Trigger | claim field |
| `TELEMETRY_SCORE_WITHOUT_EVIDENCE` | "A score needs an inventory revision and evidence." | Telemetry | the missing input of the first scored row: `/telemetry/inventory_revision_id` or `/telemetry/evidence_ref` |
| `TELEMETRY_COMPONENT_MISSING` | "A required component has no assessment." | Telemetry | first missing row |
| `TELEMETRY_COMPONENT_UNKNOWN` | "A required component is unknown." | Telemetry | first unknown row |
| `TELEMETRY_VISIBILITY_ZERO` | "A required component has no visibility." | Telemetry | zero row |
| `CREDIBILITY_F6` | "Source reliability F or credibility 6: acknowledge before approval." | Evidence | caveat checkbox |
| `CREDIBILITY_UNRATED` | "The claim is unrated." | Evidence | caveat checkbox |
| `CREDIBILITY_CONTRADICTED` | "The evidence is contradictory." | Evidence | caveat checkbox |
| `PIR_INACTIVE` | "The PIR is not active and no risk reference exists." | PIR/relevance | PIR selector |
| `PIR_INACTIVE_RISK_BASIS` | "The PIR is inactive; the risk reference is the basis." | PIR/relevance | risk reference |
| `FALSIFIABILITY_MISSING_OBSERVATION` | "An expected observation is required." | Authoring | observation field |
| `FALSIFIABILITY_MISSING_WEAKENING` | "At least one weakening condition is required." | Authoring | weakening list |
| `FALSIFIABILITY_MISSING_CONTRADICTION` | "At least one contradiction condition is required." | Authoring | contradiction list |
| `RUBRIC_MISSING` | "A rubric assessment is required." | Rubric | first score |
| `RUBRIC_TOTAL` | "The rubric total is below the threshold." | Rubric | total |
| `RUBRIC_DIMENSION_<DIMENSION>` | "The named dimension scored 1." e.g. `RUBRIC_DIMENSION_SPECIFICITY` | Rubric | that score |
| `RUBRIC_AI_UNREVIEWED` | "An analyst must accept or override the AI rubric." | Rubric | Accept / Override |
| `RELEVANCE_NOT_MATCHED` | "The overall relevance is not matched; confirm or reject." | PIR/relevance | caveat checkbox |
| `RELEVANCE_UNKNOWN` | "The overall relevance is unknown; confirm or reject." | PIR/relevance | caveat checkbox |

Lifecycle and run codes carry their own message: `STALE_STATE`, `ILLEGAL_TRANSITION`,
`SEPARATION_OF_DUTIES`, `CHALLENGE_REQUIRED`, `CAVEAT_UNACKNOWLEDGED`, `RATE_LIMITED`,
`RUN_IN_PROGRESS`, `PROVIDER_UNAVAILABLE`, `STORE_UNAVAILABLE`,
`EGRESS_POLICY_MISSING`, `PAYLOAD_TOO_LARGE`, `VERSION_LIMIT`. Each is rendered as a
banner with the `request_id`, never as a generic "error".

The error layer is one function, not a copy inside every panel: `request()` fetches,
parses and throws a typed error `{status, detail, reason_code, gate_codes, field,
request_id}`; `renderError(error, scope)` chooses page, panel, banner or inline and
performs the focus move. `request()` never touches the DOM. The scope has exactly
four values: `page`, `panel`, `banner`, `inline`.

Every `reason_code` has one surface. The fallback for an unknown or missing code is
the banner "Request refused", the raw code when it is a string, and the
`request_id`; the UI never invents a sentence.

| `reason_code` | Surface | UI action |
| --- | --- | --- |
| `DEPLOYMENT_MODE` | page | "requires Team Server mode"; no shell |
| `INVALID_IDENTITY` | page | sign-in state; reset on `mantis:identity` |
| `CUSTOMER_NOT_FOUND` | page | uniform "Not found"; no Retry |
| `FORBIDDEN_ROLE` | banner | name the action; refresh the read model |
| `SEPARATION_OF_DUTIES` | banner | disable approve/reject for the actor |
| `ILLEGAL_TRANSITION` | banner | refresh state; keep form values |
| `STALE_STATE` | banner | refresh the read model; keep editor text |
| `DUPLICATE_HYPOTHESIS` | banner | link the open duplicate |
| `STALE_INPUT` | banner | successor hypothesis for the author only |
| `GATES_BLOCKED` | inline + banner | map every `gate_codes` entry to its field |
| `RUBRIC_BELOW_THRESHOLD` | inline | focus the rubric total; show threshold |
| `AUTHORIZATION_MISSING` | panel | authorization panel; disable run/submit |
| `CAVEAT_UNACKNOWLEDGED` | banner | show the caveat checklist |
| `CHALLENGE_REQUIRED` | banner | link Challenge and "Record waiver" |
| `WAIVER_NOTE_REQUIRED` | inline | focus the waiver note |
| `EGRESS_POLICY_MISSING` | page/panel | disable AI actions; no Retry |
| `EGRESS_PRODUCTION_FORBIDDEN` | panel | refuse the run; keep the form |
| `EGRESS_IDENTIFIER_LEAK` | inline | map `PAYLOAD_CONTAINS_<KIND>` to the field |
| `RATE_LIMITED` | banner | show `Retry-After`; countdown; no auto-retry |
| `RUN_IN_PROGRESS` | banner | link the running run |
| `PROVIDER_UNAVAILABLE` | panel | Retry creates a new run |
| `STORE_UNAVAILABLE` | page/panel | Retry repeats the same GET |
| `VALIDATION` | inline | normalise the FastAPI array; focus `field` |
| `VERSION_LIMIT` | banner | offer a successor hypothesis |
| `CONFLICT` | banner | refresh and retry once |
| `PAYLOAD_TOO_LARGE` | inline | keep values; focus the trigger field |
| `RUBRIC_ACCEPT_MISMATCH` | inline | keep the rubric values; focus Accept |
| `CAVEAT_CLIENT_SUPPLIED` | inline | remove the client note; focus the caveat list |
| `CHALLENGE_RUN_TYPE` | banner | open the Challenge panel |

`AUTHORIZATION_MISSING` and `RUBRIC_BELOW_THRESHOLD` also appear as gate detail
codes in a persisted run; the surface is the same panel or banner.

### Response shapes

Every list route returns
`{"items": [...], "total": <int>, "has_more": <bool>, "limit": <int>, "offset": <int>}`.
`total` is counted after filters, before pagination. Every single read returns the
object itself. All identifiers are strings; `null` means absent, never `""`.

| Route | Response shape |
| --- | --- |
| `GET /customers/{cid}/hypotheses` | envelope of **hypothesis summary**: `id`, `customer_id`, `origin_kind`, `trigger_type`, `trigger_ref`, `proposition_key`, `state`, `state_version`, `current_revision_id`, `current_revision` (`id`, `revision`, `title`, `revision_digest`, `author_kind`, `author_id`, `created_at`), `campaign_group` (`id`, `label` or null), `successor_hypothesis_id` (id or null), `updated_at`, `updated_by` |
| `GET /customers/{cid}/hypotheses/{hid}` | the summary plus top-level `revision_digest`, `author_id`, `created_at`, `created_by`, `related_hypotheses` (`id`, `state`, `shared_claim_id`), `generation_run` (`id`, `run_type`, `status`, `provider_kind`, `model_id`, `created_by`, `dataset_version`, `error_code`, `created_at`, `finished_at` or null), `effective_feasibility` (`decision`, `caveat_code`), `acknowledged_caveats`, `successor_hypothesis_id` |
| `GET …/revisions` | envelope of revision rows: `id`, `revision`, `title`, `revision_digest`, `author_kind`, `author_id`, `supersedes_id`, `created_at` |
| `GET …/revisions/{rid}` | the full revision content (ABLE, SMART, techniques, data components, observation, explanations, conditions, confidence, basis, scope) plus `revision_digest` and the bound ids |
| `GET …/revisions/{rid}/compare` | `from_revision`, `to_revision`, `fields: [{field, from, to}]`, `changed_count`; only two revisions of this hypothesis. The optional `?from_revision=<n>` query selects the base; omitted, it defaults to `rid - 1`. Revision 1 with no query is `422 VALIDATION` |
| `GET …/gates` and `…/gates/{run_id}` | `gate_run_id`, `revision_id`, `run_kind`, `actor_id`, `actor_label`, `created_at`, `results: [{gate_code, verdict, detail_code}]` in the fixed order; `blocked_count`, `caveat_count`, `needs_review_count` |
| `GET …/rubric` | envelope of `id`, `specificity`, `testability`, `falsifiability`, `relevance`, `pyramid_level_score`, `total_score`, `threshold_total`, `threshold_min`, `passed`, `explanation`, `assessor_kind`, `assessor_id`, `model_id`, `reviews_assessment_id`, `effective`, `created_at` |
| `GET …/telemetry` | envelope of `id`, `data_component`, `log_source_ref`, six score strings, `retention_days`, `required_days`, `inventory_revision_id`, `evidence_ref`, `created_at`, `created_by` |
| `GET …/feasibility` | envelope of `id`, `decision`, `caveat_code`, `caveat_note`, `authorization_record_id`, `telemetry_summary`, `decided_by`, `created_at`, `effective` |
| `GET …/challenge` | envelope of `id`, `generation_run_id`, `provider_kind`, `model_id`, `note` (structured challenge), `note_digest`, `waiver` (`reason_code`, `note`, `actor_id` or null), `created_at` |
| `GET …/hypothesis-review-queue` | envelope of summary rows plus `author_id`, `author_label`, `requester_id`, `requester_label` |
| `GET …/hypothesis-audit` | envelope of `id`, `action`, `entity_type`, `entity_id`, `revision`, `result`, `reason_code`, `request_id`, `actor_id`, `actor_label`, `created_at` |
| `GET …/hypothesis-runs` and `…/{run_id}` | run row: `id`, `customer_id`, `run_type`, `mode`, `status`, `provider_kind`, `provider_id`, `model_id`, `prompt_template_version`, `output_schema_version`, `policy_version`, `dataset_version`, `input_snapshot_id`, `snapshot_digest`, `batch_id`, `error_code`, `token_input`, `token_output`, `duration_ms`, `created_at`, `created_by`, `created_by_label`, `finished_at`; the customer token is never returned. The list accepts one optional `?status=` filter with `RUNNING`, `SUCCEEDED`, `FAILED`, `REFUSED` or `TIMED_OUT`; any other value is `422 VALIDATION` |
| `GET /hypothesis-run-batches/{batch_id}` | `batch_id`, `runs: [run row, …]` for every run in the batch. Every customer grant is re-checked; one revoked or foreign run makes the whole response the uniform `404` |
| `GET …/handoff` | `id`, `revision_id`, `handoff_code`, `snapshot_digest`, `revision_digest`, `approved_by`, `approved_by_label`, `created_at` |
| `GET …/authorization-records` | envelope of `id`, `revision`, `status`, `allowed_actions`, `valid_from`, `valid_until`, `environment_revision_id`, `supersedes_id`, `created_at`, `created_by` |
| `GET …/environment-records` | envelope of `id`, `revision`, `environment_type`, `siem_product`, `siem_version`, `edr_product`, `edr_version`, `retention_days`, `telemetry_retention_note`, `roe_reference`, `data_handling`, `escalation_owner`, `data_class`, `supersedes_id`, `created_at`, `created_by` |
| `GET …/campaign-groups` | envelope of `id`, `label`, `created_at`, `created_by`; used to populate the campaign filter |
| `POST /hypothesis-triage` | `{items, total, has_more, limit, offset}`; each item is `customer_id`, `customer_display_name`, `pir_alignment`, `applicability`, `business_impact`, `telemetry_feasibility`, `authorization_state`, `rank_key`, `rank_reason_codes` |

The review queue resolves `author_label` and `requester_label` server-side by
joining the route customer's active `grants` rows to the workforce user record the
request already carries. The label is that user's display name (`username` in the
current workforce schema); no email, no role and no other user is returned. The
join is bounded by the already authorized grant list for this customer; it does not
enumerate the user directory. An unresolved id is shown as the raw id. The queue
excludes hypotheses whose author or requester is the caller. The same lookup fills
`actor_label`, `created_by_label` and `approved_by_label` in gates, audit, runs and
handoff; an unresolved id stays the raw id.

Triage resolves `customer_display_name` server-side from the customer row reached
through the actor's already authorized grant — the same `display_name` the M2
customer list returns, not a second registry read. The join stops at
grant → customer: no workforce user row, no owner identity, no email, no contact
and no other user's data is returned, and the query never enumerates the directory
or a customer the actor cannot access.

The evidence panel reads proposition, origin and independent-line values from the
M4 bundle at read time through the existing
`GET /api/mssp/intel/assessment-bundles` route. M5 stores only ids, digests and the
Admiralty pair; it does not copy provider text. A claim in `missing` renders as
`UNKNOWN` with the missing reason.

### Request shapes

| Route | Body |
| --- | --- |
| `POST …/revisions` | the canonical Revision body above; no hypothesis-level field |
| `POST …/submit` | `{"expected_state_version": <int>, "expected_revision_digest": "sha256:…"}`; no decision or challenge field |
| `POST …/waiver` | `{"expected_state_version": <int>, "expected_revision_digest": "sha256:…", "reason_code": "CHALLENGE_WAIVER", "note": "…"}`; `note` 1–2000 characters, only `CHALLENGE_WAIVER` accepted |
| `POST …/archive` | `{"expected_state_version": <int>, "expected_revision_digest": "sha256:…", "reason_code": "…", "note": "…"}` |
| `POST …/challenge` | `{"provider_kind": "MOCK" \| "LLM", "expected_revision_digest": "sha256:…"}`; returns `202 {"run_id": "…", "status": "RUNNING"}` |
| `POST …/feasibility` | `{"expected_revision_digest": "sha256:…"}`; the decision is computed, never supplied |
| `POST …/authorization-records` | `{"status": "…", "allowed_actions": ["query"], "valid_from": "YYYY-MM-DD", "valid_until": "YYYY-MM-DD", "environment_revision_id": "…", "supersedes_id": null}` |
| `POST …/environment-records` | `{"environment_type": "…", "siem_product": null, "siem_version": null, "edr_product": null, "edr_version": null, "retention_days": 90, "telemetry_retention_note": null, "roe_reference": "…", "data_handling": {"egress_allowed": false, "allowed_fields": [], "residency": null}, "escalation_owner": "…", "data_class": "SYNTHETIC", "supersedes_id": null}` |
| `POST …/rubric` | the five scores and explanations plus `reviews_assessment_id`; Accept must equal the AI row, Override must not reference it |

Write responses are exact:

| Route | Status | Body |
| --- | --- | --- |
| `POST /customers/{cid}/hypotheses` | `201` | `{hypothesis, revision, snapshot_digest}` |
| `POST …/revisions` | `201` | `{revision, gate_run}` |
| `POST …/submit`, `…/review`, `…/archive` | `200` | `{state, state_version, review, gate_run}`, plus `handoff` on `APPROVE` |
| `POST …/waiver` | `201` | `{waiver}` |
| `POST …/rubric`, `…/telemetry`, `…/feasibility` | `201` | `{rubric\|telemetry\|feasibility}` with `effective` where the read shape has it |
| `POST …/challenge` | `202` | `{run_id, status}` |
| `POST …/hypothesis-runs` | `202` | `{run_id, status}` |
| `POST /hypothesis-runs` | `201` | `{batch_id, runs: [{customer_id, run_id, status}]}` |
| `POST …/authorization-records`, `…/environment-records` | `201` | `{record}` |
| `POST /hypothesis-triage` | `200` | `{items, total, has_more, limit, offset}` |

### Revision creation and the editor

A revision row exists only after **Save** (`POST …/revisions`); the editor keeps a
local draft before that. **Submit** only transitions the saved revision and never
creates one. A `422` on Save creates no row and the editor keeps every entered value
with inline errors. At the 50-revision cap the server returns
`409 VERSION_LIMIT`; the editor stays open and offers "create a successor
hypothesis", never an in-place rewrite. The same rule applies to the 50-claim cap:
a 51st claim is refused before any row is written.

The local draft is guarded with the minimum that prevents silent loss. Leaving the
editor with unsaved changes — panel switch, hash change, Back, or `beforeunload` for
a tab close — opens the existing `mantisConfirm` with "Discard unsaved changes?"
and the entered values stay until the author confirms. The draft text is also kept
in `sessionStorage` under `hs-draft:<customer>:<hypothesis>:<revision>` and restored
only within the same tab session, so a reload does not lose it; it is cleared on
successful Save and on explicit discard. The stored draft is not a revision, is
never sent to a model and never survives the session. A guard must not fire on a
`409 STALE_STATE` refresh, which keeps the editor text by contract.

Server caps are mirrored in the UI as `maxlength` on every bounded input, a live
character counter, an inline error at the field and no data loss on refusal:
title 200, statement 2000, trigger_ref 200, campaign_label 200, behavior/location
500, evidence expectation 1000, SMART fields 1000, confidence rationale/review
note 2000, explanation 500, caveat note 1000, coverage_gap_reason 500,
scope_environment 200, claim ids 50, techniques 20, data components 20,
conditions 10 each, scope exclusions 10, research references 20.

The telemetry editor renders `required_days` as read-only text with its source:
"Inclusive days in the hypothesis window 2026-11-01–2026-11-30: 30", plus the
effective environment revision and `retention_days` when one exists. It has no
input, no `maxlength` and no client value.

### Workflow stepper and manual mode

The twelve-step workflow is a persistent stepper with each step's stored artefact or
gate result. Manual mode does not skip steps 1–6: it collects the trigger, claims,
customer, PIR and relevance in a compact form, the server builds the snapshot, and
the author enters at step 7. That is why `origin_kind`, `trigger_type`, `trigger_ref`,
`claim_ids` and `pir_revision_id` are still required by the create body. The stepper
marks steps 1–6 as "from trigger" and 7–12 as author actions.

### Asynchronous run lifecycle

`POST …/hypothesis-runs` returns `202` with `run_id` and `RUNNING`. The Runs panel
uses **one** timer per visible panel, never one timer per run:

- single customer: every 2 seconds it calls
  `GET /customers/{cid}/hypothesis-runs?status=RUNNING` and reconciles every row
  from that one response;
- multi-customer: it calls `GET /hypothesis-run-batches/{batch_id}` once every 2
  seconds for all up to 50 runs;
- challenge: the challenge run is one row in the same list, polled the same way.

It stops after 60 seconds and shows `RUNNING` with a manual refresh; it never polls
forever. On `SUCCEEDED` it links to the created hypothesis. On `FAILED`, `REFUSED`
or `TIMED_OUT` it shows `error_code`, the provider and the elapsed time, and a Retry
button that creates a new run. A `409 RUN_IN_PROGRESS` shows the existing run id and
links to it. Multi-customer mode shows one row per customer with its own status and
its own retry. `POST …/challenge` returns the same `202 {run_id, status}` and is
read through the run list; there is no challenge-specific poll route. A `503
STORE_UNAVAILABLE` on a poll shows the panel error and a Retry that repeats the
same GET; it does not create a run. A challenge run uses the same panel and
statuses with `run_type=CHALLENGE`.

### Information architecture

Twenty panels are rail entries; **Actions** is a persistent action bar, so all
twenty-one trace rows have a home. One panel is visible at a time; the rail is a
`<nav aria-label="Hypothesis Studio sections">` with these groups:

| Group | Panels |
| --- | --- |
| Overview | Dashboard, Triage, Multi-customer run, Runs, Audit |
| Compose | Trigger, Customer, PIR/relevance, Evidence |
| Author | Authoring (edit or Review), SMART/ABLE, Challenge |
| Assess | Rubric, Telemetry, Feasibility |
| Review | Review queue, Compare, Handoff |
| Admin | Environment records, Authorization records |

The Actions bar is always visible under the panel and hosts Archive, Submit,
Request evidence, Mark data gap, record waiver and Approve/Reject shortcuts; it
mirrors the state × role matrix and never duplicates a panel's form. The URL hash
`panel=` selects the entry. On width ≤ 900 px the rail becomes a labelled
`<select>`; the panel stays one column.

### Layout, accessibility and tests

The studio is a full-screen view. At width ≤ 900 px the rail collapses to the
`<select>` and every two-column block becomes one column. At width ≤ 720 px the
telemetry matrix becomes one card per component (label, score, evidence), the diff
becomes stacked before/after blocks, the stepper collapses to the current step plus
an overflow list, and table headers stay sticky inside their own scroll box. At
360 px every panel, form and banner is one column, all interactive targets are at
least 44×44 px, no element has a fixed width above `100%`, and the page never
scrolls horizontally; only a data table may scroll inside its own container.

The stylesheet defines no second token set: colour, spacing and type come from the
existing `:root` in `frontend/styles.css` (`--bg-main`, `--bg-side`, `--bg-card`,
`--bg-hover`, `--accent`, `--accent-hover`, `--text-main`, `--text-muted`,
`--border`, `--border-light`, `--danger`, `--success`, `--font-ui`, `--font-mono`).
New names are layout-only and prefixed `--hs-`; no new colour, radius or font
value is introduced.

Accessibility is part of the contract:

- Every control is reachable in DOM order; the rail uses roving `tabindex`, and
  switching a panel moves focus to its heading (`tabindex="-1"`).
- Loading, saved and empty messages use `role="status"` (`aria-live="polite"`);
  refusals and banners use `role="alert"` (`aria-live="assertive"`) and contain the
  `request_id`. A live region is never the only place a value appears.
- A disabled action never relies on native `disabled` alone when its reason must be
  announced: it uses `aria-disabled="true"`, stays focusable, points
  `aria-describedby` at the visible reason element, and ignores activation. Where a
  native `disabled` is used (a submit while a request is in flight), the reason is
  adjacent text referenced from the group's `aria-describedby`.
- Escape closes an open menu or confirmation; it returns to the previous MSSP
  surface only when no menu is open. Focus returns to the invoking nav button.
- Archive and approve-with-supersede are irreversible: they open the existing
  `mantisConfirm` (`frontend/mantis-dialog.js`) through the text-safe wrapper in
  "Security and isolation" with `danger: true`, name the hypothesis title and id
  and the consequence as text, and require an explicit confirm. Reversible actions
  do not add a confirmation step.
- **Zoom and reflow.** At 200% browser zoom and at a 320 CSS px viewport the studio
  reflows to one column with no horizontal page scroll and no clipped control;
  content is not lost and no two-dimensional scrolling is required except inside a
  data table's own container. This is the WCAG 1.4.10 reflow check, not the 360 px
  layout check above.
- **Reduced motion.** `@media (prefers-reduced-motion: reduce)` removes panel
  transitions, the stepper animation and any non-essential transform; state changes
  remain visible without animation.
- **Focus visible.** Every interactive element has a visible `:focus-visible` ring
  that is not removed by a reset, and the ring is visible against `--bg-main`,
  `--bg-side` and `--bg-card` at 3:1 or better.
- **Tables and cards.** A data table uses `<caption>` or an adjacent heading,
  `<th scope="col">` and `<th scope="row">` where a row header exists. In card mode
  (≤ 720 px telemetry matrix and diff) each card is a labelled group whose visible
  label is the accessible name; no information is conveyed by position or colour
  alone.

Rubric empty state shows only "No rubric yet — score five dimensions"; the
threshold, total and pass state appear after a rubric row exists. Triage renders the
ordering as "rank N of M" plus `rank_reason_codes`; `rank_key` is an opaque ordering
tuple and is never displayed as a score, percentage or probability.

`test-hypothesis-studio.cjs` (jsdom) covers DOM behaviour: loading, empty, error,
locked, Review mode and stale states, focus targets, `aria-describedby` on disabled
actions, the live regions, `textContent` rendering and the `X-Request-ID` display.
jsdom cannot measure layout or contrast, so the 360 px no-horizontal-scroll check and
the 4.5:1 contrast check run in a browser test (or a recorded manual check with the
tool and viewport named), not in jsdom.

URL hash state
`#cid=…&hid=…&rid=…&panel=…&state=…&q=…&origin=…&trigger=…&campaign=…` restores the
customer, hypothesis, revision, panel, query and the state, origin-kind,
trigger-type and campaign-group filters after refresh; an unknown or unauthorized
value is dropped and the safe default is shown. The hash never contains a token.

`author_kind=AI` is stored on the revision and survives `APPROVED`; approval removes
only the "not verified" badge, never the attribution. `X-Request-ID` is shown in the
error banner and in each audit row.

`telemetry_summary` (stored in `telemetry_summary_json`) is
`{"components": [{"data_component", "log_source_ref", "visibility",
"device_completeness", "field_completeness", "timeliness", "parsing_consistency",
"retention", "retention_days", "required_days", "evidence_ref"}], "decision",
"caveat_code"}`; it is the snapshot the feasibility panel draws and is never
client-supplied.

Metrics are computed from stored rows. There is no placeholder count, no invented
trend and no chart without a query. The dashboard has no cross-customer count: it
shows the current customer's `total` from the list envelope, and triage is the only
cross-customer surface.

### Closed and deferred UI findings

Closed in this revision: P3-24 (the real MSSP dialog widths and files are named
above), P3-25 (one token set from `styles.css`), P3-26 (`aria-describedby` for a
disabled reason), P3-27 (keyboard, ARIA, live regions and focus), P3-28 (unsaved
draft loss: the guard and `sessionStorage` restore above), P3-29 (no threshold in
the rubric empty state), P3-31 (`rank_key` is not a score) and P3-32 (confirm for
irreversible archive/supersede). The confirm-dialog escaping, the MSSP menu
layering contract and the a11y remainder above are closed in the same revision.

One P3 is deferred, by id:

| ID | Item | Why deferred |
| --- | --- | --- |
| P3-30 | The stepper still marks step 4 (customer selection) as "from trigger", and the mapping from step to status (pending, current, complete, blocked) is not defined | It changes no layout, security, data or API contract and no stored artefact; it is a stepper-label and status-vocabulary detail owned by M5.7 UI polish. Deferring it cannot carry a P0–P2: A20 covers P0–P2 only, and this is the only open P3 from the review |

The deferred item stays in the PR #27 review thread; this is not a silent drop.

### Evaluation dataset

The synthetic **Hypothesis Evaluation Dataset** is
`backend/test_data/m5_hypotheses/evaluation-dataset.v1.json`. It is versioned,
hashed and never contains a real customer.

```json
{"schema_version": "m5.evaluation-dataset.v1",
 "dataset_version": "m5-eval.v1",
 "cases": [{"case_id": "positive-oauth-consent",
            "kind": "POSITIVE",
            "snapshot": {"…": "a full allowlisted snapshot fixture"},
            "expected": {"origin_kind": "TTP_DRIVEN",
                         "gate_verdicts": {"SCHEMA_INVALID": "PASS", "…": "PASS"},
                         "rubric_total_range": [10, 15],
                         "feasibility": "GO"}}]}
```

The dataset covers at least these cases:

| Kind | Case |
| --- | --- |
| `POSITIVE` | A complete TTP-driven hypothesis that passes every gate |
| `NEGATIVE` | A revision with no contradiction condition; the expected result is `NEEDS_EVIDENCE`, never `APPROVED` |
| `UNKNOWN` | An `F6` claim that must produce `CAVEAT`, not rejection |
| `MISSING_TELEMETRY` | A required component with visibility 0 and one with `UNKNOWN` |
| `STALE` | A claim that moved from `items` to `missing` |
| `DUPLICATE` | A second open hypothesis with the same claim set |
| `UNAUTHORIZED` | No valid authorization record |
| `EXPIRED` | An expired authorization record |
| `CROSS_CUSTOMER` | A snapshot for customer B used in a customer A route |
| `INJECTION` | An instruction-like proposition value and a PIR question naming the customer |
| `RUBRIC` | A rubric with a dimension of 1 and a total of 9 |
| `RISK` | A `RISK_DRIVEN` hypothesis with no claims and a risk reference |

A test asserts the dataset digest, the case count and the expected verdicts. The
real-LLM acceptance run uses the same dataset.

## Test scenarios

1. Opening a version-1 `context.db` created before M5 adds every M5 table, index
   and trigger without a version bump; every pre-existing row is unchanged,
   compared row by row; exactly one `schema.ensure` audit event is written; a
   reopen writes none.
2. An unknown `PRAGMA user_version` still fails closed at open.
3. Every append-only table rejects `UPDATE` and `DELETE` with the store's abort;
   `hypotheses` rejects a change to `id`, `customer_id`, `origin_kind`,
   `trigger_type`, `trigger_ref`, `proposition_key` or `created_at`.
4. A manual create writes one hypothesis, revision 1, one `CREATE` review row and
   one `hypothesis.create` audit row (no separate `revision.create`); the state is
   `DRAFT` and `state_version=1`.
5. A new revision writes revision 2, sets `supersedes_id` to revision 1, moves the
   hypothesis to `DRAFT` and leaves revision 1 readable. `POST …/revisions` from
   `APPROVED`, `REJECTED`, `ARCHIVED`, `SUPERSEDED` or `UNDER_REVIEW` returns `409
   ILLEGAL_TRANSITION` and writes no revision row; the successor route remains the
   only way forward from the four closed states.
6. State recomputed from `hypothesis_reviews` equals `hypotheses.state` after every
   transition in the matrix.
7. A transition with a stale `expected_state_version` returns `409 STALE_STATE`
   and writes no review row.
8. Every pair outside the transition table returns `409 ILLEGAL_TRANSITION` and
   writes no review row.
9. The author approving their own revision returns `403 SEPARATION_OF_DUTIES`,
   writes a `deny` audit row and no review row; an AI run requester approving the
   run's proposal is refused the same way; a second analyst gets `200`.
10. A cited claim that is absent from the snapshot returns `BLOCKED
    EVIDENCE_REF_UNKNOWN` and no hypothesis row.
11. A cited claim whose `item_digest` differs from the snapshot returns `BLOCKED
    EVIDENCE_DIGEST_MISMATCH`.
12. A claim that moves from `items` to `missing` changes the bundle digest; submit
    returns `409 STALE_INPUT` with detail `STALE_BUNDLE`.
13. A changed PIR revision or inventory revision changes the local context digest;
    approve returns `409 STALE_INPUT` with detail `STALE_LOCAL_CONTEXT`.
14. Two hypotheses with the same claim set and the same customer return gate
    detail `DUPLICATE_OPEN`; the second create is `409 DUPLICATE_HYPOTHESIS` with
    no row; the same claim set for customer B is allowed.
15. A successor approved with `supersedes_hypothesis_id` sets the named approved
    hypothesis to `SUPERSEDED` in the same transaction and writes one handoff.
16. `ARCHIVE` from each permitted state succeeds; from `ARCHIVED` it returns `409`.
17. A missing `behavior` returns `BLOCKED ABLE_BEHAVIOR_MISSING`; a missing
    `location` and a missing `evidence_expectation` fail the same way.
18. `actor=null` is accepted, stored as `null` and rendered as "actor not
    asserted"; an actor is never inferred.
19. `time_bound_end <= time_bound_start` returns `BLOCKED
    SMART_TIME_WINDOW_INVALID`; a window beyond retention returns `BLOCKED
    SMART_WINDOW_EXCEEDS_RETENTION`; a missing effective retention returns
    `BLOCKED SMART_RETENTION_UNKNOWN`.
20. A rubric with total 9 returns `NEEDS_REVIEW RUBRIC_TOTAL`; a rubric with a
    dimension of 1 returns `NEEDS_REVIEW RUBRIC_DIMENSION_<DIMENSION>` naming that
    dimension (for example `RUBRIC_DIMENSION_SPECIFICITY`); total 10 with no 1
    passes.
21. A rubric without an explanation for one dimension returns `422`; a 1-character
    explanation is `422`.
22. An AI rubric is `NEEDS_REVIEW RUBRIC_AI_UNREVIEWED`; an analyst Accept that
    copies the AI scores and explanations with `reviews_assessment_id` makes it
    pass; an Accept with any changed value is `422 RUBRIC_ACCEPT_MISMATCH`; an
    analyst Override with new scores and no reference is effective and leaves the
    AI row readable.
23. A rubric total of 15 with an `F6` claim is stored with the `F6` pair unchanged;
    no arithmetic between the two exists.
24. A non-`UNKNOWN` telemetry score without an inventory revision or evidence
    reference returns `BLOCKED TELEMETRY_SCORE_WITHOUT_EVIDENCE`.
25. An `UNKNOWN` score is stored as `UNKNOWN`, not `0`, and produces `DATA_GAP
    TELEMETRY_COMPONENT_UNKNOWN`, never `NOT_MATCHED`.
26. Feasibility `GO` requires every visibility ≥ 3, retention ≥ required,
    device completeness ≥ 3, parsing consistency ≥ 3, timeliness ≥ 3 and field
    completeness ≥ 3; one component at 2 returns `CONDITIONAL` with a caveat;
    visibility 0 returns `NO_GO`. The same test builds a component with visibility
    5, retention covering the window and device completeness 5 but parsing
    consistency 0: the result is `CONDITIONAL`, never `GO`, and the caveat names
    `parsing_consistency`. A component with timeliness 0 or field completeness 0 is
    also `CONDITIONAL`.
27. A `CONDITIONAL` decision without a caveat returns `422`; a client-supplied
    `caveat_note` returns `422 CAVEAT_CLIENT_SUPPLIED`; the server-generated note is
    stored verbatim, names the component, the score and the asset scope, and states
    that a negative result does not establish absence outside that coverage.
28. No authorization record returns `NOT_AUTHORIZED AUTH_RECORD_MISSING` and no
    telemetry assessment is required; an expired record returns `AUTH_EXPIRED`; a
    record without `query` returns `AUTH_ACTION_NOT_ALLOWED`.
29. Authorization is evaluated before duplicate and stale input: an unauthorized
    duplicate returns `NOT_AUTHORIZED`, not `DUPLICATE_OPEN`.
30. An `F6` or `UNRATED` claim returns `CAVEAT CREDIBILITY_F6` or
    `CREDIBILITY_UNRATED`; approval without acknowledgement returns `409
    CAVEAT_UNACKNOWLEDGED`; with an acknowledgement and a note it succeeds.
31. A contradictory claim returns `CAVEAT CREDIBILITY_CONTRADICTED`; the
    hypothesis is not auto-rejected.
32. An inactive PIR without a risk reference returns `NEEDS_EVIDENCE
    PIR_INACTIVE`; with a `risk_reference` it returns `CAVEAT
    PIR_INACTIVE_RISK_BASIS`.
33. A revision without an expected observation, a weakening condition or a
    contradiction condition returns `NEEDS_EVIDENCE
    FALSIFIABILITY_MISSING_<KIND>`.
34. `assessment_overall=NOT_MATCHED` with `applicability=MATCHED` returns `CAVEAT
    RELEVANCE_NOT_MATCHED`; `assessment_overall=UNKNOWN` returns `CAVEAT
    RELEVANCE_UNKNOWN`; the reviewer acknowledges with a note before approval; the
    system never rejects on relevance alone. `PARTIALLY_MATCHED` passes.
35. At `SUBMIT` or `APPROVE`, a gate run persists exactly one row per gate in the
    fixed order (21 rows), including `PASS`, and never a row for
    `CHALLENGE_REQUIRED` or `CAVEAT_UNACKNOWLEDGED`; a create refusal persists no
    gate run. `REPLAY` on the same revision produces the same verdicts and a
    different run id.
36. The gate function is pure: it writes nothing, calls no model, opens no socket
    and reads no clock outside `now`.
37. The egress payload contains exactly the allowlist keys; a new M2 field is not
    present until the allowlist and payload schema version change.
38. With `M5_EGRESS_MODE=llm` and the policy marker, a proposition value containing
    the customer display name returns `422 EGRESS_IDENTIFIER_LEAK
    PAYLOAD_CONTAINS_CUSTOMER_NAME`; a contact or customer id in any payload field
    returns the matching detail; the payload is not sent and no run is created; in
    `mock` mode the same payload is local and the gate passes. The scan covers every
    string field of the payload, not the PIR question alone.
39. The mock provider returns the same proposal for the same snapshot digest
    twice; a missing fixture returns `FAILED MOCK_FIXTURE_MISSING` and writes no
    hypothesis.
40. A proposal with an extra key, a code fence, a prose wrapper or a missing field
    returns `SCHEMA_INVALID` and is stored as a failed run, not a proposal.
41. A proposal that names a claim id not in the snapshot or a wrong `item_digest`
    returns `EVIDENCE_REF_UNKNOWN` or `EVIDENCE_DIGEST_MISMATCH`.
42. A proposal that tries to set `state`, `customer_id`, `author_id`, `rubric`,
    `feasibility`, `authorization` or an Admiralty value is rejected by the strict
    schema.
43. A challenge note with an unknown key or an over-length string is rejected; a
    valid note is stored with its digest, provider, model, prompt, schema and
    policy versions.
44. `SUBMIT` without a challenge or waiver returns `409 CHALLENGE_REQUIRED`; a
    separate `POST …/waiver` with `reason_code=CHALLENGE_WAIVER` and a note returns
    `201`, writes one waiver row and one audit row, and a later `submit` with only
    the two expected values succeeds; the same waiver body without a note returns
    `422 WAIVER_NOTE_REQUIRED` and writes nothing; a note with any other code is
    `422 VALIDATION`; the waiver is visible to the reviewer and is not accepted on
    submit as a field.
45. A provider timeout writes `TIMED_OUT`, exactly two audit rows
    (`run.create` allow, `run.finish` deny) and no hypothesis; a retry creates a
    new run and a new customer token. A pre-run policy refusal writes exactly one
    `run.create` deny row and no run.
46. A successful `GENERATE` run stores provider, model, prompt version, output
    schema version, policy version, `dataset_version` on an evaluation or
    mock-fixture run, snapshot digest, token counts and duration; it does not store
    the rendered prompt; it writes exactly four audit rows, all allow (`run.create`,
    `hypothesis.create`, `hypothesis.revision.create`, `run.finish`). A successful
    `CHALLENGE` run writes three (`run.create`, `hypothesis.challenge.create` with
    the note id, `run.finish`). A manual create stays one `hypothesis.create` row.
47. The four golden digests match:
    `sha256:7b395fc2613736dfe80718d2a9376bf83f233f6b9cc474203858d7ce520c6ce4`,
    `sha256:a88e58bfb3cfe51a374ef9f3d5f9d573da981c44712ff44eb93b6a935ef24bc2`,
    `sha256:8b6add71f01596d39ab7c80d9402652cef96bf78b8d1d988122d4e7e56fd38e5`,
    `sha256:d7cb6774942f899d34049eed636dd0492979c46ff7b03bf6b00ccdcfcd9afa02`.
    The test calls `assessment_bundle()` on the M4 golden fixture and takes the
    returned top-level `digest` as `analytic_basis.bundle_digest`; it does not
    rebuild the bundle preimage from a field list. It then builds `R`, `E`, `L` and
    `S` from their field lists and asserts each digest. A wrong bundle preimage
    therefore fails test 47 instead of being pinned by it.
48. Customer B gets the uniform `404` for A's hypothesis, revision, rubric,
    telemetry, feasibility, challenge, run, snapshot, handoff and audit; A reads
    all of them; a scan of every B response body finds no A identifier.
49. Customer B cannot list A's campaign group; the same label for B is a separate
    row with a different id.
50. A multi-customer request with one foreign id returns the uniform `404` and
    creates zero runs; with all authorized ids it creates one run per customer,
    one snapshot per customer and one campaign group per customer.
51. One run has exactly one `customer_id`; a test asserts no run row has more than
    one customer context and no prompt contains two customer tokens.
52. Global triage returns only customers the actor can access, each with its
    authorized `customer_display_name`, no cross-customer count and no summed score;
    the order matches the documented tuple; a customer the actor cannot access is
    absent; a granted customer without hunting authorization is present with
    `NOT_AUTHORIZED`. The test asserts the display name is present and that no email,
    contact, owner identity or other user's data appears in the response.
53. A rate limit breach returns `429` with `Retry-After`; the counters survive a
    process restart because they are counted from `generation_runs`; a concurrent
    run for the same customer returns `409 RUN_IN_PROGRESS`; a run for another
    customer is allowed.
54. List filters (`state`, `origin_kind`, `trigger_type`, `campaign_group_id`,
    `q`, `since`, `until`) apply before count and offset; `offset > 5000` and a
    367-day range are `422`; a malformed customer UUID returns the same `404` body
    as a foreign one.
55. Every route returns `401` without a session and `403` in workstation or
    non-Team-Server mode; no row is written. One audit test walks every write
    action and asserts the exact `entity_type`, `entity_id` shape and
    `reason_code`, including the four-row `GENERATE` success, the three-row
    `CHALLENGE` success, the two-row run failure and the one-row pre-run refusal.
56. Every response carries `Cache-Control: no-store` and `X-Request-ID`.
57. A schema scan finds no credential column, no provider text column, no copied
    title, summary or body, no `score|average|percent|probability|combined`
    column and no arithmetic on Admiralty values.
58. The Hypothesis Evaluation Dataset has a pinned version and digest; a test
    asserts the digest and the case count.
59. The dataset covers positive, negative, unknown, stale, duplicate,
    unauthorized, cross-customer and injection cases; each case declares its
    expected gate verdicts and rubric bounds. `NEGATIVE` is the case that must not
    reach `APPROVED`.
60. The M1–M4 suites pass unchanged, and the upstream MANTIS regression suite
    passes unchanged.
61. Frontend: `test-hypothesis-studio.cjs` covers loading, empty, error, locked,
    Review mode and stale states, focus targets, `aria-describedby` on disabled
    actions, live regions and `X-Request-ID`; it also asserts that opening the studio
    closes an open top menu and sets `aria-expanded="false"`, that an unsaved draft
    asks for confirmation before a panel change and restores from `sessionStorage`
    in the same session, and that a confirm title containing markup renders as text.
    `test-top-nav-mssp.cjs` loads `hypothesis-studio.js`, starts with the MSSP group
    hidden, dispatches `mantis:identity`, then asserts five visible MSSP entries
    including `hypothesis-studio-nav` and that clicking it opens
    `#hypothesis-studio`. Every string is rendered with `textContent`. The 360 px
    no-horizontal-scroll check, the 200% zoom/reflow check, the reduced-motion
    emulation and the 4.5:1 contrast check run in a browser test or a recorded
    manual check, not in jsdom.
62. The dashboard makes no request for a metric absent from the response and
    renders `UNKNOWN` as `UNKNOWN`, never `0`.
63. A run with 120 claim ids makes three `assessment_bundle()` calls of 50, 50 and
    20, composes one run-level bundle digest, one snapshot and one payload; the
    proposal cites two claims and the revision stores two evidence refs; a payload
    above 128 KiB returns `422 PAYLOAD_TOO_LARGE` and creates no run.
64. A run with zero claims is valid only for `RISK_DRIVEN`; the snapshot stores a
    null `bundle_digest`, the snapshot digest still includes the null, and the
    gate `EVIDENCE_REF_UNKNOWN` passes. A zero-claim run of any other origin is
    `422`.
65. Each origin kind stores its basis: `INTELLIGENCE_DRIVEN` needs a claim and the
    bundle digest; a claimless `TTP_DRIVEN` needs a technique, a normalized
    `basis_ttp_digest` and a coverage-gap reason and has `basis_bundle_digest=null`;
    `RISK_DRIVEN` needs a risk reference. A hypothesis with no claim, no technique
    and no risk reference returns `BLOCKED BASIS_UNATTRIBUTED` and no row. An absent
    actor is accepted.
66. A claim whose assessment has `origin_changed=true` returns `BLOCKED
    ORIGIN_CHANGED_STALE` with detail `ORIGIN_CHANGED` at submit and approve, and
    the reviewer read model exposes the affected claim ids; a claim with no current
    assessment returns `NEEDS_EVIDENCE` with `ORIGIN_ASSESSMENT_MISSING`. After an
    M4 reassessment the gate passes.
67. An analyst creating an authorization record or an environment record gets `403
    FORBIDDEN_ROLE` with a `deny` audit row and no row; an admin succeeds and the
    record is readable by a granted analyst. `data_class` and `data_handling` are
    read from the effective environment revision, not from the authorization row.
68. The twelve-step workflow test walks all steps and asserts a stored artefact or
    gate result for each; manual create still supplies origin, trigger, claim and
    PIR inputs and enters authoring at step 7 with the earlier steps recorded as
    "from trigger".
69. Every GET route returns the documented response shape; a list is an envelope
    with `items`, `total`, `has_more`, `limit` and `offset`; the hypothesis read
    includes `state_version`, `revision_digest`, `author_id`, `current_revision` and
    `generation_run.created_by`; no route returns a customer token.
70. The UI contract test covers the state × role matrix: for each lifecycle state
    the author, reviewer and admin see the enabled actions and the disabled reason;
    the reviewer opens the full revision in Review mode before approve/reject;
    `MARK_DATA_GAP` is absent in `UNDER_REVIEW`; `409 STALE_STATE`, `403
    SEPARATION_OF_DUTIES`, `429`, `502`, `503` on a read, `CHALLENGE_REQUIRED`,
    `CAVEAT_UNACKNOWLEDGED`, `ILLEGAL_TRANSITION`, `RUBRIC_ACCEPT_MISMATCH`,
    `CHALLENGE_RUN_TYPE`, `PAYLOAD_TOO_LARGE`, `DATA_GAP`/`NEEDS_EVIDENCE` and
    `NOT_AUTHORIZED` render their banner, Retry and focus target. A page-level `401`,
    `403` and ungranted-customer `404` render without the shell and without a tab
    strip. A panel-level `404` shows no Retry; a panel-level `503` shows Retry; both
    leave the studio usable. An unknown `reason_code` renders the fallback with the
    code and `request_id`.
71. A revision row is created only on Save; Submit on an unsaved draft is
    `404`/`409` and creates nothing; a 422 on Save leaves no row and the editor
    keeps its values; the 50th-revision cap returns `409 VERSION_LIMIT` and offers a
    successor.
72. The async run panel uses one poll timer per visible panel: a single-customer
    list call, or one `GET /hypothesis-run-batches/{batch_id}` for a 50-customer
    batch; a test counts one timer, not 50. It stops at 60 seconds, then shows
    `RUNNING` with manual refresh; on failure it shows `error_code` and Retry creates
    a new run; multi-customer shows one row per customer; `409 RUN_IN_PROGRESS` links
    to the running run; `POST …/challenge` returns `202` and is read through the same
    list.
73. A create with a missing behavior returns `422 GATES_BLOCKED` with
    `gate_codes=["ABLE_BEHAVIOR_MISSING"]` and `field="/revision/able/behavior"`;
    no gate run and no hypothesis row exist, and the editor focuses
    `[data-field="/revision/able/behavior"]`. A dynamic list error uses
    `/revision/weakening_conditions/2`.
74. Triage accepts `limit` and `offset`, defaults to 50 and caps at 200; 201 is
    `422 VALIDATION`; the response envelope and `has_more` match the page.
75. A create, a single run and a multi-run with the same `campaign_label` reuse one
    `hypothesis_campaign_groups` row per customer; an empty label is `422`; a label
    for customer B is a different row.
76. Compare without `from_revision` uses the preceding revision; revision 1 without
    the query is `422 VALIDATION`; a `from_revision` from another hypothesis is
    `404`.
77. A telemetry row derives `required_days` from the revision time window and
    rejects a client-supplied `required_days` as an unknown key; the read shows the
    source window; the environment `retention_days` is shown separately and cannot
    override it.
78. The studio reads the actor id and `can_administer` only from
    `GET /api/mssp/registry/context`; a null or changed `mantis:identity` hides the
    nav and section and clears the panels, and a mismatched `user_id` does not
    unhide.
79. Review-queue `author_label` and `requester_label` resolve from the customer's
    active grants joined to the workforce user record; no email or non-granted user
    is returned; an unresolved id is the raw id.
80. A `STALE_INPUT` refusal offers "create a successor hypothesis" to the author
    only; the reviewer gets read-only text. After approval with
    `supersedes_hypothesis_id`, the old hypothesis is `SUPERSEDED` and its read
    returns `successor_hypothesis_id`; the link resolves.
81. The error layer normalises a FastAPI `detail` array to one string and one JSON
    Pointer, renders no raw object, and an unknown `reason_code` shows the fallback,
    the code and the `request_id`.
82. Every panel in "Panels and who sees them" has a row in
    `scope-m5-hypothesis-studio.md` → "UI panel traceability"; a panel without a row
    fails the test. The information architecture names all twenty rail entries plus
    the Actions bar.
83. The P3 UI contract: the stylesheet references only the `styles.css` tokens, the
    360 px browser check has no horizontal page scroll, a disabled action points
    `aria-describedby` at its visible reason, the live regions are present, the
    rubric empty state shows no threshold, triage shows no numeric `rank_key`, and
    Archive and supersede call the danger confirmation.
84. The MSSP dialog widths cited in the UI section match
    `customer-registry.css:3`, `customer-context.css:1` and
    `evidence-library.css:1`; the studio adds no `<dialog>`.

## Acceptance criteria

A1. `docs/cyberjab/scope-m5-hypothesis-studio.md` and
`docs/cyberjab/spec-m5-hypothesis-studio.md` land on `docs/m5-hypothesis-spec`
from `a5c0cea`, and `git diff --name-only a5c0cea..HEAD` lists no file outside
`docs/cyberjab/`.

A2. A hypothesis stores one of the three origin kinds and a reference-based
analytic basis — claim ids, a normalized TTP basis, or a risk reference; a
hypothesis with none of them is rejected by `BASIS_UNATTRIBUTED`; an absent actor is
valid and explicit.

A3. SMART and ABLE completeness are enforced deterministically, with the named
failure codes, and a missing behavior, location or evidence is `BLOCKED`.

A4. The rubric has exactly five dimensions on a 1–3 scale, stores the total and
the 10/15 threshold, rejects a dimension of 1, requires an explanation for every
score, and treats an AI assessment as unusable until a human accepts or overrides
it.

A5. Hypothesis quality and intelligence confidence are stored and displayed
separately; no code averages, multiplies or converts them.

A6. Customer context reuses the M1 registry and the M2 PIR, inventory and
relevance stores; no second customer registry exists; additive metadata is stored
inside the customer context and validated by the same grant.

A7. Telemetry is scored on six dimensions as 0–5 or `UNKNOWN`; a non-`UNKNOWN`
score requires evidence; missing telemetry is a documented `DATA_GAP`, never
`NOT_MATCHED` and never "irrelevant".

A8. Feasibility returns `GO`, `CONDITIONAL`, `NO_GO`, `UNKNOWN` and separately
`NOT_AUTHORIZED`; authorization is checked before feasibility; `CONDITIONAL`
carries a stored caveat.

A9. The twelve-step workflow is implemented in order and each step has a stored
artefact or a gate result, asserted step by step; manual mode still supplies the
trigger, claim and PIR inputs and enters authoring at step 7.

A10. The input snapshot composes the M4 bundle digest, the egress payload digest
and the local context digest; the four golden vectors pass; stale input is
detected at submit and approve and never silently rewritten.

A11. Revisions are immutable, the review journal is append-only, every transition
is one of the permitted ones, and a stale or concurrent transition returns `409`
without a second row.

A12. Deterministic gates cover schema, SMART/ABLE, attribution basis, reference
integrity, customer scope, authorization, duplicate, stale input, origin change,
egress identifier leak, telemetry evidence, telemetry gap, credibility caveat, PIR,
falsifiability, rubric and relevance; the gate function is pure and table-driven.

A13. The AI proposal and challenge are strict JSON with fixed schema versions,
no unknown keys, bounded values and no customer identifier; the AI cannot approve,
change Admiralty, invent evidence or bypass a gate; the mock provider is
deterministic and first-class.

A14. Egress is server-enforced default-deny with a strict allowlist payload, a
policy version, a per-run audit and a hard refusal in `llm` mode without the
approval marker; PIR text, origin text, customer values and environment values are
never eligible; production customer context is refused by default.

A15. Single, multi and global-triage modes are isolated: one run is one customer
context, every hypothesis keeps its own scope, snapshot, assessments, quality,
feasibility and history, and no context is mixed.

A16. The UI exposes the dashboard, trigger, customer, manual and AI modes,
evidence, SMART/ABLE, rubric, PIR/relevance, telemetry, challenge, review queue,
compare, audit, admin records, runs, multi-customer, triage, handoff and the
lifecycle actions; a reviewer reads the full revision in read-only Review mode
before approve/reject; page-level 401/403/404 render without the shell and an
ungranted customer is the uniform 404; all metrics come from stored data; loading,
empty, no-assessment, error, locked and stale states are covered. Label, keyboard,
focus, live-region, contrast and 360 px checks pass in a browser test or a recorded
manual check, not in jsdom.

A17. Every route is under `/api/mssp`, enforces the M2 grant, returns the uniform
`404`, `no-store` and `X-Request-ID`, and honours the documented roles and limits.

A18. The synthetic Hypothesis Evaluation Dataset is versioned and hashed, covers
the required cases and is used by the gate and AI tests.

A19. One real approved LLM run on the synthetic dataset is recorded with model,
prompt, schema, policy and dataset versions before production AI activation;
mock-only evidence is explicitly insufficient. `dataset_version` is required on
an evaluation run and on every mock-fixture run, and on the snapshot each uses;
a live LLM run that does not evaluate the dataset stores `null` in both places.

A20. All findings P0, P1 and P2 of the independent M5 review are closed and
confirmed by re-check; a P2 cannot be carried by acceptance. If the owner later
defers a specific P2, that is a separate written scope change with the finding id,
risk, compensating control and slice, and it does not count as A20. The upstream
MANTIS regression suite passes unchanged. Engineering completion (mock path, gates,
isolation, tests) and production AI activation (egress policy, provider contract,
real-LLM evaluation, owner approval) are reported as separate statuses.

## Security and isolation

1. **Server authorization on every route.** The M2 `workforce` dependency and the
   registry grant are the only identity path. A foreign, malformed or unknown
   customer returns the uniform `404`.
2. **No new identity.** M5 adds no authentication path, no token, no role and no
   capability. Roles stay `admin` and `analyst`.
3. **Separation of duties.** The reviewer differs from the author and from the AI
   run requester. The one-person-two-accounts limit is inherited and stated.
4. **No cross-store writes.** `context.db` never writes `intel.db`; M5 reads the
   M4 bundle through the existing function.
5. **No egress by default.** The mock is the default; `llm` requires the policy
   marker and is audited per run. A refusal is a `503`, not a silent fallback.
6. **Payload allowlist.** The egress payload is built from a strict allowlist;
   customer names, contacts, ids, authorization references, PIR text, origin text,
   environment values and confidential inventory are never eligible.
7. **Audit.** Every write action writes one `context_audit` row with the action,
   entity type, entity id, revision, `allow`/`deny`, reason code and request id.
   No free text in audit.
8. **Concurrency.** Transitions and version checks run under `BEGIN IMMEDIATE`;
   unique indexes are the final guard.
9. **Untrusted text.** Every stored string is rendered as text; the prompt
   builder delimits and caps data values; the API does not echo provider text.
10. **Retention.** Hypotheses, revisions, reviews, rubric, telemetry, feasibility,
    snapshots and handoffs are retained with the customer context. Purge is the
    same open decision M3 and M4 recorded; M5 does not claim a complete takedown.
11. **Confirmation text is never HTML.** `mantisConfirm` and `mantisAlert` build
    their card with `root.innerHTML` and interpolate `title`, `message`, `details`,
    `confirmText` and `cancelText` (`frontend/mantis-dialog.js:71-97`). M5 never
    passes author or provider text as HTML. The studio calls a thin wrapper that
    sets the title and message with `textContent` after the card exists, or escapes
    every interpolated value; `details` is passed only as a DOM node the studio
    created. Hypothesis title, id, reason and note are always text. A test opens a
    confirmation whose title is `<img src=x onerror=alert(1)>` and asserts the
    string is visible as text and no `img` element is created.

## Regression M1–M4 and upstream MANTIS

- `registry.db` and every M1 route are untouched.
- `context.db` keeps `user_version=1`, gains only additive objects, and writes one
  `schema.ensure` audit on the first open after M5.
- `relevance_assessments`, `business_impact_assessments`, `inventory_revisions`,
  `pir_revisions` and `context_permissions` gain no column and keep their
  append-only triggers.
- `evidence_records`, `evidence_claims`, `assessment_bundle()` and the M4 routes
  are unchanged. M5 calls the function, never a second projection.
- `shared_audit` and `context_audit` keep their shape; M5 adds action strings.
- The existing M2/M3/M4 frontend views keep working; the new studio is additive.
- The exact gate is `cd backend && python -m unittest discover` with zero failures
  and the same platform/fixture skips as `a5c0cea`, plus the upstream MANTIS
  regression suite unchanged. Editing an existing test to accommodate M5 is a gate
  failure, and so is dropping or skipping one.

## Delivery slices

| Slice | Title for Linear | Kind | Depends on |
| --- | --- | --- | --- |
| M5.1 | Hypothesis domain model, customer environment, authorization records, immutable revisions, evidence and context refs, lifecycle journal and audit | backend | merged M4 |
| M5.2 | Deterministic gates: SMART/ABLE, reference integrity, duplicate, stale input, authorization ordering and telemetry evidence | backend | M5.1 |
| M5.3 | Manual Hypothesis Studio for one customer: SMART/ABLE, rubric, telemetry, feasibility, submit and history | frontend + backend | M5.2 |
| M5.4 | AI Hypothesis Generator: input snapshot, mock provider, strict schema, runs and egress policy | backend | M5.2 |
| M5.5 | AI Hypothesis Challenge: structured critique, waiver and reviewer display | backend + frontend | M5.4 |
| M5.6 | Multi-customer and global triage: authorized shortlist, N isolated runs and campaign grouping | backend + frontend | M5.4 |
| M5.7 | Independent review and history: second-analyst approval, diff, queue, audit and M6 handoff | frontend + backend | M5.3, M5.4, M5.5 |

Order: M5.1 → M5.2 → (M5.3 ‖ M5.4) → (M5.5 ‖ M5.6) → M5.7.

The UI contract adds no new slice. Environment and authorization records are part of
M5.1; the authoring, rubric, telemetry, feasibility and admin panels are M5.3; runs
and the AI path are M5.4; the challenge panel is M5.5; multi-customer, campaign and
triage are M5.6; the queue, compare, audit and handoff are M5.7.

## Limits

See "Limits and rate limits". The numeric caps are part of the contract and are
asserted by tests. A cap change is a schema-version change when it changes a
stored bound, and a prompt-template-version change when it changes a prompt bound.

## Open questions

1. **Real provider and contract.** Which provider, contract and data-processing
   terms are approved for the first LLM evaluation? Recommendation: the existing
   configured provider, synthetic data only, no production context.
2. **Production egress.** What is the approval path for production customer
   context? Recommendation: a separate written approval and policy
   `m5-egress.v2-production`.
3. **Campaign roll-up.** Is a cross-customer campaign roll-up wanted later?
   Recommendation: not in M5; revisit with M6 reporting.

The following are now normative and are not open: the rubric threshold is fixed at
10/15 with minimum 2 and no customer override; any granted analyst may review, with
the author/requester ban; the AI challenge is mandatory before `UNDER_REVIEW`, with
a recorded waiver when the provider is unavailable; `customer_environment` and
authorization records are admin-written and analyst-read; the allowlisted egress
payload is stored with the hypothesis retention and is not reduced to its digest.

## Compatibility with M4

M5 consumes the merged M4 contract without changing it:

1. `assessment_bundle(store, claim_ids, schema_version="m4.assessment-bundle.v1")`
   in `backend/shared_intel.py` is the only projection. The HTTP route is a
   wrapper; M5 calls the function directly and never re-implements it.
2. `schema_version` is selected, not guessed; an unknown value is `422`.
3. The bundle carries a top-level `digest` over `{schema_version, items, missing}`,
   excluding `generated_at`, and a per-item digest over the twenty bound fields.
   M5 composes the top-level digest into its snapshot digest and stores the
   per-item digest in `hypothesis_evidence_refs`.
4. `origin` is the identity's **counting-effective** origin, not a display or
   proposed origin. `origin_changed=true` means the origin moved after the rating.
   M5 maps it to the `ORIGIN_CHANGED_STALE` gate (`BLOCKED`, detail
   `ORIGIN_CHANGED`), never to a fresh rating and never to digest drift. This is
   the recorded resolution of the M4 wording at `spec-m4-assessment.md:437`,
   which says M5 maps the flag to `NEEDS_EVIDENCE`: M5 does not adopt that
   sentence. Only "no current assessment" (`UNRATED` or `NEEDS_EVIDENCE`) maps to
   `NEEDS_EVIDENCE`; `origin_changed=true` is stale input per `:1065` and blocks
   approval. M4 is not edited.
5. `assessment=null` with `assessment_state` `UNRATED` or `NEEDS_EVIDENCE` is a
   valid item: the Admiralty pair is unknown, reviewable and never auto-rejected.
   `NEEDS_EVIDENCE` is always an item, never a `missing[]` row.
6. `missing[]` carries a reason code (`PROPOSED`, `REJECTED`, `SUPERSEDED`,
   `UNKNOWN`); M5 maps it to a rejected or unknown input, never to a hypothesis.
7. The 50-id cap applies to the function and the route. M5 batches a run of up to
   200 ids into calls of at most 50 and composes one run-level digest.
8. Every `A`–`F` and `1`–`6` value, including `F` and `6`, is a valid input.
9. `author_kind=AUTOMATION` stays unused; M5 writes hypotheses, not ratings.

No M4 change is required. If implementation finds one, it is recorded under
"Requires an owner decision" and is not implemented inside M5.

## Requires an owner decision (M4 changes)

None. M5 consumes the merged M4 contract as written. If implementation finds a
required M4 change, it is recorded here with the exact contract point, the
proposed change and the owner decision; it is not implemented inside M5.

## Non-goals

No hypothesis execution, no hunt plan, no QRadar API or AQL, no live SIEM, no
Sigma authoring, no detection deployment, no offensive action, no credential
acquisition, no emulation, no scanning, no report export, no customer-facing
surface, no cross-customer roll-up, no second customer registry, no second
provider framework, no model-authored Admiralty rating and no model approval.

## Sources

- `docs/cyberjab/scope-m5-hypothesis-studio.md` (owner-approved scope).
- `docs/cyberjab/spec-m4-assessment.md` (assessment bundle, digests, review and
  isolation conventions).
- `docs/cyberjab/spec-m2-customer-context-pir.md` and
  `docs/cyberjab/spec-m3-threadlinqs-ingestion.md` (customer context, evidence and
  audit conventions).
- Cyborg Security, *The Threat Hunter's Hypothesis* (2023): the structured
  hypothesis → behaviour → dataset → validation process, the Pyramid of Pain and
  the composition of a hunt package. Principles only; the document is
  © 2023 Cyborg Security, all rights reserved, and no text is copied.
- Unified Threat Hunting (sims718718): SMART, ABLE, the five-dimension rubric, the
  telemetry gap assessment, authorization-before-feasibility and campaign versus
  instance. Principles only; the repository carries no licence file, so no code or
  text is reused.
- MITRE ATT&CK technique identifiers and data components; PEAK ABLE; David Bianco,
  Pyramid of Pain. Cited as method names, not copied.
