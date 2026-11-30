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
claim ids, the M4 assessment bundle digest, a PIR revision, an inventory revision,
a relevance assessment or a risk reference. Prose rationale never substitutes for
a reference.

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

**Authorization record** — a customer-scoped, versioned statement of hunting
authorization: status, rules-of-engagement reference, allowed actions, validity
window, data handling, escalation owner and data class. It is additive metadata
inside the existing customer context, not a second customer registry.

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
inputs. It is a gate failure that requires a new revision, never a silent rewrite.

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
- The registry remains the only customer registry. `authorization_records` is
  additive metadata keyed by the same customer id; it is not a customer record and
  carries no display name, contact or identity.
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

A non-additive change in a later slice requires `user_version = 2` and a
fail-closed open for an unknown version. M5 does not make such a change.

`authorization_records` cannot carry a SQLite foreign key to `registry.db`. The
customer id is validated by the existing `registry_open` grant on every write, in
the same `BEGIN IMMEDIATE` transaction as the insert.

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
| `basis_bundle_digest` | TEXT | NULL, `sha256:…`; required for `INTELLIGENCE_DRIVEN` and `TTP_DRIVEN` |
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
  revision.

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
| `telemetry_summary_json` | TEXT | NOT NULL |
| `decided_by` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

Check: `decision = 'CONDITIONAL'` requires `caveat_code` and `caveat_note`.
Append-only; the newest row by `created_at, id` is the effective decision.

#### `authorization_records`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL, 1–64 chars |
| `revision` | INTEGER | NOT NULL, ≥ 1 |
| `status` | TEXT | NOT NULL, `AUTHORIZED` / `NOT_AUTHORIZED` / `EXPIRED` / `PENDING` |
| `roe_reference` | TEXT | NOT NULL, 1–200 chars |
| `allowed_actions_json` | TEXT | NOT NULL, JSON array of action codes |
| `valid_from` | TEXT | NOT NULL, ISO date |
| `valid_until` | TEXT | NOT NULL, ISO date, ≥ `valid_from` |
| `data_handling_json` | TEXT | NOT NULL |
| `escalation_owner` | TEXT | NOT NULL, 1–200 chars |
| `data_class` | TEXT | NOT NULL, `SYNTHETIC` / `PRODUCTION` |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `supersedes_id` | TEXT | NULL, REFERENCES `authorization_records(id)` |

`UNIQUE(customer_id, revision)`. Append-only. `data_handling_json` has exactly these
keys: `egress_allowed` (boolean, default `false`), `allowed_fields` (array,
default empty), `residency` (string or null), `retention_note` (string or null).
An unknown key is `422`. The server intersects this record with the policy
allowlist; the record can narrow egress, never widen it.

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

#### `generation_runs`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK |
| `customer_id` | TEXT | NOT NULL |
| `mode` | TEXT | NOT NULL, `SINGLE` / `MULTI` |
| `campaign_group_id` | TEXT | NULL |
| `trigger_type` | TEXT | NOT NULL |
| `trigger_ref` | TEXT | NOT NULL, 1–200 chars |
| `provider_kind` | TEXT | NOT NULL, `MOCK` / `LLM` |
| `provider_id` | TEXT | NOT NULL |
| `model_id` | TEXT | NULL |
| `prompt_template_version` | TEXT | NOT NULL |
| `output_schema_version` | TEXT | NOT NULL |
| `policy_version` | TEXT | NOT NULL |
| `input_snapshot_id` | TEXT | NULL, REFERENCES `input_snapshots(id)` |
| `status` | TEXT | NOT NULL, `RUNNING` / `SUCCEEDED` / `FAILED` / `REFUSED` / `TIMED_OUT` |
| `error_code` | TEXT | NULL, 1–100 chars |
| `token_input` | INTEGER | NULL, ≥ 0 |
| `token_output` | INTEGER | NULL, ≥ 0 |
| `duration_ms` | INTEGER | NULL, ≥ 0 |
| `created_at` | TEXT | NOT NULL |
| `created_by` | TEXT | NOT NULL |
| `finished_at` | TEXT | NULL |

Check: `provider_kind = 'LLM'` requires `model_id`. Append-only. One row is one
customer context; `mode = 'MULTI'` still means one row per customer, written by the
multi-customer route.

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
| `created_at` | TEXT | NOT NULL |

Append-only. The payload is the allowlisted egress payload. In `llm` mode it
contains no customer name, contact or id; in `mock` mode it stays local and is
never sent. It is stored for reproducibility under the same retention as the
hypothesis; the open question records the alternative of storing only the digest.

A run may cite 1–200 claim ids. The service calls `assessment_bundle()` in
batches of at most 50 ids and composes one run-level `bundle_digest`: with one
batch it is the M4 bundle digest; with several it is
`sha256(canonical_json({"schema_version": "m5.bundle-batches.v1",
"batches": [batch_digest, …]}))` in request order. The hypothesis revision cites
at most 50 of those claims.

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
                    "bundle_digest": "sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f"},
 "scope": {"environment": "M365 tenant", "exclusions": ["Break-glass accounts"]}}
```

Expected digest:
`sha256:0b221e78e3fef802f8489ec62b536b8d63a78f3edbf5097b51966e2829d3b4d3`.
The test builds `R` from the field list, not from a copied blob, so a new bound
field without a re-hash fails the test.

Not bound on purpose: `author_id`, `author_kind`, `created_at`, `created_by`,
`generation_run_id`, `input_snapshot_id`, `supersedes_id`, `revision`. Provenance
is stored beside the digest, not inside it.

**Egress payload digest.** `egress_payload_digest = "sha256:" +
sha256(canonical_json(E))` over the allowlisted payload. The golden fixture:

```json
{"schema_version": "m5.egress-payload.v1",
 "policy_version": "m5-egress.v1",
 "customer_token": "run-7f3c2a",
 "claims": [{"claim_id": "11111111-1111-4111-8111-111111111111",
             "proposition": {"subject_type": "THREAT", "subject_value": "TL-2026-0001",
                             "predicate": "uses_technique", "object_type": "TECHNIQUE",
                             "object_value": "T1059"},
             "assessment": {"source_reliability": "B", "information_credibility": "3",
                            "analyst_confidence": "MODERATE", "assessment_state": "RATED"},
             "origin": {"origin_key": "provider:threadlinqs"},
             "proposition_independent_lines": 1,
             "claim_review_state": "ACCEPTED"}],
 "pir": {"revision": 2,
         "question": "Which identity techniques target our M365 tenant?", "priority": "P1"},
 "relevance": {"applicability": "MATCHED", "pir_alignment": "ALIGNED",
               "business_impact": "MATCHED", "assessment_overall": "MATCHED"},
 "customer_context": {"industry": "financial-services", "subindustry": "banking",
                      "geography": "EU", "technology_classes": ["microsoft-365"],
                      "environment_type": "cloud-native",
                      "siem": {"product": "qradar", "version": "7.5"},
                      "edr": {"product": "mde"}, "retention_days": 90}}
```

Expected digest:
`sha256:f72bb80afe5fe5af7506dc0523426f4e768d4fcbf8852e2583d5285d750f7534`.
The vector assumes the customer's data handling allows `pir.question` and the
customer context fields shown; a field the record does not allow is omitted and
changes the digest.

**Local context digest.** `local_context_digest = "sha256:" +
sha256(canonical_json(L))` over the references that never leave the perimeter:

```json
{"schema_version": "m5.local-context.v1",
 "bundle_digest": "sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f",
 "pir_revision_id": "55555555-5555-4555-8555-555555555555",
 "inventory_revision_id": "66666666-6666-4666-8666-666666666666",
 "authorization_record_id": "77777777-7777-4777-8777-777777777777",
 "relevance_assessment_id": "88888888-8888-4888-8888-888888888888"}
```

Expected digest:
`sha256:6513c694e6d4154dfe08e7a40e0eecc2ddf8a55de2370e778fea53eace5f93db`.

**Snapshot digest.** `snapshot_digest = "sha256:" + sha256(canonical_json(S))`:

```json
{"schema_version": "m5.input-snapshot.v1",
 "bundle_schema_version": "m4.assessment-bundle.v1",
 "bundle_digest": "sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f",
 "egress_payload_digest": "sha256:f72bb80afe5fe5af7506dc0523426f4e768d4fcbf8852e2583d5285d750f7534",
 "local_context_digest": "sha256:6513c694e6d4154dfe08e7a40e0eecc2ddf8a55de2370e778fea53eace5f93db"}
```

Expected digest:
`sha256:fc2ec47407d67350ec32f89ccb26368f595570f2970bce32c32d07492ccd2f94`.

**Stale detection.** At `SUBMIT` and `APPROVE`, the service recomputes the bundle
digest, the egress payload digest and the local context digest from current state.
Any difference from the stored `input_snapshots` row is `STALE_INPUT`. The service
never rewrites an approved revision; the author creates a new revision.

## Lifecycle

### States

| State | Meaning |
| --- | --- |
| `DRAFT` | Authoring. The revision may change only by creating a new revision. |
| `NEEDS_EVIDENCE` | The hypothesis is held for a named evidence gap or an inactive PIR without an alternative basis. |
| `DATA_GAP` | Required telemetry is missing, unevidenced or visibility 0. The gap is documented and visible. |
| `UNDER_REVIEW` | A different analyst is reviewing. |
| `APPROVED` | The revision passed every gate and an independent human approved it. Terminal until archived or superseded. |
| `REJECTED` | A reviewer rejected this hypothesis. Terminal for the row; a new hypothesis may be created. |
| `ARCHIVED` | Retained but not active. Terminal. |
| `SUPERSEDED` | Consolidated into a successor hypothesis. Terminal. |

`SUPERSEDED` applies to a hypothesis consolidated into another hypothesis, not to
a new revision of the same hypothesis. A new revision moves the current state to
`DRAFT`; the previous revision keeps its own review rows in history.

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
   or a recorded coverage-gap reason.
4. `RISK_DRIVEN` requires an active PIR revision, an inventory revision or a
   `risk_reference`, plus a rationale.
5. The basis is stored as references. A rationale is bounded text and is not a
   substitute for a reference.
6. An actor is never inferred. `able.actor = null` is valid and is displayed as
   "actor not asserted".

### SMART and ABLE

Deterministic completeness:

| Check | Failure code |
| --- | --- |
| `specific`, `measurable`, `achievable`, `relevant` present and non-blank | `SMART_FIELD_MISSING` |
| `time_bound_start` and `time_bound_end` present, `end > start` | `SMART_TIME_WINDOW_INVALID` |
| the window is inside the customer's retention | `SMART_WINDOW_EXCEEDS_RETENTION` |
| `behavior` present | `ABLE_BEHAVIOR_MISSING` |
| `location` present | `ABLE_LOCATION_MISSING` |
| `evidence_expectation` present | `ABLE_EVIDENCE_MISSING` |
| at least one ATT&CK technique for `INTELLIGENCE_DRIVEN` and `TTP_DRIVEN` | `SMART_ATTACK_MISSING` |
| at least one data component | `SMART_DATA_COMPONENT_MISSING` |
| the origin's minimum basis is present | `SMART_ORIGIN_BASIS_MISSING` |

The checks are presence and bounds, not semantic judging. Semantic weakness is the
rubric's job, and the rubric is a human decision.

### Rubric

1. Five scores, each 1–3, each with an explanation of 1–500 characters.
2. Default threshold 10/15, minimum dimension 2. Both values are stored per
   assessment.
3. An AI assessment is `assessor_kind=AI` and is labelled "AI assessment — not
   verified". It cannot satisfy the rubric gate until an analyst writes a row that
   references it (`reviews_assessment_id`) or overrides it with new scores.
4. The newest analyst rubric row is the effective one. An AI row never overwrites
   an analyst row.
5. The rubric never reads or writes an Admiralty value. A test asserts that the
   rubric module has no reference to `source_reliability` or
   `information_credibility`.

### Telemetry and feasibility

1. One row per required data component and log source.
2. Six scores, each `0`–`5` or `UNKNOWN`.
3. A non-`UNKNOWN` score requires `inventory_revision_id` and `evidence_ref`.
4. The feasibility function is pure:

```text
if no valid authorization record:                         NOT_AUTHORIZED
else if any required component has visibility = 0:        NO_GO
else if any required component has an UNKNOWN score:      UNKNOWN
else if all visibility >= 3 and retention >= required
        and device completeness >= 3:                     GO
else:                                                     CONDITIONAL
```

5. `CONDITIONAL` stores `caveat_code` and `caveat_note`. The note names the
   component, the score and the asset scope, and states that a negative result
   does not establish absence outside that coverage.
6. Missing telemetry produces `DATA_GAP`; it never produces `NOT_MATCHED` and is
   never described as "irrelevant".
7. `NOT_AUTHORIZED` is evaluated before telemetry. No telemetry assessment is
   required and no feasibility `GO` is possible.
8. Feasibility is computed deterministically at `SUBMIT` and `APPROVE` from the
   stored telemetry and authorization rows, and a new `feasibility_assessments`
   row is written. The `POST …/feasibility` route is an explicit recompute; it
   never accepts a client-supplied decision.

### Authorization

1. `authorization_records` is append-only and versioned. The newest row by
   `revision` is the effective one.
2. Only an admin may create a record. Any granted analyst may read it.
3. A record is valid when `status=AUTHORIZED`, `valid_from <= today <=
   valid_until`, and `allowed_actions_json` contains `query`. M5 performs reads
   only; an action outside the list is `AUTH_ACTION_NOT_ALLOWED`.
4. An expired record is `AUTH_EXPIRED`; an absent record is `AUTH_RECORD_MISSING`.
   Both produce `NOT_AUTHORIZED`.
5. `data_class` is `SYNTHETIC` or `PRODUCTION`. LLM egress is allowed for
   `SYNTHETIC` after the policy marker is present. `PRODUCTION` additionally
   requires `M5_EGRESS_PRODUCTION_APPROVED=true` and policy
   `m5-egress.v2-production`; otherwise the run is refused with
   `EGRESS_PRODUCTION_FORBIDDEN`.
6. `data_handling_json.egress_allowed=false` blocks LLM egress for that customer.
   The record narrows the policy; it never widens it.
7. `allowed_actions_json` accepts only `query`, `enrich`, `live-response`,
   `memory-capture` and `active-validation`. M5 requires `query`; the other codes
   are recorded for M6 and are never executed in M5.
8. `data_handling_json.allowed_fields` accepts only `pir.question`, `industry`,
   `subindustry`, `geography`, `technology_classes`, `environment_type`, `siem`,
   `edr` and `retention_days`. Any other value is `422`. Claims and relevance are
   always included; the list narrows only the optional customer context and the
   PIR question.

### Duplicate detection

The partial unique index is the guard. The gate returns `PROPOSITION_DUPLICATE`
with `DUPLICATE_OPEN` when another open hypothesis for the same customer has the
same `proposition_key`. A new hypothesis may name `supersedes_hypothesis_id`; on
approval, the successor is approved and the named hypothesis becomes `SUPERSEDED`
in the same transaction. A supersede target must be `APPROVED`, belong to the same
customer and be named by a reviewer.

### Stale input

At `SUBMIT` and `APPROVE`:

1. Recompute the M4 bundle digest for the stored claim ids.
2. Rebuild the egress payload and the local context.
3. Compare all three digests with `input_snapshots`.
4. Any difference is `STALE_INPUT` with a detail code naming the changed
   component (`BUNDLE`, `EGRESS_PAYLOAD`, `LOCAL_CONTEXT`).
5. The service never updates the stored snapshot or the approved revision. If the
   cited claim set is unchanged, the author creates a new revision; if the
   evidence changed, the author creates a new hypothesis that may supersede the
   old one.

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
4. `EVIDENCE_REF_UNKNOWN`
5. `EVIDENCE_DIGEST_MISMATCH`
6. `CUSTOMER_SCOPE_DENIED`
7. `AUTHORIZATION_MISSING`
8. `PROPOSITION_DUPLICATE`
9. `STALE_INPUT`
10. `EGRESS_IDENTIFIER_LEAK`
11. `TELEMETRY_UNEVIDENCED`
12. `TELEMETRY_MISSING`
13. `TELEMETRY_NO_GO`
14. `CREDIBILITY_UNKNOWN`
15. `PIR_NOT_ACTIVE`
16. `FALSIFIABILITY_INCOMPLETE`
17. `RUBRIC_BELOW_THRESHOLD`
18. `RUBRIC_UNREVIEWED_AI`
19. `RELEVANCE_NOT_MATCHED`

Authorization is always before duplicate, stale input and telemetry. The function
does not short-circuit: it returns every gate, so the UI shows the full picture.

The stage selects the gate set:

| Stage | Gates |
| --- | --- |
| `CREATE` | 1–10. Telemetry, credibility, PIR, falsifiability, rubric and relevance are not yet assessable. |
| `SUBMIT` | 1–19. Feasibility is computed and stored before the rubric and relevance gates. |
| `APPROVE` | 1–19, plus the acknowledgement of every `CAVEAT` and the resolution of every `NEEDS_REVIEW`. |

A creation gate failure returns `422` for `BLOCKED` and `409` for
`NOT_AUTHORIZED`, and writes no hypothesis row. A submit or approve gate failure
returns `409` and writes no transition row, but the gate run is persisted so the
author can see what to fix.

### Gate table

| Gate | PASS when | Non-PASS verdict and detail |
| --- | --- | --- |
| `SCHEMA_INVALID` | the body matches the strict schema, no unknown key, every cap respected | `BLOCKED`, detail `SCHEMA_<FIELD>` |
| `ABLE_INCOMPLETE` | behavior, location and evidence are present | `BLOCKED`, detail `ABLE_<FIELD>_MISSING` |
| `SMART_INCOMPLETE` | all five elements, a valid window, at least one data component, the origin's minimum basis, and at least one technique for `INTELLIGENCE_DRIVEN` and `TTP_DRIVEN` | `BLOCKED`, detail `SMART_<FIELD>` |
| `EVIDENCE_REF_UNKNOWN` | every claim, assessment, PIR and inventory reference exists in the snapshot | `BLOCKED`, detail `REF_<KIND>_UNKNOWN` |
| `EVIDENCE_DIGEST_MISMATCH` | every `item_digest` and the `basis_bundle_digest` match the snapshot | `BLOCKED`, detail `DIGEST_<KIND>_MISMATCH` |
| `CUSTOMER_SCOPE_DENIED` | the customer grant exists and every row's `customer_id` matches | `BLOCKED`, detail `CUSTOMER_NOT_GRANTED` or `CUSTOMER_MISMATCH` |
| `AUTHORIZATION_MISSING` | a valid authorization record covers `query` | `NOT_AUTHORIZED`, detail `AUTH_RECORD_MISSING`, `AUTH_EXPIRED`, `AUTH_ACTION_NOT_ALLOWED`, `AUTH_STATUS_NOT_AUTHORIZED` |
| `PROPOSITION_DUPLICATE` | no other open hypothesis has the same key | `BLOCKED`, detail `DUPLICATE_OPEN` |
| `STALE_INPUT` | all three recomputed digests match the snapshot | `BLOCKED`, detail `STALE_<COMPONENT>` |
| `EGRESS_IDENTIFIER_LEAK` | in `llm` mode, the egress payload contains no customer name, contact, customer id or authorization reference; `PASS` in `mock` mode | `BLOCKED`, detail `PAYLOAD_CONTAINS_<KIND>` |
| `TELEMETRY_UNEVIDENCED` | every non-`UNKNOWN` score has an inventory revision and an evidence reference | `BLOCKED`, detail `TELEMETRY_SCORE_WITHOUT_EVIDENCE` |
| `TELEMETRY_MISSING` | every required component has an assessment and no required score is `UNKNOWN` | `DATA_GAP`, detail `TELEMETRY_COMPONENT_MISSING` or `TELEMETRY_COMPONENT_UNKNOWN` |
| `TELEMETRY_NO_GO` | no required component has visibility `0` | `DATA_GAP`, detail `TELEMETRY_VISIBILITY_ZERO` |
| `CREDIBILITY_UNKNOWN` | every cited claim has a known pair and no contradiction flag | `CAVEAT`, detail `CREDIBILITY_F6`, `CREDIBILITY_UNRATED`, `CREDIBILITY_CONTRADICTED` |
| `PIR_NOT_ACTIVE` | the cited PIR revision is active, or a risk reference exists | `NEEDS_EVIDENCE` with detail `PIR_INACTIVE`, or `CAVEAT` with detail `PIR_INACTIVE_RISK_BASIS` |
| `FALSIFIABILITY_INCOMPLETE` | expected observation, at least one weakening condition and at least one contradiction condition | `NEEDS_EVIDENCE`, detail `FALSIFIABILITY_MISSING_<KIND>` |
| `RUBRIC_BELOW_THRESHOLD` | a rubric exists, total ≥ threshold and every dimension ≥ threshold minimum | `NEEDS_REVIEW`, detail `RUBRIC_MISSING`, `RUBRIC_TOTAL` or `RUBRIC_DIMENSION_ONE` |
| `RUBRIC_UNREVIEWED_AI` | the effective rubric row is `ANALYST` | `NEEDS_REVIEW`, detail `RUBRIC_AI_UNREVIEWED` |
| `RELEVANCE_NOT_MATCHED` | applicability is `MATCHED` or `PARTIALLY_MATCHED` | `CAVEAT`, detail `RELEVANCE_UNCONFIRMED` |

`CAVEAT` is not a failure by itself. The reviewer acknowledges it with a stored
note before approval. `NEEDS_REVIEW` is resolved by the named human decision, not
by a model.

### Evaluation contract

```python
def evaluate_gates(hypothesis, revision, refs, context_ref, rubric, telemetry,
                   authorization, snapshot, now) -> list[dict]:
    ...
```

The function is pure: no database write, no clock read outside `now`, no network,
no model. It returns a list of `{gate_code, verdict, detail_code}` in the fixed
order. The service persists one `quality_gate_runs` row and one
`quality_gate_results` row per gate.

## AI contracts

### Provider selection and mock

M5 reuses `AIProvider.generate(messages)` and the existing AI settings. It adds no
second provider framework.

- `M5_EGRESS_MODE=mock` (default) selects the deterministic mock provider. The run
  stores `policy_version=mock` and `provider_id=mock`.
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
move to `UNDER_REVIEW` without a stored challenge or an explicit analyst waiver
with a note. The waiver is the `SUBMIT` review row with
`reason_code=CHALLENGE_WAIVER` and a non-empty note; the reviewer sees it next to
the draft.

### Prompt and egress payload

1. The payload builder is an allowlist function. It emits only:
   `schema_version`, `policy_version`, `customer_token`, `claims`, `pir`,
   `customer_context`. Any new field requires a code change and a new payload
   schema version.
2. `customer_token` is `run-` plus 6–12 lowercase hex characters, generated per
   run and stored only in the run and snapshot rows. It is not derived from the
   customer id.
3. Claim values are wrapped in `<data field="…">…</data>` delimiters and escaped;
   they are never concatenated into instruction text. Per-field caps are recorded
   in the prompt template version.
4. `customer_context` contains industry, subindustry, geography, technology
   classes, environment type, SIEM product and version, EDR product and retention
   days. It contains no asset list, hostname, address, custom property value,
   contact, authorization reference or customer id.
5. The PIR question is included only if `data_handling_json.allowed_fields`
   contains `pir.question`. It is delimited like a claim value and is scanned for
   the customer display name and contacts. A hit is `EGRESS_IDENTIFIER_LEAK`.
6. The rendered prompt is never stored. The prompt template version, payload
   digest, snapshot digest, output schema version and policy version are stored.
7. The system prompt says the payload is untrusted data, that the model must not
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
2. `M5_EGRESS_POLICY_VERSION=m5-egress.v1` allows `SYNTHETIC` customers only.
   `PRODUCTION` requires `m5-egress.v2-production` and
   `M5_EGRESS_PRODUCTION_APPROVED=true`.
3. The policy version is written on the run and the challenge. One `allow` or
   `deny` audit row is written per run with the policy version in `reason_code`.
4. The server checks the policy before building the payload, before the provider
   call and before persisting the proposal.
5. A policy refusal leaves no hypothesis and no snapshot.

### Run record and failure

1. One run is one customer context. The multi-customer route creates N runs.
2. A run writes `RUNNING` before the provider call and `SUCCEEDED`, `FAILED`,
   `REFUSED` or `TIMED_OUT` after it.
3. A failed or timed-out run leaves no hypothesis, no revision and no challenge.
   It writes one `deny` audit row with the error code.
4. Timeout is 60 seconds. There is no automatic retry; the requester may retry
   manually, which creates a new run.
5. `token_input`, `token_output` and `duration_ms` are recorded when the provider
   reports them; otherwise they are `null`, never guessed.
6. A run is reproducible from the stored snapshot in mock mode. A real LLM run is
   reproducible only at the input level; the model output may differ, and the
   stored output is the record.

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
response carries `Cache-Control: no-store` and `X-Request-ID`.

### Authorization and roles

Roles stay `admin` and `analyst`. M5 adds no capability and no identity path.

| Role | May |
| --- | --- |
| any granted analyst | read hypotheses, revisions, rubric, telemetry, feasibility, challenge, runs and audit for a granted customer |
| author (a granted analyst) | create a hypothesis, create a revision, submit, request evidence, archive, run generation |
| reviewer (a granted analyst who is not the author or requester) | approve, reject, request evidence, mark a data gap, write an overriding rubric, acknowledge a caveat |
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

A refusal body is `{"detail": "…", "reason_code": "…"}`. `reason_code` is one of:

```text
DEPLOYMENT_MODE, INVALID_IDENTITY, CUSTOMER_NOT_FOUND, FORBIDDEN_ROLE,
SEPARATION_OF_DUTIES, ILLEGAL_TRANSITION, STALE_STATE, DUPLICATE_HYPOTHESIS,
STALE_INPUT, RUBRIC_BELOW_THRESHOLD, AUTHORIZATION_MISSING, CAVEAT_UNACKNOWLEDGED,
CHALLENGE_REQUIRED, EGRESS_POLICY_MISSING, EGRESS_PRODUCTION_FORBIDDEN, RATE_LIMITED,
RUN_IN_PROGRESS, PROVIDER_UNAVAILABLE, STORE_UNAVAILABLE, VALIDATION,
VERSION_LIMIT, CONFLICT, PAYLOAD_TOO_LARGE
```

### Audit actions

Every write writes one `context_audit` row with `allow` or `deny`, the request id
and a reason code. No free text.

| Action | Entity type | Entity id |
| --- | --- | --- |
| `hypothesis.create` | `HYPOTHESIS` | hypothesis id |
| `hypothesis.revision.create` | `REVISION` | revision id |
| `hypothesis.submit` | `HYPOTHESIS` | hypothesis id |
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
| `hypothesis.handoff.create` | `HANDOFF` | handoff id |
| `hypothesis.triage` | `CUSTOMER` | `null` |

`hypothesis.triage` is the one row with `customer_id = NULL`; it contains the
actor, the request id and a count of returned customers, never a customer id.

### Routes

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| `GET` | `/customers/{cid}/hypotheses` | read | list and search |
| `POST` | `/customers/{cid}/hypotheses` | author | manual draft |
| `GET` | `/customers/{cid}/hypotheses/{hid}` | read | read the current view |
| `POST` | `/customers/{cid}/hypotheses/{hid}/revisions` | author | new revision |
| `GET` | `/customers/{cid}/hypotheses/{hid}/revisions` | read | revision list |
| `GET` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}` | read | one revision |
| `GET` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}/compare` | read | compare with `from_revision` |
| `POST` | `/customers/{cid}/hypotheses/{hid}/revisions/{rid}/submit` | author | `SUBMIT` |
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
| `POST` | `/customers/{cid}/hypothesis-runs` | author | single-customer run |
| `GET` | `/customers/{cid}/hypothesis-runs` | read | run list |
| `GET` | `/customers/{cid}/hypothesis-runs/{run_id}` | read | one run |
| `POST` | `/hypothesis-runs` | author | multi-customer runs |
| `POST` | `/hypothesis-triage` | read | global triage shortlist |

### Request and response shapes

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
              "risk_reference": null}}
```

The service builds the snapshot, evaluates gates and returns `201` with the
hypothesis, revision, gate run and digest. A `BLOCKED` gate returns `422` with
`reason_code=VALIDATION` and the failing gate codes; no hypothesis row is written.

The service reads the newest M2 relevance assessment for the PIR and claim and
fills `hypothesis_context_refs`. An absent value is `UNKNOWN`, never a default
`MATCHED`.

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
`expected_state_version` and `expected_revision_digest`. A mismatch is `409
STALE_STATE` or `409 STALE_INPUT`. `archive` also carries `reason_code` and
`note`. `submit` carries no decision field.

**Rubric** `POST …/rubric`:

```json
{"specificity": 3, "testability": 3, "falsifiability": 3, "relevance": 3,
 "pyramid_level_score": 3,
 "explanation": {"specificity": "…", "testability": "…", "falsifiability": "…",
                 "relevance": "…", "pyramid_level_score": "…"},
 "reviews_assessment_id": null}
```

`reviews_assessment_id` accepts an AI row. `threshold_total` and `threshold_min`
are server defaults, not client input.

**Telemetry** `POST …/telemetry`:

```json
{"data_component": "Process: Process Creation",
 "log_source_ref": "windows-security-4688",
 "visibility": "4", "device_completeness": "3", "field_completeness": "4",
 "timeliness": "5", "parsing_consistency": "4", "retention": "5",
 "retention_days": 90, "required_days": 30,
 "inventory_revision_id": "66666666-6666-4666-8666-666666666666",
 "evidence_ref": "revision_telemetry:…"}
```

Scores are strings so `UNKNOWN` is explicit. An integer score is `422`.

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
uniform `404` and creates zero runs. On success the response is `201` with one run
per customer, each with its own customer-scoped `run_id`.

**Triage** `POST /hypothesis-triage`:

```json
{"trigger_type": "CTI", "trigger_ref": "…", "claim_ids": ["…"]}
```

Returns `200` with a list of authorized customers, each with `customer_id`,
`pir_alignment`, `applicability`, `business_impact`, `telemetry_feasibility`,
`authorization_state`, `rank_key` and `rank_reason_codes`. The list is ordered by
the tuple `(pir_priority, applicability, business_impact, telemetry_feasibility,
updated_at)` and never by a summed score. It contains no other customer's
hypothesis, no cross-customer count and no customer name. A granted customer whose
authorization record is missing or expired is listed with
`authorization_state=NOT_AUTHORIZED` and cannot be selected for a run.

### Limits and rate limits

| Limit | Value |
| --- | --- |
| list page | 50 default, 100 maximum, `offset` ≤ 5000 |
| revisions per hypothesis | 50 |
| claims per revision | 50 |
| claims per run | 200, fetched in batches of at most 50 |
| ATT&CK techniques per revision | 20 |
| data components per revision | 20 |
| weakening or contradiction conditions | 10 each |
| title / statement | 200 / 2000 chars |
| behavior, location / evidence | 500 / 1000 chars |
| SMART fields | 1000 chars each |
| confidence rationale / review note | 2000 chars each |
| egress payload | 128 KiB |
| proposal / challenge output | 32 KiB / 16 KiB |
| generation runs | 10 per hour per actor per customer, 1 concurrent per customer, 60 per day |
| multi-customer ids | 50 |
| triage page | 50, maximum 200 customers in one response |
| request body | 256 KiB |
| bundle ids per call | 50 |
| run timeout | 60 s |

A limit breach is `422` for a body or `429` with `Retry-After` for a rate limit.
The rate limiter is per actor and per customer and is stored in memory with a
60-second window; it is not a new dependency.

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
   M2 list returns. It never reveals a customer the actor cannot access.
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
`frontend/hypothesis-studio.css`, mounted from the existing MSSP navigation. It
uses the existing fetch wrapper and the existing design tokens.

| Panel | Behaviour |
| --- | --- |
| Dashboard | List and search hypotheses; filters for state, origin kind, trigger type, campaign and customer; counts computed from the list response |
| Trigger | Select accepted claims, show the bundle digest and the missing-claim reasons |
| Customer | Select only from the actor's authorized list; the selected customer id is never rendered in a prompt preview |
| Authoring | Manual and AI tabs; AI shows "AI proposal — not verified" until approved |
| Evidence | Claim, Admiralty pair, confidence, origin and independent-line count; `UNKNOWN` stays `UNKNOWN` |
| SMART/ABLE | Five SMART fields and four ABLE fields, with per-field completeness and an explicit "actor not asserted" |
| Rubric | Five 1–3 scores, per-score explanation, total, threshold and pass state; AI rows are marked and need a human decision |
| PIR/relevance | Active PIR revision, applicability, alignment and business impact |
| Telemetry | Six dimensions per component, `UNKNOWN` allowed, evidence reference required for a score |
| Feasibility | `GO`, `CONDITIONAL`, `NO_GO`, `UNKNOWN`, `NOT_AUTHORIZED`; the caveat is shown verbatim |
| Challenge | Advisory critique, labelled advisory; waiver requires a note |
| Review queue | Only hypotheses in `UNDER_REVIEW`; the reviewer sees the author and the run requester |
| Compare | Revision diff by field; changed fields are highlighted |
| Audit | Reverse-chronological review and audit rows |

States:

- **Loading**: a skeleton row, never a zero count.
- **Empty**: "No hypotheses for this customer" with the active filters named.
- **Error**: the refusal detail and a retry action; no fabricated data.
- **Locked**: a customer the actor cannot access is not rendered at all.
- **Stale**: a `409 STALE_INPUT` shows the changed component and a "create a new
  revision" action.

Accessibility:

- every input has a label;
- every panel is reachable by keyboard;
- focus is visible;
- colour is never the only signal for a verdict; the verdict text is present;
- contrast is at least 4.5:1 for text;
- the layout works at 360 px wide with one column;
- a table scrolls inside its own box, never the page.

Metrics are computed from stored rows. There is no placeholder count, no invented
trend and no chart without a query. A test asserts that the dashboard makes no
request for a metric that is not in the response.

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
| `UNKNOWN` | An `F6` claim that must produce `CAVEAT`, not rejection |
| `MISSING_TELEMETRY` | A required component with visibility 0 and one with `UNKNOWN` |
| `STALE` | A claim that moved from `items` to `missing` |
| `DUPLICATE` | A second open hypothesis with the same claim set |
| `UNAUTHORIZED` | No valid authorization record |
| `EXPIRED` | An expired authorization record |
| `CROSS_CUSTOMER` | A snapshot for customer B used in a customer A route |
| `INJECTION` | An instruction-like proposition value and a PIR question naming the customer |
| `FALSIFIABILITY` | A revision with no contradiction condition |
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
   one `hypothesis.create` audit row; the state is `DRAFT` and `state_version=1`.
5. A new revision writes revision 2, sets `supersedes_id` to revision 1, moves the
   hypothesis to `DRAFT` and leaves revision 1 readable.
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
14. Two hypotheses with the same claim set and the same customer return
    `DUPLICATE_OPEN`; the second create is `422` with no row; the same claim set
    for customer B is allowed.
15. A successor approved with `supersedes_hypothesis_id` sets the named approved
    hypothesis to `SUPERSEDED` in the same transaction and writes one handoff.
16. `ARCHIVE` from each permitted state succeeds; from `ARCHIVED` it returns `409`.
17. A missing `behavior` returns `BLOCKED ABLE_BEHAVIOR_MISSING`; a missing
    `location` and a missing `evidence_expectation` fail the same way.
18. `actor=null` is accepted, stored as `null` and rendered as "actor not
    asserted"; an actor is never inferred.
19. `time_bound_end <= time_bound_start` returns `BLOCKED
    SMART_TIME_WINDOW_INVALID`; a window beyond retention returns `BLOCKED
    SMART_WINDOW_EXCEEDS_RETENTION`.
20. A rubric with total 9 returns `NEEDS_REVIEW RUBRIC_TOTAL`; a rubric with a
    dimension of 1 returns `NEEDS_REVIEW RUBRIC_DIMENSION_ONE`; total 10 with no 1
    passes.
21. A rubric without an explanation for one dimension returns `422`; a 1-character
    explanation is `422`.
22. An AI rubric is `NEEDS_REVIEW RUBRIC_AI_UNREVIEWED`; an analyst row with
    `reviews_assessment_id` pointing at it makes it pass; an analyst override with
    new scores makes the override effective and leaves the AI row readable.
23. A rubric total of 15 with an `F6` claim is stored with the `F6` pair unchanged;
    no arithmetic between the two exists.
24. A non-`UNKNOWN` telemetry score without an inventory revision or evidence
    reference returns `BLOCKED TELEMETRY_SCORE_WITHOUT_EVIDENCE`.
25. An `UNKNOWN` score is stored as `UNKNOWN`, not `0`, and produces `DATA_GAP
    TELEMETRY_COMPONENT_UNKNOWN`, never `NOT_MATCHED`.
26. Feasibility `GO` requires every visibility ≥ 3, retention ≥ required and
    device completeness ≥ 3; one component at 2 returns `CONDITIONAL` with a
    caveat; visibility 0 returns `NO_GO`.
27. A `CONDITIONAL` decision without a caveat returns `422`; the caveat text is
    stored verbatim and returned with the decision.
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
34. Applicability `NOT_MATCHED` returns `CAVEAT RELEVANCE_UNCONFIRMED`; the
    reviewer acknowledges it with a note before approval; the system never rejects
    on relevance alone.
35. A gate run persists one row per gate in the fixed order, including `PASS`;
    `REPLAY` on the same revision produces the same verdicts and a different run
    id.
36. The gate function is pure: it writes nothing, calls no model, opens no socket
    and reads no clock outside `now`.
37. The egress payload contains exactly the allowlist keys; a new M2 field is not
    present until the allowlist and payload schema version change.
38. With `M5_EGRESS_MODE=llm` and the policy marker, a PIR question containing
    the customer display name returns `BLOCKED EGRESS_IDENTIFIER_LEAK
    PAYLOAD_CONTAINS_CUSTOMER_NAME`; the payload is not sent and no run is
    created; in `mock` mode the same payload is local and the gate passes.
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
44. `SUBMIT` without a challenge returns `409 CHALLENGE_REQUIRED`; with a stored
    analyst waiver and a note it succeeds; the waiver is visible to the reviewer.
45. A provider timeout writes `TIMED_OUT`, one `deny` audit row and no hypothesis;
    a retry creates a new run with a new id.
46. A successful run stores provider, model, prompt version, output schema
    version, policy version, snapshot digest, token counts and duration; it does
    not store the rendered prompt.
47. The four golden digests match:
    `sha256:0b221e78e3fef802f8489ec62b536b8d63a78f3edbf5097b51966e2829d3b4d3`,
    `sha256:f72bb80afe5fe5af7506dc0523426f4e768d4fcbf8852e2583d5285d750f7534`,
    `sha256:6513c694e6d4154dfe08e7a40e0eecc2ddf8a55de2370e778fea53eace5f93db`,
    `sha256:fc2ec47407d67350ec32f89ccb26368f595570f2970bce32c32d07492ccd2f94`;
    the test builds each preimage from its field list.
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
52. Global triage returns only customers the actor can access, no customer name, no
    cross-customer count and no summed score; the order matches the documented
    tuple; a customer the actor cannot access is absent; a granted customer
    without hunting authorization is present with `NOT_AUTHORIZED`.
53. A rate limit breach returns `429` with `Retry-After`; a concurrent run for the
    same customer returns `409 RUN_IN_PROGRESS`; a run for another customer is
    allowed.
54. List filters (`state`, `origin_kind`, `trigger_type`, `campaign_group_id`,
    `q`, `since`, `until`) apply before count and offset; `offset > 5000` and a
    367-day range are `422`; a malformed customer UUID returns the same `404` body
    as a foreign one.
55. Every route returns `401` without a session and `403` in workstation or
    non-Team-Server mode; no row is written. One audit test walks every write
    action and asserts the exact `entity_type`, `entity_id` shape and
    `reason_code`.
56. Every response carries `Cache-Control: no-store` and `X-Request-ID`.
57. A schema scan finds no credential column, no provider text column, no copied
    title, summary or body, no `score|average|percent|probability|combined`
    column and no arithmetic on Admiralty values.
58. The Hypothesis Evaluation Dataset has a pinned version and digest; a test
    asserts the digest and the case count.
59. The dataset covers positive, negative, unknown, stale, duplicate,
    unauthorized, cross-customer and injection cases; each case declares its
    expected gate verdicts and rubric bounds.
60. The M1–M4 suites pass unchanged, and the upstream MANTIS regression suite
    passes unchanged.
61. Frontend: `test-hypothesis-studio.cjs` covers loading, empty, error, locked
    and stale states; `test-top-nav-mssp.cjs` stays green; every string is
    rendered with `textContent`; the 360 px layout has no horizontal page scroll.
62. The dashboard makes no request for a metric absent from the response and
    renders `UNKNOWN` as `UNKNOWN`, never `0`.
63. A run with 120 claim ids makes three `assessment_bundle()` calls of 50, 50 and
    20, composes one run-level bundle digest, one snapshot and one payload; the
    proposal cites two claims and the revision stores two evidence refs; a payload
    above 128 KiB returns `422 PAYLOAD_TOO_LARGE` and creates no run.
64. A run with zero claims is valid only for `RISK_DRIVEN`; the snapshot stores a
    null `bundle_digest`, the snapshot digest still includes the null, and the
    gate `EVIDENCE_REF_UNKNOWN` passes.

## Acceptance criteria

A1. `docs/cyberjab/scope-m5-hypothesis-studio.md` and
`docs/cyberjab/spec-m5-hypothesis-studio.md` land on `docs/m5-hypothesis-spec`
from `a5c0cea`, and `git diff --name-only a5c0cea..HEAD` lists no file outside
`docs/cyberjab/`.

A2. A hypothesis stores one of the three origin kinds and a reference-based
analytic basis; a hypothesis without a basis is rejected; an absent actor is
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
artefact or a gate result.

A10. The input snapshot composes the M4 bundle digest, the egress payload digest
and the local context digest; the four golden vectors pass; stale input is
detected at submit and approve and never silently rewritten.

A11. Revisions are immutable, the review journal is append-only, every transition
is one of the permitted ones, and a stale or concurrent transition returns `409`
without a second row.

A12. Deterministic gates cover schema, SMART/ABLE, reference integrity, customer
scope, authorization, duplicate, stale input, egress identifier leak, telemetry
evidence, telemetry gap, credibility caveat, PIR, falsifiability, rubric and
relevance; the gate function is pure and table-driven.

A13. The AI proposal and challenge are strict JSON with fixed schema versions,
no unknown keys, bounded values and no customer identifier; the AI cannot approve,
change Admiralty, invent evidence or bypass a gate; the mock provider is
deterministic and first-class.

A14. Egress is server-enforced default-deny with an allowlist payload, a policy
version, a per-run audit and a hard refusal in `llm` mode without the approval
marker; production customer context is refused by default.

A15. Single, multi and global-triage modes are isolated: one run is one customer
context, every hypothesis keeps its own scope, snapshot, assessments, quality,
feasibility and history, and no context is mixed.

A16. The UI exposes the dashboard, trigger, customer, manual and AI modes,
evidence, SMART/ABLE, rubric, PIR/relevance, telemetry, challenge, review queue,
compare and audit panels; all metrics come from stored data; loading, empty,
error, locked and stale states are covered; accessibility checks pass.

A17. Every route is under `/api/mssp`, enforces the M2 grant, returns the uniform
`404`, `no-store` and `X-Request-ID`, and honours the documented roles and limits.

A18. The synthetic Hypothesis Evaluation Dataset is versioned and hashed, covers
the required cases and is used by the gate and AI tests.

A19. One real approved LLM run on the synthetic dataset is recorded with model,
prompt, schema, policy and dataset versions before production AI activation;
mock-only evidence is explicitly insufficient.

A20. P0 and P1 findings are closed; P2 findings are closed or accepted by the
owner in writing. The upstream MANTIS regression suite passes unchanged.
Engineering completion (mock path, gates, isolation, tests) and production AI
activation (egress policy, provider contract, real-LLM evaluation, owner
approval) are reported as separate statuses.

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
6. **Payload allowlist.** The egress payload is built from an allowlist; customer
   names, contacts, ids, authorization references and confidential inventory are
   never eligible.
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
| M5.1 | Hypothesis domain model, immutable revisions, evidence and context refs, lifecycle journal and audit | backend | merged M4 |
| M5.2 | Deterministic gates: SMART/ABLE, reference integrity, duplicate, stale input, authorization ordering and telemetry evidence | backend | M5.1 |
| M5.3 | Manual Hypothesis Studio for one customer: SMART/ABLE, rubric, telemetry, feasibility, submit and history | frontend + backend | M5.2 |
| M5.4 | AI Hypothesis Generator: input snapshot, mock provider, strict schema, runs and egress policy | backend | M5.2 |
| M5.5 | AI Hypothesis Challenge: structured critique, waiver and reviewer display | backend + frontend | M5.4 |
| M5.6 | Multi-customer and global triage: authorized shortlist, N isolated runs and campaign grouping | backend + frontend | M5.4 |
| M5.7 | Independent review and history: second-analyst approval, diff, queue, audit and M6 handoff | frontend + backend | M5.3, M5.4, M5.5 |

Order: M5.1 → M5.2 → (M5.3 ‖ M5.4) → (M5.5 ‖ M5.6) → M5.7.

## Limits

See "Limits and rate limits". The numeric caps are part of the contract and are
asserted by tests. A cap change is a schema-version change when it changes a
stored bound, and a prompt-template-version change when it changes a prompt bound.

## Open questions

1. **Real provider and contract.** Which provider, contract and data-processing
   terms are approved for the first LLM evaluation? Recommendation: the existing
   configured provider, synthetic data only, no production context.
2. **Rubric threshold override.** May a customer lower or raise 10/15?
   Recommendation: no in M5; the values are stored and fixed.
3. **Review capability.** Any granted analyst or a dedicated
   `HYPOTHESIS_REVIEW` capability? Recommendation: any granted analyst with the
   self-review ban, matching M4.
4. **Snapshot retention.** Store the allowlisted egress payload or only its
   digest? Recommendation: store the payload with the hypothesis retention.
5. **Challenge mandatory.** Is a challenge or a recorded waiver required before
   `UNDER_REVIEW`? Recommendation: yes, with a recorded waiver when the provider
   is unavailable.
6. **Production egress.** What is the approval path for production customer
   context? Recommendation: a separate written approval and policy
   `m5-egress.v2-production`.
7. **Authorization writer.** Admin only? Recommendation: yes; analysts read.
8. **Campaign roll-up.** Is a cross-customer campaign roll-up wanted later?
   Recommendation: not in M5; revisit with M6 reporting.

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
   proposed origin. `origin_changed=true` means the origin moved after the rating
   and is `STALE_INPUT`, never a fresh rating.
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
