# M5 — Hypothesis Studio: approved scope and slice plan

Status: scope revision after written owner approval of the seven-slice M5 scope.
Supersedes the manual-only M5 proposal, the previous M5 scope revision and the M5
wording in `docs/cyberjab/product-spec.md`. This document is planning only. It
contains no implementation, no provider call, no model call, no migration and no
merge. The testable contract is
`docs/cyberjab/spec-m5-hypothesis-studio.md`.

## What the owner approved

The owner approved the seven-slice M5 Hypothesis Studio scope with the
methodological and product requirements recorded below, and authorised
specification and engineering planning only. Implementation starts after this
scope and the specification are reviewed. No Linear issue, no code, no merge and
no live customer integration is part of this approval.

## Product position

Hypothesis Studio turns assessed intelligence into falsifiable, customer-scoped
hunting proposals. The AI raises analyst throughput; it does not acquire
analytical authority.

1. AI output is a **proposal**. It is never a finding, never evidence of
   compromise and never an operational action.
2. A human analyst, other than the proposal's author or the run's requester,
   reviews every proposal before approval. AI is never a reviewer and never an
   approver.
3. Deterministic code — not the model — enforces schema, references, customer
   scope, lifecycle and quality gates. The model cannot relax a gate.
4. Inside one studio run, customer contexts are isolated. Multi-customer and
   global triage produce one isolated proposal per customer; only the shared
   evidence and the run identifier are common.
5. Hypothesis quality is not intelligence confidence. A well-written hypothesis
   about weak intelligence is still a well-written hypothesis with weak
   intelligence, and both facts are shown separately.

## Modes

| Mode | Input | Output |
| --- | --- | --- |
| Single customer | One trigger and claim set plus one authorized customer context | One hypothesis for that customer |
| Multi-customer | One trigger and claim set plus N selected authorized customers | N hypotheses, one per customer, one prompt and one snapshot per customer |
| Global triage | One trigger and claim set plus the analyst's authorized customer list | A ranked shortlist of authorized customers with relevance, impact and feasibility states; the analyst selects which ones get a hypothesis |

Global triage is a selection surface, not a bulk generator. It never runs a
proposal for a customer the analyst did not select, and it never reveals a
customer the analyst cannot access. A multi-customer request creates one
generation run per customer; it is never one run with several customer contexts.

## Analytic origins and attributable basis

Every hypothesis records exactly one origin kind:

| Origin kind | Meaning | Minimum attributable basis |
| --- | --- | --- |
| `INTELLIGENCE_DRIVEN` | The trigger is assessed intelligence: a claim, report, actor or campaign | At least one accepted claim id and the M4 assessment bundle digest |
| `TTP_DRIVEN` | The trigger is a technique, tool or behaviour selected for coverage reasons | At least one ATT&CK technique id and either an accepted claim id with the bundle digest, or a normalized TTP basis digest plus a recorded coverage-gap reason. Research reference ids are optional |
| `RISK_DRIVEN` | The trigger is a customer risk: exposure, business process, obligation or a stakeholder requirement | An active PIR revision, an inventory revision or a recorded risk reference, plus a rationale |

A hypothesis without an attributable basis is not a hypothesis; it is a note, and
the `BASIS_UNATTRIBUTED` gate rejects it. `trigger_type` is separate from
`origin_kind` and records the operational source
(`CTI`, `TTP`, `RISK`, `INCIDENT`, `COVERAGE_GAP`, `PEER_FINDING`,
`STAKEHOLDER`). The basis is stored as references, not prose: claim ids,
assessment bundle digest, ATT&CK technique ids, research reference ids, coverage-gap
reason, PIR revision, inventory revision, relevance assessment or risk reference.
Prose rationale is stored and bounded but never substitutes for a reference.

## Hypothesis standard: SMART and ABLE

Every revision must satisfy both.

**SMART**

| Criterion | Required evidence in the revision |
| --- | --- |
| Specific | One behaviour, one location, one evidence expectation; no "hunt for actor X" |
| Measurable | A countable observation or a defined presence/absence test |
| Achievable | Required data components named and assessed against available telemetry |
| Relevant | An active PIR revision or a recorded risk reference, plus customer relevance |
| Time-bound | A start and end date, with `end > start` and the window inside retention |

**ABLE**

| Field | Required |
| --- | --- |
| Actor | Optional. Absent when the evidence does not support an actor claim, and the UI says "actor not asserted" |
| Behavior | Required |
| Location | Required |
| Evidence | Required |

`Actor` is never inferred from a technique, a sector or a tool. An absent actor is
a valid, explicit value, not a blank field.

## Quality rubric

Five independent dimensions, each scored 1–3:

| Dimension | 1 | 2 | 3 |
| --- | --- | --- | --- |
| Specificity | Names a tool or category | Names a technique but not the observable | Names the observable behaviour and the field-level evidence |
| Testability | No stated query path | Query path exists, output volume unknown | Query path defined and expected result volume estimated |
| Falsifiability | Cannot be disproven | Absence is ambiguous | A clean result meaningfully reduces risk |
| Relevance | Generic threat | Plausible for the sector | Tied to a trigger and a crown-jewel asset, PIR or known gap |
| Pyramid level | Hash or IP only | Domain or host artifact | Tool or TTP |

Rules:

1. Default threshold is **10 of 15**, and **no dimension may score 1**. Both
   values are stored with the assessment so a later threshold change cannot
   rewrite history.
2. Every score carries an explanation. A score without an explanation is a
   schema failure, not a zero.
3. The AI may produce a rubric assessment. It is labelled "AI assessment — not
   verified" and is not usable for approval until a human accepts it or records
   an overriding analyst assessment. The AI assessment row is never updated.
4. A rubric total is not a probability, not a severity and not a substitute for
   Admiralty. It never feeds the intelligence confidence field and is never
   averaged with it.
5. A hypothesis below the threshold goes back to the author with the failing
   dimensions named. It is not silently discarded.

## Customer context

M5 reuses the M1 Customer Registry, the M2 PIR and inventory, and the M4
assessment bundle. It adds **no second customer registry** and no second
customer identity.

Additive customer metadata is stored inside the existing customer-scoped store,
keyed by the same customer id and validated against the same grant, in one
append-only table `customer_environment` written by an admin only:

- environment type;
- SIEM and EDR metadata (product and version — never credentials);
- retention days and a telemetry retention note;
- rules-of-engagement reference;
- data handling restrictions (egress allowed, allowed fields, residency);
- escalation ownership;
- data class (`SYNTHETIC` or `PRODUCTION`).

A separate append-only `authorization_records` table keeps status, allowed actions
and validity, and cites the environment revision it applies to. Neither table is a
customer record: `customer_id` references the existing registry, no customer is
created, and no display name, contact or identity is stored. The environment row is
the single source of truth for relevance, feasibility and the retention check
behind `SMART_WINDOW_EXCEEDS_RETENTION`. None of its fields is eligible for egress;
the egress payload does not contain environment, SIEM, EDR or retention values.
Authorization records, customer identifiers, customer contacts and confidential
inventory never leave the perimeter. The external model sees an opaque per-run
token, never a customer id, name, contact or asset list. The local snapshot
keeps the environment, authorization and origin references; the egress payload does
not.

## Telemetry gap and feasibility

Required data components come from the hypothesis. Each component is assessed on
six dimensions:

| Dimension | Scale |
| --- | --- |
| Visibility | 0–5 where evidence exists, otherwise `UNKNOWN` |
| Device completeness | 0–5 where evidence exists, otherwise `UNKNOWN` |
| Field completeness | 0–5 where evidence exists, otherwise `UNKNOWN` |
| Timeliness | 0–5 where evidence exists, otherwise `UNKNOWN` |
| Parsing consistency | 0–5 where evidence exists, otherwise `UNKNOWN` |
| Retention | 0–5 where evidence exists, otherwise `UNKNOWN`, plus the retention days and the required days |

Rules:

1. A non-`UNKNOWN` score requires an evidence reference to an inventory revision
   and a telemetry row. An unevidenced score is a gate failure.
2. `UNKNOWN` is not zero and not "irrelevant". Missing telemetry produces a
   documented **data gap**, not a rejection of the intelligence.
3. Feasibility is a separate decision: `GO`, `CONDITIONAL`, `NO_GO`, `UNKNOWN`,
   and separately `NOT_AUTHORIZED`.
4. `NOT_AUTHORIZED` is checked before feasibility. A customer with no
   authorization record, an expired record, or a record whose allowed actions do
   not cover the planned read is `NOT_AUTHORIZED`; telemetry is not assessed.
5. `GO` requires every required component visibility ≥ 3, retention covering the
   window, device completeness ≥ 3, parsing consistency ≥ 3, timeliness ≥ 3 and
   field completeness ≥ 3, with no unevidenced score. Any visibility 0 is `NO_GO`.
   Any `UNKNOWN` is `UNKNOWN` unless a stricter rule already applies. Visibility
   1–2, device completeness < 3, parsing consistency < 3, timeliness < 3, field
   completeness < 3 or short retention is `CONDITIONAL` with a stored caveat.
   `field_completeness` is scored and capped as its own factor: it is never averaged
   with visibility or device completeness.
6. The caveat is stored with the decision and shown on the hypothesis and in the
   M6 handoff. It says the finding is bounded by the named visibility and
   completeness and that a negative result does not establish absence outside
   that coverage.

## Workflow

Twelve ordered steps, each with a deterministic checkpoint:

1. Select intelligence or another trigger.
2. Confirm accepted claims and the M4 assessment bundle.
3. Compose the M4 assessment bundle for the selected claims (≤ 50 ids per call,
   batched above that).
4. Select an authorized customer.
5. Load the active PIR and the customer relevance.
6. Build a versioned input snapshot with a digest.
7. Author the SMART/ABLE hypothesis, manually or with AI assistance.
8. Run the advisory AI Challenge.
9. Score the rubric.
10. Assess telemetry and feasibility.
11. Human review by a different analyst.
12. Approve and record the M6 handoff.

Manual authoring collects the trigger, claims, customer, PIR and relevance in a
compact form; the server builds the snapshot and the author enters the authoring
step with `author_kind=ANALYST`. Manual proposals take the same gates, challenge,
rubric, feasibility and review path and are not exempt from gates.

## Egress policy

| Mode | Default | Requirement |
| --- | --- | --- |
| `mock` | Yes | None; synthetic fixtures only |
| `llm` | No | Owner-approved written egress policy, provider contract and data-processing terms, allowlisted fields, retention decision, and audit of each run |

Enabling `llm` requires a configuration marker that references the approved
policy document, not just a checkbox. The service refuses to serve M5 AI routes in
`llm` mode when the marker is absent or the policy version is unknown; it does not
fall back to mock silently.

Additional rules:

1. Mock is a first-class provider for development, tests and CI.
2. A real external LLM may run on the synthetic Hypothesis Evaluation Dataset and
   on fictitious customers after the provider is confirmed. Production customer
   context is forbidden by default and requires a separate owner approval.
3. Egress is server-enforced default-deny: an allowlist payload builder, a policy
   version on every run, and the exact audit trail per run described in the
   specification: four allow rows for a successful generation run, three for a
   challenge run, two on provider failure and one on a pre-run refusal.
4. The payload has exactly five top-level keys: `schema_version`,
   `policy_version`, `customer_token`, `claims`, `relevance`. It is a strict
   allowlist with no free text: PIR question and decision, origin key and origin
   label, `origin_changed`, every `missing[]` reason, customer names,
   environment/SIEM/EDR/retention and analyst notes are never eligible, in either
   mode. Only enum codes (`applicability`, `pir_alignment`, `assessment_overall`),
   claim and evidence identifiers, the Admiralty pair, digests and counts are sent;
   the PIR appears only as `pir_alignment`. The allowlisted payload is stored with
   the hypothesis retention for audit and reproduction; digest-only storage is not
   an M5 option.
5. Mock-only tests are not sufficient for AI acceptance. Acceptance requires one
   real approved LLM run on the synthetic dataset, with model, prompt, schema and
   dataset versions recorded.

## Inputs the generator may see

The generator consumes only the M4 assessment bundle
(`docs/cyberjab/spec-m4-assessment.md`, "AI-facing read contract") and a customer
context snapshot assembled by deterministic code.

| Input | Source | Sent to an external model |
| --- | --- | --- |
| Claim id and proposition (five normalized fields) | M4 bundle | Yes, as delimited data with per-field length caps |
| Admiralty pair of the newest version, confidence, assessment version | M4 bundle | Yes; the pair and codes only. `origin_changed` stays local |
| Counting-effective origin key and `proposition_independent_lines` | M4 bundle | Origin key **no**; the independent-line count yes |
| Evidence id and `evidence_state` | M4 bundle | Id only |
| Claim and assessment review state, including `NEEDS_EVIDENCE` | M4 bundle | Yes, as a state |
| Reason for every missing claim | M4 bundle `missing[]` | **No**; a missing claim is never sent |
| Active PIR id, revision, question, priority | M2 | `pir_alignment` enum only; the question is **never** sent |
| Industry, subindustry, geography, technology classes | M1/M2 | **No**; not in the allowlist |
| Inventory revision id, telemetry availability, retention | M2 | Capability flags only locally; retention is **never** sent |
| Relevance dimensions, business impact and `assessment_overall` | M4 derived customer view `GET /customers/{customer_id}/assessments` (`list_customer_assessments` in `backend/customer_context.py`) | `applicability`, `pir_alignment` and `assessment_overall` enums only; business impact stays local |
| Environment type, SIEM/EDR product metadata | M5 `customer_environment` | **No**; local only |
| Exposure context | Optional provider contract | **No** in M5; the MVP writes `UNKNOWN` only |
| Analyst rationale, review notes, provider title, summary, body, `fields_json` | M2/M3/M4 free text | **Never** |
| Customer name, contacts, internal identifiers | M1 | **Never**; a per-run opaque token replaces the customer id in prompts |
| Rules-of-engagement reference, escalation owner, data class | M5 | **Never** |

The bundle excludes free analyst text by construction. The proposition values it
carries are provider-derived strings, so the prompt builder passes them as
separately delimited data fields, each truncated to a fixed per-field length cap
recorded in the prompt template version, and never concatenates them into
instruction text. `origin_key` is workforce-entered provenance text and never
leaves the perimeter; it is used only in the local context digest. The prompt
builder uses an allowlist, not a deny-list, so a new M2/M3 field cannot leak into a
prompt by default.

A tombstoned claim is reported as `UNKNOWN`, by design: M3's takedown purges the
claim rows, so a purged claim is indistinguishable from one that never existed
and M5 must not infer existence from the absence. `assessment=null` with
`assessment_state` `UNRATED` or `NEEDS_EVIDENCE` is a valid item: it carries no
Admiralty pair and the generator treats the pair as unknown, reviewable and
never auto-rejected.

The bundle carries its own `digest` over `{schema_version, items, missing}`,
excluding `generated_at`. M5's input snapshot digest composes that bundle digest
with the egress payload digest and the local context digest, so a claim that
moves from `items` to `missing` changes the input digest and M5 reports
`STALE_INPUT`. M5 sends at most 50 claim ids per bundle call and batches a larger
run.

## Hypotheses and their dimensions stay independent

A hypothesis records these as separate values. No dimension is derived from
another, averaged with another or converted into a single score:

1. Admiralty source reliability and information credibility (from M4).
2. Customer relevance: `effective.applicability`, `pir_alignment` and the derived
   `assessment_overall`, read from the M4 customer assessment view
   `GET /customers/{customer_id}/assessments`; never recomputed from a raw
   `relevance_assessments` row.
3. Business impact (M4 fourth dimension).
4. Exposure context (optional external contract; `UNKNOWN` in the MVP).
5. Hypothesis confidence: the analyst's or generator's stated confidence in the
   hypothesis, with a rationale.
6. Validation feasibility: required telemetry versus available telemetry.
7. Hypothesis quality: the five-dimension rubric total and its threshold.

`UNKNOWN` and "cannot be judged" stay first-class. A hypothesis with unknown
credibility is reviewable, not rejected.

## Pipeline

```
trigger + claim ids + customer snapshot
        |
        v
deterministic gate (eligibility, schema, scope)   --BLOCKED--> no proposal, audited
        |
        v
input snapshot (canonical JSON + digest: bundle + egress payload + local context)
        |
        v
generator (mock | approved LLM)
        |
        v
strict output schema validation
        |
        v
deterministic semantic gates
        |
        v
DRAFT proposal (author_kind=AI, run id, digest)
        |
        v
AI challenge (structured critique, advisory)
        |
        v
rubric -> telemetry -> feasibility -> human review -> APPROVED / NEEDS_EVIDENCE / DATA_GAP / REJECTED
```

Manual mode enters at `DRAFT` with `author_kind=ANALYST` and the same validation
and review path.

## Deterministic quality gates

Verdicts are fixed codes. `BLOCKED` and `NOT_AUTHORIZED` prevent persistence;
the others persist a proposal with an explicit state. `CAVEAT` does not block
approval by itself; it requires a stored reviewer acknowledgement.

| Code | Verdict | Meaning |
| --- | --- | --- |
| `SCHEMA_INVALID` | `BLOCKED` | Missing field, unknown field, wrong type or over-length value |
| `ABLE_INCOMPLETE` | `BLOCKED` | Behavior, Location or Evidence is missing |
| `SMART_INCOMPLETE` | `BLOCKED` | A SMART element, its time window or its measurable test is missing |
| `BASIS_UNATTRIBUTED` | `BLOCKED` | The hypothesis has no claim reference, no TTP reference and, for risk, no risk reference, active PIR or inventory revision |
| `EVIDENCE_REF_UNKNOWN` | `BLOCKED` | A claim, assessment, PIR, inventory or environment reference is not in the input snapshot |
| `EVIDENCE_DIGEST_MISMATCH` | `BLOCKED` | A referenced claim, assessment or TTP basis digest differs from the snapshot |
| `CUSTOMER_SCOPE_DENIED` | `BLOCKED` | Customer id is not authorized for this analyst, or the snapshot is for another customer |
| `AUTHORIZATION_MISSING` | `NOT_AUTHORIZED` | No valid authorization record covers the planned read |
| `PROPOSITION_DUPLICATE` | `BLOCKED` | An open hypothesis for the same customer and proposition key already exists |
| `STALE_INPUT` | `BLOCKED` | Snapshot digest no longer matches the current accepted inputs |
| `ORIGIN_CHANGED_STALE` | `BLOCKED` | A current claim assessment has `origin_changed=true`; approval waits for an M4 reassessment |
| `EGRESS_IDENTIFIER_LEAK` | `BLOCKED` | A field of the egress payload contains a customer name, contact, identifier, environment value or rules-of-engagement reference |
| `TELEMETRY_UNEVIDENCED` | `BLOCKED` | A non-`UNKNOWN` telemetry score has no inventory evidence |
| `TELEMETRY_MISSING` | `DATA_GAP` | Required telemetry is absent or unverified; the hypothesis stays visible with the gap |
| `TELEMETRY_NO_GO` | `DATA_GAP` | A required component has visibility 0 |
| `CREDIBILITY_UNKNOWN` | `CAVEAT` | `F`, `6`, uncorroborated or contradictory intelligence; the reviewer must acknowledge the caveat, never an automatic rejection |
| `PIR_NOT_ACTIVE` | `NEEDS_EVIDENCE` or `CAVEAT` | The cited PIR is not active and no risk reference exists; with a risk reference the alignment is a caveat |
| `FALSIFIABILITY_INCOMPLETE` | `NEEDS_EVIDENCE` | No expected observation, no weakening condition or no contradiction condition |
| `RUBRIC_BELOW_THRESHOLD` | `NEEDS_REVIEW` | Total below the threshold or any dimension scored 1 |
| `RUBRIC_UNREVIEWED_AI` | `NEEDS_REVIEW` | The only rubric assessment is AI-authored and no human accepted or overrode it |
| `RELEVANCE_NOT_MATCHED` | `CAVEAT` | `assessment_overall` or `applicability` is `NOT_MATCHED`, or `UNKNOWN`; the analyst confirms or rejects |

Rules:

1. A gate never rejects intelligence because credibility is unknown or evidence
   is contradictory. Those cases produce a recorded caveat that the reviewer must
   acknowledge, never an automatic rejection.
2. `BLOCKED` is a defect or an authorization failure, not an analytical judgment.
3. Every gate result is persisted with the hypothesis and shown in the UI.
4. Gate logic is pure and table-driven, with its own tests and no model call.
5. Gate order is fixed: schema and ABLE/SMART, attribution basis, reference
   integrity, customer scope, authorization, duplicate, stale input, origin change,
   egress, telemetry, rubric, relevance. Authorization is always evaluated before
   feasibility.

## AI authoring rules

1. Reuse the existing MANTIS provider abstraction (`AIProvider.generate`) and the
   existing AI settings. Do not add a second provider framework.
2. The default generator is a deterministic mock provider driven by synthetic
   fixtures. A real model is enabled only by an owner-approved egress policy and
   a separate configuration flag; the flag defaults to mock and refuses to serve
   in `llm` mode without the approval marker.
3. Output is strict JSON with `additionalProperties: false`, a fixed schema
   version and size caps. Markdown, prose wrappers and code fences are rejected.
4. Every proposal stores the provider id, model id, prompt-template version,
   input digest, output schema version, policy version, run status, token counts
   and duration. It does **not** store the rendered prompt.
5. Prompt text labels all claim, PIR and inventory values as data, never as
   instructions. Provider text is not included at all.
6. The generator cannot write outside the hypothesis tables, cannot change
   Admiralty records, cannot change relevance, cannot approve, cannot close and
   cannot trigger a hunt.
7. The UI labels every AI proposal "AI proposal — not verified" until a human
   approves it.
8. Temperature, retries and provider fallbacks are explicit settings; a failed or
   timed-out run leaves no partial proposal and writes a `run.finish` deny row with
   the error code, in addition to the `run.create` allow row.
9. The AI cannot author an Admiralty rating, cannot change a rubric score it did
   not write, cannot invent an evidence id and cannot bypass a gate.

## AI challenge

The challenger reads the draft and the same input snapshot and returns a
structured critique:

- alternative benign explanations;
- conditions that weaken or contradict the hypothesis;
- missing evidence and data gaps;
- internal contradictions and over-claims;
- a duplicate check against open hypotheses for the same customer.

The critique is advisory. It cannot change state, rewrite the draft or approve.
A proposal cannot move to `UNDER_REVIEW` without a stored challenge or an
explicit analyst waiver with a note. The waiver is one separately audited action:
`POST …/waiver` carries `reason_code=CHALLENGE_WAIVER` and a 1–2000 character note
and writes one `hypothesis_waivers` row; it is not a submit field and cannot be
changed or withdrawn (see the Decision log entry below). Reviewers see the critique
next to the draft.

## Data model (shape only)

All M5 tables live in `backend/customer_private/context.db`. Every hypothesis
table carries `customer_id NOT NULL`; a row without an authorized customer cannot
exist. The schema is additive at the existing store version; the testable schema
is in `spec-m5-hypothesis-studio.md`.

| Table | Purpose | Mutability |
| --- | --- | --- |
| `hypotheses` | identity, customer, proposition key, current state and current revision pointer | mutable state, append-only journal beside it |
| `hypothesis_revisions` | one immutable version of the SMART/ABLE statement, observations, alternatives, weakening and contradiction conditions, scope and confidence | append-only |
| `hypothesis_evidence_refs` | claim, assessment and origin ids with versions, digests and the proposition key | append-only |
| `hypothesis_context_refs` | PIR revision, inventory revision, relevance assessment, `assessment_overall`, business impact and exposure state | append-only |
| `rubric_assessments` | five scores, threshold, explanations, assessor kind and AI acceptance link | append-only |
| `quality_gate_runs`, `quality_gate_results` | one gate evaluation and its per-code verdicts | append-only |
| `telemetry_assessments` | six scores, retention days, evidence reference and data-component binding | append-only |
| `feasibility_assessments` | GO / CONDITIONAL / NO_GO / UNKNOWN / NOT_AUTHORIZED with caveat | append-only |
| `authorization_records` | customer-scoped authorization, allowed actions, validity and the environment revision it applies to | append-only |
| `customer_environment` | customer-scoped environment, SIEM/EDR, retention, rules of engagement, data handling, escalation and data class | append-only |
| `challenge_notes` | structured critique per revision and run | append-only |
| `generation_runs` | mode, run kind, provider, model, prompt version, dataset version, input digest, schema version, policy version, status, tokens, duration | append-only |
| `input_snapshots` | canonical egress payload, local context digest, composed snapshot digest and the five version pins | append-only |
| `hypothesis_reviews` | review journal (from/to, decision, reason, actor, request id) | append-only |
| `hypothesis_handoffs` | approved revision handed to M6 with both digests | append-only |
| `hypothesis_campaign_groups` | customer-scoped campaign label; no cross-customer group object | mutable label only |

Proposal state is derived from the review journal, as M2/M4 derive review state.
Immutability is enforced by triggers; state transitions are checked in
`BEGIN IMMEDIATE`.

## Isolation

1. Authorization is checked server-side on every route from the existing M2
   grant; a foreign, malformed or missing customer returns the uniform `404`.
2. One prompt contains exactly one customer context. Multi-customer mode creates
   one run per authorized customer, one snapshot each.
3. The shared store is read through the existing one-directional seam. The
   hypothesis store never writes to `intel.db`.
4. A global triage response lists only customers the analyst can access, with the
   same identifiers the M2 list already returns.
5. Campaign grouping is customer-scoped. A run may create one group per customer
   with the same label; M5 never exposes a cross-customer group, roll-up or
   comparison. Comparison exists only between revisions of one hypothesis for one
   customer. Cross-customer campaign roll-up is out of scope.
6. Tests use at least two synthetic customers and assert that a hypothesis, its
   challenge, its refs, its rubric, its telemetry, its feasibility and its
   history never cross the boundary.

## Exposure context and future providers

`exposure_context` is an optional, separately versioned input:

```json
{"schema_version": "exposure-context.v1", "state": "UNKNOWN",
 "source": null, "revision": null, "items": []}
```

`state` is `UNKNOWN`, `KNOWN` or `STALE`. The MVP writes `UNKNOWN` only and adds
no provider. An optional adapter interface may later fill it from CVEngine
(exposure/CVE evidence) or Athar (service fingerprints). The contract is additive:
a new source supplies the same shape and a revision id; the hypothesis records
which revision it saw. Neither adapter is an MVP dependency, and no M5 gate
requires exposure data.

## Lifecycle

```
DRAFT --> UNDER_REVIEW --> APPROVED --> (M6 handoff)
  ^            |
  |            +--> REJECTED
  |            +--> ARCHIVED
  |            +--> SUPERSEDED (when a successor is approved)
  |
NEEDS_EVIDENCE / DATA_GAP  (return to DRAFT through a new revision)
```

`SUPERSEDED` applies to a hypothesis consolidated into another hypothesis, not to
a new revision of the same hypothesis. A new revision moves the current state to
`DRAFT`; the previous revision keeps its own approval record in history. A new
revision keeps the same cited evidence; a change of evidence creates a new
hypothesis.

Transitions are table-driven, audited and refuse a stale `from_state` or
`state_version` with `409`. AI-specific rules:

- an AI proposal starts `DRAFT` and cannot skip `UNDER_REVIEW`;
- the author (human or run) can never review its own proposal;
- a new revision resets review to `DRAFT`;
- a challenge or gate change invalidates an approval in progress, never an
  already approved revision;
- every state change writes one audit row with identifiers and codes, no text.

M5 ends at `APPROVED` plus a recorded handoff. Hunt planning, execution,
validation, detection deployment and reporting are M6 and later.

## UI

The studio provides:

1. dashboard and search over hypotheses for one customer, with filters for state,
   origin kind, trigger type and campaign; no customer filter and no cross-customer
   count, because every list is customer-scoped;
2. intelligence or trigger selection, with the accepted claim set and bundle
   digest visible;
3. customer selection from the analyst's authorized list only;
4. manual and AI authoring modes, with the AI label until approval, and a
   read-only Review mode with the same fields for the second analyst;
5. an evidence and Admiralty panel, showing unknown states as unknown;
6. a SMART/ABLE editor with per-field completeness;
7. a rubric panel with five scores, explanations, total and threshold;
8. a PIR and relevance panel;
9. a telemetry gap panel with six dimensions, `UNKNOWN` and evidence references;
10. an AI Challenge panel, labelled advisory;
11. a review queue for a second analyst;
12. revision compare and audit history.

Every metric is computed from stored data. There are no placeholder counts, no
fabricated trends and no chart that is not backed by a query. `UNKNOWN` renders as
`UNKNOWN`, never as zero. This twelve-item list is the approved minimum, not a
ceiling: a panel beyond it is allowed only when the trace below maps it to an
approved workflow step or slice.

### UI panel traceability

The specification's panel list is closed over this table. A panel without a row is
removed.

| Panel | Workflow step | Slice |
| --- | --- | --- |
| Dashboard | 1–2 | M5.3 |
| Trigger | 1–3 | M5.3, M5.4 |
| Customer | 4 | M5.3 |
| Authoring (edit; Review mode read-only) | 7 and 11 | M5.3, M5.4, M5.7 |
| Evidence | 2 | M5.3 |
| SMART/ABLE | 7 | M5.3 |
| Rubric | 9 | M5.3 |
| PIR/relevance | 5 | M5.3 |
| Telemetry | 10 | M5.3 |
| Feasibility | 10 | M5.3 |
| Challenge | 8 | M5.5 |
| Review queue | 11 | M5.7 |
| Compare | 11 | M5.6, M5.7 |
| Audit | 11 | M5.7 |
| Environment records | 5 (environment metadata) | M5.1 |
| Authorization records | 4 and 10 | M5.1 |
| Runs | 6 | M5.4 |
| Multi-customer run | 6 | M5.6 |
| Triage | 6 | M5.6 |
| Handoff | 12 | M5.7 |
| Actions (persistent bar) | 7, 8, 11, 12 | M5.1, M5.5, M5.7 |

Runs, triage, handoff and both admin forms therefore stay: they trace to steps
6/7/8/11/12 and M5.4/M5.6/M5.7.

## Slices

Each slice is one PR, one worktree, its own tests, and no merge before green.
Every slice is demoable on its own.

| Slice | Delivers | Depends on |
| --- | --- | --- |
| M5.1 | Hypothesis domain model: customer environment, authorization records, hypotheses, immutable revisions, evidence/context refs, lifecycle journal, audit, manual authoring API | M4 merged |
| M5.2 | Deterministic gates: SMART/ABLE, rubric, reference integrity, duplicate, stale-input, authorization ordering, telemetry evidence — no model | M5.1 |
| M5.3 | Manual Hypothesis Studio for one customer: SMART/ABLE editor, challenge fields, rubric, telemetry, feasibility, submit for review, history | M5.2 |
| M5.4 | AI Hypothesis Generator: input snapshot, mock provider, strict schema, generation runs, persisted `author_kind=AI` proposals, egress flag and policy version | M5.2 |
| M5.5 | AI Hypothesis Challenge: structured critique, waiver, reviewer display, gate wiring | M5.4 |
| M5.6 | Multi-customer and global triage: authorized shortlist, N isolated runs, campaign grouping, per-hypothesis revision compare | M5.4 |
| M5.7 | Independent analyst review and history: second-analyst approval, diff, audit, review queue, M6 handoff record | M5.3, M5.4, M5.5 |

Order: M5.1 → M5.2. Then M5.3 and M5.4 in parallel. M5.5 after M5.4. M5.6 after
M5.4. M5.7 last. M5.3 and M5.4 touch different files but share the hypothesis
read model; the contract is frozen in M5.1/M5.2.

Manual mode is a complete path after M5.3. AI mode is a complete path after
M5.5. The epic is not accepted until M5.7 lands and both paths pass the same
review gate.

## Boundary of M5

M5 ends with an approved hypothesis and a recorded feasibility decision. Out of
scope:

- hunt planning, scope finalisation, execution and validation (M6);
- QRadar API, AQL and live SIEM access;
- detection deployment, Sigma authoring and rule tuning;
- offensive action, credential acquisition, emulation and scanning;
- report export and customer-facing output (M6);
- cross-customer campaign roll-up and benchmarking;
- a second customer registry, a second provider framework or a new identity
  system;
- model-authored Admiralty ratings and model approval of any object.

## Compatibility with M4

M5 consumes the merged M4 contract without changing it:

1. The AI-facing assessment bundle, its `schema_version`/`digest` contract and
   its `missing[]` reasons (M4.6). The bundle is a function —
   `assessment_bundle(store, claim_ids)` in `backend/shared_intel.py` — and M5's
   generator calls that function directly; the HTTP route is only a wrapper. M5
   never re-implements the projection and never calls its own HTTP surface. The
   bundle carries a top-level `digest` over `{schema_version, items, missing}`
   excluding `generated_at`; M5's input snapshot digest composes it, so a claim
   that moves from `items` to `missing` changes the digest and M5 reports
   `STALE_INPUT`. The 50-id cap applies to the function as well as the route, so
   M5 batches a larger run. The bundle's `origin` is the counting-effective
   origin, and `origin_changed=true` is stale origin, reported separately from
   digest drift.
2. `assessment=null` with `assessment_state` `UNRATED` or `NEEDS_EVIDENCE` is a
   valid item; M5 treats the Admiralty pair as unknown and never auto-rejects.
3. `origin_changed=true` is not a fresh rating and not the same state as "no
   assessment": it is `ORIGIN_CHANGED_STALE`, which blocks approval until M4
   reassesses the claim. "No current assessment" is `NEEDS_EVIDENCE`.
4. The explicit rule that `F`/`6`, low reliability and contradictory evidence do
   not block acceptance or cause automatic rejection.
5. `author_kind=AUTOMATION` stays unused. M5 writes hypotheses, not ratings.

No M4 change is required. If implementation finds one, it is recorded in
`spec-m5-hypothesis-studio.md` under "requires an owner decision" and is not
smuggled into M5.

## Acceptance

1. A synthetic **Hypothesis Evaluation Dataset** exists, is versioned and is
   hashed; it covers positive, negative, unknown, stale, duplicate, unauthorized
   and cross-customer cases.
2. Tests assert evidence grounding: every evidence reference exists in the input
   snapshot with a matching digest.
3. Tests assert SMART/ABLE completeness, including an absent actor that is valid
   and a missing behaviour that is blocked.
4. Tests assert the five-dimension rubric, the 10/15 threshold, the no-1 rule,
   per-score explanations and human acceptance of an AI rubric.
5. Tests assert falsifiability: expected observation, weakening condition and
   contradiction condition are all required.
6. Tests assert uncertainty handling: `F`/`6`, `UNRATED`, `NEEDS_EVIDENCE` and
   missing telemetry produce named states and caveats, never automatic
   rejection.
7. Tests assert telemetry gaps: six dimensions, `UNKNOWN`, evidence requirement,
   and the four feasibility decisions plus `NOT_AUTHORIZED`.
8. Tests assert customer isolation with two synthetic customers and a scan for
   cross-customer identifiers in prompts, responses and stored rows.
9. Tests assert authorization-before-feasibility and the separate
   `NOT_AUTHORIZED` decision.
10. Tests assert stale-input detection at submit and approve.
11. Tests assert independent human review: the author and the run requester
    cannot approve; one analyst alone cannot approve.
12. Every evaluation run and every mock-fixture run records model, prompt, schema,
    policy and `dataset_version` on the run and on its snapshot; a live LLM run
    that does not evaluate the dataset stores a null `dataset_version`; a
    reproducer can rebuild the input digest from the stored snapshot.
13. One real approved LLM run on the synthetic dataset is recorded before
    production AI activation; mock-only evidence is insufficient.
14. All findings P0, P1 and P2 of the independent M5 review are closed and
    confirmed by re-check; a P2 cannot be carried by acceptance. If the owner later
    defers a specific P2, that is a separate written scope change with the finding
    id, risk, compensating control and slice, and it does not count as A20.
    Upstream MANTIS regression passes unchanged. Engineering completion and
    production AI activation are reported separately.
15. The upstream MANTIS regression suite passes unchanged.
16. Engineering completion and production AI activation are reported separately.
    Engineering completion means the mock path, gates, isolation and tests are
    green. Production AI activation additionally requires the egress policy, the
    provider contract, the real-LLM evaluation and the owner's written approval.

## Adaptation ledger

M5 adapts principles, not text or code.

| Source | What M5 takes | What M5 changes |
| --- | --- | --- |
| Cyborg Security, *The Threat Hunter's Hypothesis* (2023) | The structured process hypothesis → behaviour → dataset → validation; Pyramid of Pain as a specificity anchor; the idea that a hunt package separates the query from its validation and context | No query authoring, no hunt package, no emulation and no remediation in M5; those are M6 or later. No text is copied. |
| Unified Threat Hunting (sims718718) | SMART and ABLE; the five-dimension rubric and 10/15 threshold; telemetry gap scoring; authorization-before-feasibility; campaign versus instance; environment profile | No Jira, no tenant YAML registry, no cross-tenant signals, no offensive validation. The Customer Registry replaces the tenant registry; the rubric is fixed at five dimensions; `UNKNOWN` is added to every score. No code or text is copied. |

Licence check, limited to the two sources named in the brief: the Cyborg
whitepaper is © 2023 Cyborg Security, all rights reserved; the Unified Threat
Hunting repository carries no licence file. Neither is reused as text or code.
Method names (SMART, ABLE, Pyramid of Pain) are cited, not copied. Any future
reuse of third-party content needs its own licence review.

## Decision log

| Date | Decision | Reason | Decided by | Owner override |
| --- | --- | --- | --- | --- |
| 2026-11-30 | The challenge waiver is a separate route, `POST …/waiver`, and a separate append-only `hypothesis_waivers` table, not a field on `POST …/submit`. This supersedes the earlier "no separate waiver route" wording. | A separate route gives the UI one explicit, separately audited analyst action and keeps `submit` a pure transition. The scope's intent — a deliberate, recorded waiver, not a silent submit field — is unchanged; the engineering form is better for audit and for the reviewer view. | Chief CTI, engineering decision inside the owner-approved waiver concept | The owner may reverse this at any time by a new scope revision; the waiver requirement itself, and its record, stay. |

## Open questions for the owner

1. Which real provider and contract are approved for the first LLM evaluation,
   and what data-processing terms apply?
2. What is the approval path for production customer context egress?
   Recommendation: a separate written approval and a new policy version.
3. Is a cross-customer campaign roll-up wanted later? Recommendation: not in M5;
   revisit with M6 reporting.

The allowlisted egress payload is stored with the hypothesis retention for audit
and reproduction; digest-only storage is not an open question in M5.

## Skill note

The repository's `to-spec` and `to-tickets` skills are owner-invoked
(`disable-model-invocation: true`). This document follows their shape but does
not claim to run them. After this scope and the specification are reviewed, the
owner can invoke `/to-spec` and `/to-tickets`, or PM can create the seven slices
in Linear with the blocking edges above.
