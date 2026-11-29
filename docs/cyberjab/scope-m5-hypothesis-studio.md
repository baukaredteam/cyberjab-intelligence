# M5 — Hypothesis Studio: scope and slice plan

Status: scope revision for owner approval. Supersedes the manual-only M5 proposal
and the M5 wording in `docs/cyberjab/product-spec.md`. No implementation, no
provider call, no model call, no migration and no merge is included in this
document.

## Correction this revision makes

The earlier proposal treated hypothesis authoring as manual-only in the MVP and
put AI drafting behind an unspecified later slice. That was wrong for the product:
the primary business value of Hypothesis Studio is **AI-assisted,
intelligence-driven hypothesis generation** for internal MSSP analysts.

Manual authoring stays. It is one of two authoring paths, not the only one. M5
must ship:

- Manual Hypothesis Mode;
- AI-Assisted Hypothesis Generation;
- Structured AI Hypothesis Challenge;
- Single-Customer Analysis;
- Multi-Customer Analysis;
- Global Intelligence Triage;
- Independent Human Analyst Review.

## Product position

Hypothesis Studio turns assessed intelligence into falsifiable, customer-scoped
hunting proposals. The AI raises analyst throughput; it does not acquire
analytical authority.

1. AI output is a **proposal**. It is never a finding, never evidence of
   compromise and never an operational action.
2. A human analyst, other than the proposal's author, reviews every proposal
   before approval. AI is never a reviewer and never an approver.
3. Deterministic code — not the model — enforces schema, references, customer
   scope, lifecycle and quality gates. The model cannot relax a gate.
4. Inside one studio run, customer contexts are isolated. Multi-customer and
   global triage produce one isolated proposal per customer; only the shared
   evidence and the run identifier are common.

## Modes

| Mode | Input | Output |
| --- | --- | --- |
| Single customer | One claim bundle plus one authorized customer context | One proposal for that customer |
| Multi-customer | One claim bundle plus N selected authorized customers | N proposals, one per customer, one prompt per customer |
| Global triage | One claim bundle plus the analyst's authorized customer list | A ranked shortlist of authorized customers with relevance, impact and feasibility states; the analyst selects which ones get a proposal |

Global triage is a selection surface, not a bulk generator. It never runs a
proposal for a customer the analyst did not select, and it never reveals a
customer the analyst cannot access.

## Inputs the generator may see

The generator consumes only the M4 assessment bundle
(`docs/cyberjab/spec-m4-assessment.md`, "AI-facing read contract") and a
customer context snapshot assembled by deterministic code.

| Input | Source | Sent to an external model |
| --- | --- | --- |
| Claim id and proposition (five normalized fields) | M4 bundle | Yes, as data; values are provider-derived, so each is delimited, labelled and length-capped |
| Admiralty pair of the newest version (present only when that version is `ACCEPTED`; no fallback to an older version), confidence, assessment version, `origin_changed` | M4 bundle | Yes |
| Counting-effective origin key and `proposition_independent_lines` | M4 bundle | Yes |
| Evidence id and `evidence_state` | M4 bundle | Id only |
| Claim and assessment review state, including `NEEDS_EVIDENCE` | M4 bundle | Yes, as a state |
| Reason for every missing claim (`PROPOSED`, `REJECTED`, `SUPERSEDED`, `UNKNOWN`) | M4 bundle `missing[]` | Yes, as a code |
| Active PIR id, revision, question, priority | M2 | Yes |
| Industry, subindustry, geography, technology classes | M1/M2 | Only under the approved egress policy |
| Inventory revision id, telemetry availability, retention | M2 | Yes, as capability flags |
| Relevance dimensions, business impact and `assessment_overall` | M2/M4 | Yes |
| Exposure context | Optional provider contract below | Only under the approved egress policy |
| Analyst rationale, review notes, provider title, summary, body, `fields_json` | M2/M3/M4 free text | **Never** |
| Customer name, contacts, internal identifiers | M1 | **Never**; a per-run opaque token replaces the customer id in prompts |

The bundle excludes free analyst text by construction. The proposition values it
does carry are provider-derived strings, so the prompt builder passes them as
separately delimited data fields, each truncated to a fixed per-field length cap
recorded in the prompt template version, and never concatenates them into
instruction text. `origin_key` is workforce-entered provenance text and is
delimited, labelled and length-capped the same way; an origin key that names a
customer is governed by the egress policy, not by the allowlist alone. The
prompt builder uses an allowlist, not a deny-list, so a new M2/M3 field cannot
leak into a prompt by default.

A tombstoned claim is reported as `UNKNOWN`, by design: M3's takedown purges the
claim rows, so a purged claim is indistinguishable from one that never existed
and M5 must not infer existence from the absence. `assessment=null` with
`assessment_state` `UNRATED` or `NEEDS_EVIDENCE` is a valid item: it carries no
Admiralty pair and the generator treats the pair as unknown, reviewable and
never auto-rejected.

The bundle carries its own `digest` over `{schema_version, items, missing}`,
excluding `generated_at`. M5's input snapshot digest is that bundle digest
combined with the customer snapshot digest, so a claim that moves from `items`
to `missing` changes the input digest and M5 reports `STALE_INPUT`. M5 sends at
most 50 claim ids per call and batches a larger run.

## Hypotheses and their dimensions stay independent

A proposal records these as separate values. No dimension is derived from
another, averaged with another or converted into a single score:

1. Admiralty source reliability and information credibility (from M4).
2. Customer relevance (M2 dimensions plus `assessment_overall`).
3. Business impact (M4 fourth dimension).
4. Exposure context (optional external contract; `UNKNOWN` in the MVP).
5. Hypothesis confidence: the analyst's or generator's stated confidence in the
   hypothesis, with a rationale.
6. Validation feasibility: required telemetry versus available telemetry.

`UNKNOWN` and "cannot be judged" stay first-class. A hypothesis with unknown
credibility is reviewable, not rejected.

## Pipeline

```
claim bundle + customer snapshot
        |
        v
deterministic gate (eligibility, schema, scope)   --BLOCKED--> no proposal, audited
        |
        v
input snapshot (canonical JSON + digest: M4 bundle digest + customer snapshot digest)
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
AI challenge (structured critique)
        |
        v
human review (second analyst) --> APPROVED / NEEDS_EVIDENCE / DATA_GAP / REJECTED
```

Manual mode enters at `DRAFT` with `author_kind=ANALYST` and the same validation
and review path. Manual proposals are not exempt from gates.

## Deterministic quality gates

Verdicts are fixed codes. Only `BLOCKED` prevents persistence; the others persist
a proposal with an explicit state.

| Code | Verdict | Meaning |
| --- | --- | --- |
| `SCHEMA_INVALID` | `BLOCKED` | Missing field, unknown field, wrong type or over-length value |
| `EVIDENCE_REF_UNKNOWN` | `BLOCKED` | A claim, assessment, PIR or inventory reference is not in the input snapshot |
| `CUSTOMER_SCOPE_DENIED` | `BLOCKED` | Customer id is not authorized for this analyst, or the snapshot is for another customer |
| `PROPOSITION_DUPLICATE` | `BLOCKED` | An open hypothesis for the same customer and proposition key already exists |
| `STALE_INPUT` | `BLOCKED` | Snapshot digest no longer matches the current accepted inputs |
| `TELEMETRY_MISSING` | `DATA_GAP` | Required telemetry is absent or unverified; the hypothesis stays visible with the gap |
| `CREDIBILITY_UNKNOWN` | `NEEDS_EVIDENCE` | `F`, `6`, uncorroborated or contradictory intelligence; caveats required, never an automatic rejection |
| `PIR_NOT_ACTIVE` | `NEEDS_EVIDENCE` | The cited PIR is not active; alignment is unknown |
| `FALSIFIABILITY_INCOMPLETE` | `NEEDS_EVIDENCE` | No expected observation, no weakening condition or no contradiction condition |
| `RELEVANCE_NOT_MATCHED` | `NEEDS_REVIEW` | The analyst must confirm or reject; the system does not reject on relevance alone |

Rules:

1. A gate never rejects intelligence because credibility is unknown or evidence
   is contradictory. Those cases produce `NEEDS_EVIDENCE` with named caveats.
2. `BLOCKED` is a defect or an authorization failure, not an analytical judgment.
3. Every gate result is persisted with the proposal and shown in the UI.
4. Gate logic is pure and table-driven, with its own tests and no model call.

## AI authoring rules

1. Reuse the existing MANTIS provider abstraction (`AIProvider.generate`) and the
   existing AI settings. Do not add a second provider framework.
2. The default generator is a deterministic mock provider driven by synthetic
   fixtures. A real model is enabled only by an owner-approved egress policy and
   a separate configuration flag; the flag defaults to mock and refuses to start
   in `llm` mode without the approval marker.
3. Output is strict JSON with `additionalProperties: false`, a fixed schema
   version and size caps. Markdown, prose wrappers and code fences are rejected.
4. Every proposal stores the provider id, model id, prompt-template version,
   input digest, output schema version, run status, token counts and duration. It
   does **not** store the rendered prompt.
5. Prompt text labels all claim, PIR and inventory values as data, never
   instructions. Provider text is not included at all.
6. The generator cannot write outside the hypothesis tables, cannot change
   Admiralty records, cannot change relevance, cannot approve, cannot close and
   cannot trigger a hunt.
7. The UI labels every AI proposal "AI proposal — not verified" until a human
   approves it.
8. Temperature, retries and provider fallbacks are explicit settings; a failed or
   timed-out run leaves no partial proposal and writes one `deny` audit row.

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
explicit analyst waiver with a note. Reviewers see the critique next to the draft.

## Data model (shape only)

All tables live in `backend/customer_private/context.db`. Every table carries
`customer_id NOT NULL`; a row without an authorized customer cannot exist.

| Table | Purpose | Mutability |
| --- | --- | --- |
| `hypotheses` | identity, customer, proposition key, current state and current revision pointer | mutable state, append-only journal beside it |
| `hypothesis_revisions` | one immutable version of statement, observations, alternatives, weakening conditions, gaps and confidence rationale | append-only |
| `hypothesis_evidence_refs` | claim, assessment and origin ids with versions and input digest | append-only |
| `hypothesis_context_refs` | PIR revision, inventory revision, relevance assessment, business impact and exposure context state | append-only |
| `hypothesis_challenges` | structured critique per revision and run | append-only |
| `hypothesis_reviews` | review journal (from/to, decision, reason, actor, request id) | append-only |
| `generation_runs` | mode, provider, model, prompt version, input digest, schema version, status, tokens, duration | append-only |

Proposal state is derived from the review journal, as M2/M4 derive review state.
Immutability is enforced by triggers; state transitions are checked in
`BEGIN IMMEDIATE`.

## Isolation

1. Authorization is checked server-side on every route from the existing M2
   grant; a foreign, malformed or missing customer returns the uniform `404`.
2. One prompt contains exactly one customer context. Multi-customer mode loops
   sequentially or in parallel over authorized customers, one snapshot each.
3. The shared store is read through the existing one-directional seam. The
   hypothesis store never writes to `intel.db`.
4. A global triage response lists only customers the analyst can access, with the
   same identifiers the M2 list already returns.
5. Tests use at least two synthetic customers and assert that a proposal, its
   challenge, its refs and its history never cross the boundary.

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

`DRAFT → UNDER_REVIEW → APPROVED → VALIDATION_PENDING →
VALIDATION_IN_PROGRESS → CONFIRMED / NOT_OBSERVED / INCONCLUSIVE → CLOSED`

plus `NEEDS_EVIDENCE`, `DATA_GAP` and `REJECTED` as explicit states. Transitions
are table-driven, audited and refuse a stale `from_state` with `409`.
`NOT_OBSERVED` means "not seen in the examined scope"; the card says so.

AI-specific rules:

- an AI proposal starts `DRAFT` and cannot skip `UNDER_REVIEW`;
- the author (human or run) can never review its own proposal;
- a new revision resets review to `DRAFT`;
- a challenge or gate change invalidates an approval in progress, never an
  already approved revision;
- every state change writes one audit row with identifiers and codes, no text.

## Slices

Each slice is one PR, one worktree, its own tests, and no merge before green.
Every slice is demoable on its own.

| Slice | Delivers | Depends on |
| --- | --- | --- |
| M5.1 | Hypothesis domain model, immutable revisions, evidence/context refs, lifecycle journal, audit — API only, manual authoring | M4 merged |
| M5.2 | Deterministic quality and feasibility gates, verdict codes, duplicate and stale-input detection — no model | M5.1 |
| M5.3 | Manual Hypothesis Studio for one customer: draft, challenge fields, feasibility, submit for review, history | M5.2 |
| M5.4 | AI Hypothesis Generator: input snapshot, mock provider, strict schema, generation runs, persisted `author_kind=AI` proposals, egress flag | M5.2 |
| M5.5 | AI Hypothesis Challenge: structured critique, waiver, reviewer display, gate wiring | M5.4 |
| M5.6 | Multi-customer and global triage: authorized shortlist, N isolated runs, comparison view | M5.4 |
| M5.7 | Independent analyst review and history: second-analyst approval, diff, audit, review queue | M5.3, M5.4, M5.5 |

Order: M5.1 → M5.2. Then M5.3 and M5.4 in parallel. M5.5 after M5.4. M5.6 after
M5.4. M5.7 last. M5.3 and M5.4 touch different files but share the hypothesis
read model; the contract is frozen in M5.1/M5.2.

Manual mode is a complete path after M5.3. AI mode is a complete path after
M5.5. The epic is not accepted until M5.7 lands and both paths pass the same
review gate.

## Compatibility with M4

M4 changes required before M5.4 starts:

1. The AI-facing assessment bundle, its `schema_version`/`digest` contract and
   its `missing[]` reasons (M4.6). The bundle is a function —
   `assessment_bundle(store, claim_ids)` in `backend/shared_intel.py` — and
   M5's generator calls that function directly; the HTTP route is only a
   wrapper. M5 never re-implements the projection and never calls its own
   HTTP surface. The bundle carries a top-level `digest` over
   `{schema_version, items, missing}` excluding `generated_at`; M5's input
   snapshot digest composes it, so a claim that moves from `items` to `missing`
   changes the digest and M5 reports `STALE_INPUT`. The 50-id cap applies to the
   function as well as the route, so M5 batches a larger run.
2. The explicit rule that `F`/`6`, low reliability and contradictory evidence do
   not block acceptance or cause automatic rejection.
3. The reservation of `author_kind=AUTOMATION` for a future approved spec; M5
   writes hypotheses, not ratings.

Everything else in M4 stays as specified. Cross-version claim review reset stays
in M4; M5 detects the resulting digest change as `STALE_INPUT` and requires a
human re-review instead of silently rewriting an approved hypothesis.

## Egress policy gate

| Mode | Default | Requirement |
| --- | --- | --- |
| `mock` | Yes | None; synthetic fixtures only |
| `llm` | No | Owner-approved written egress policy, provider contract and data-processing terms, allowlisted fields, retention decision, audit of each run |

Enabling `llm` requires a configuration marker that references the approved
policy document, not just a checkbox. The service refuses to start in `llm` mode
when the marker is absent or the policy version is unknown. Customer names,
contacts, analyst free text and raw provider content are never eligible for
egress, in either mode.

## Out of scope

No autonomous hunt execution, no QRadar API or AQL, no offensive action, no
credential acquisition, no report export (M6), no DRAPE or Athar dependency, no
new provider framework, no customer-facing surface, no model-authored Admiralty
ratings, and no model approval of any object.

## Open questions for the owner

1. Who may trigger AI generation: any analyst with the customer grant, or only a
   lead? Recommendation: any granted analyst, with generation runs audited.
2. May AI ever propose an Admiralty rating? Recommendation: no in M5; ratings
   stay human-authored.
3. Which customer fields may leave the perimeter under the egress policy:
   industry and technology classes only, or also geography and business context?
   Recommendation: industry, subindustry and technology classes; geography and
   business context stay local until the policy says otherwise.
4. Is an AI challenge mandatory before `UNDER_REVIEW`? Recommendation: mandatory,
   with a recorded analyst waiver for cases where the provider is unavailable.
5. Is the rendered prompt retained for audit? Recommendation: no; store the
   template version, input digest and output only.

## Epic acceptance

1. A manual proposal and an AI proposal for the same inputs both pass the same
   deterministic gates and the same independent review.
2. No AI output can be persisted unless it validates against the strict schema
   and every reference exists in the input snapshot.
3. Unknown credibility, contradiction or missing telemetry yields
   `NEEDS_EVIDENCE`/`DATA_GAP`, never an automatic rejection.
4. Two customers on one shared bundle receive isolated proposals; neither prompt
   nor response contains the other customer.
5. Every AI proposal is reproducible from fixture inputs in mock mode and carries
   provider, model, prompt version and digest.
6. An AI proposal cannot be approved by its run, its requester or a single
   analyst acting alone.
7. Every transition writes one audit row with identifiers, codes and no text.
8. The full M1–M4 suites pass unchanged.

## Skill note

The repository's `to-spec` and `to-tickets` skills are owner-invoked
(`disable-model-invocation: true`). This document follows their shape but does
not claim to run them. After owner approval, the owner can invoke `/to-spec` and
`/to-tickets`, or PM can create the seven slices in Linear with the blocking
edges above.
