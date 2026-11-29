# M4 — Intelligence assessment

Status: revised specification after two independent reviews. The review findings
and their resolutions are recorded in `docs/cyberjab/m4-review-closures.md`. No
implementation, no provider call, no model call and no merge is included in this
branch. This document does not approve delivery, a migration or a deployment.

## Scope

M4 adds the assessment layer on top of the merged M2 and M3 stores:

- two independent Admiralty scales — source reliability `A`–`F` and information
  credibility `1`–`6` — plus a separate analyst confidence and rationale, stored
  append-only with a version, an author, a derived review state and audit;
- an origin model keyed to evidence **identity**, and a lineage-aware
  corroboration count that reports the number of **distinct origins**, not the
  number of claims, reports or providers;
- business impact as a fourth customer relevance dimension, recorded next to
  the three M2 dimensions without re-implementing M2 arithmetic;
- a review queue for proposed ratings, proposed origin assignments and
  machine-extracted claims, with permitted transitions, reasons, audit and a
  self-review ban;
- a customer-scoped read of recorded relevance assessments;
- one machine-readable projection — the assessment bundle — that M5's generator
  consumes instead of stitching its own view.

M4 depends on M2 and M3 as merged into `main`:

| Depends on | What M4 reuses | Evidence |
| --- | --- | --- |
| M2 customer context | customer grant, capability, audit, inventory revision, PIR revision, `relevance_assessments` | `backend/customer_context.py:18-29`, `:161-168`, `:1315-1367` |
| M2 rules | inventory-missing/stale forcing, telemetry downgrade, reason-code order, recorded vs effective | `docs/cyberjab/spec-m2-customer-context-pir.md:432-488` |
| M3 shared evidence | `evidence_records`, `evidence_claims`, `shared_audit`, tombstone, provider scoping | `backend/shared_intel.py:191-206`, `:1087-1189`, `:1385-1415` |
| M3 HTTP boundary | `workforce` dependency, `SharedIntelError` mapping, `no-store`/`X-Request-ID` middleware | `backend/shared_intel_routes.py:39-70`, `backend/customer_registry_routes.py:34-46` |
| M3 relevance slice | `POST/GET /customers/{id}/evidence/{eid}/relevance`, the `evidence_provenance` seam | `backend/customer_context_routes.py:227-233`, `:393-403` |

Product-spec M4 acceptance is "Independent ratings, scoped relevance,
feasibility and lineage-aware corroboration"
(`docs/cyberjab/product-spec.md:25`). The shared boundary already names "source
and claim assessments" as shared objects
(`docs/cyberjab/security-model.md:24`); M4 is the first implementation of that
row.

M4 takes two of the three deferrals M3 recorded: Admiralty ratings and analyst
claim acceptance (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:19-24`,
`:263-268`). The third, cross-version claim deduplication, stays out of M4; its
new owner is named in open question 3.

Out of scope: hypothesis authoring and Hypothesis Studio (M5), any LLM or model
call, automated proposal generation, live provider calls, live QRadar API, AQL,
DRAPE, Athar, report export (M6), validation outcomes, a scheduler, a customer
portal and any non-additive change to M1/M2/M3 tables.

## Terminology

The glossary definitions apply unchanged. M4 adds these implementation terms.

**Admiralty assessment** — one recorded judgment of a shared artifact: a source
reliability code, an information credibility code, an analyst confidence and a
rationale. It is a proposal until a second workforce user accepts it.

**Source reliability (`A`–`F`)** — an assessment of the provenance root that
produced the artifact, on this ordinal scale:

| Code | Meaning |
| --- | --- |
| `A` | Completely reliable. No doubt about authenticity, trustworthiness or competence; a history of complete reliability. |
| `B` | Usually reliable. Minor doubts; a history of valid information most of the time. |
| `C` | Fairly reliable. Doubts; has provided valid information in the past. |
| `D` | Not usually reliable. Significant doubts; valid information only infrequently. |
| `E` | Unreliable. Lacks authenticity, trustworthiness or competence; invalid information in the past. |
| `F` | Reliability cannot be judged. No basis for an evaluation. |

**Information credibility (`1`–`6`)** — an assessment of this artifact's content,
independent of the source code:

| Code | Meaning |
| --- | --- |
| `1` | Confirmed. Corroborated by an independent origin, or consistent with established information and internally coherent. |
| `2` | Probably true. Not corroborated, but logical and consistent with established information. |
| `3` | Possibly true. Not corroborated, plausible, but not consistent with established information. |
| `4` | Doubtful. Not corroborated and in tension with established information, but not impossible. |
| `5` | Improbable. Contradicted by established information or internally incoherent. |
| `6` | Truth cannot be judged. No basis for an evaluation. |

**Analyst confidence** — `LOW`, `MODERATE` or `HIGH`: how confident the analyst
is in the assessment they recorded. It is not the credibility code, not a
probability and not a multiplier.

**Evidence identity** — `(provider_id, object_type, external_id)`, the tuple that
stays the same across content versions of one provider object. `evidence_records`
is unique on that tuple plus `version` (`backend/shared_intel.py:196`).

**Origin** — the provenance root of an evidence identity: the entity from which
the report ultimately comes, not the surface that delivered it. One origin is
one line of reporting however many messages, dossiers, claims or provider
surfaces repeat it.

**Counting-effective origin** — the newest accepted assignment for an identity,
else the seeded provider origin. Only this value enters the count.

**Independent lines** — the count of distinct counting-effective origins that
currently support a proposition through accepted claims. It is a count, never a
probability, never normalized and never a score.

**Proposition** — the existing claim key: `subject_type`, `subject_value`,
`predicate`, `object_type`, `object_value`
(`backend/shared_intel.py:199`). Two claims assert the same proposition when all
five fields match after the M3 normalization.

**Business impact** — an assessment of whether a proposition, if true, matters
to this customer's business: assets, processes, revenue, obligations or safety.
It is a fourth relevance dimension, not a severity, not a threat score and not
derived from industry or event volume.

**Refusal code** — the machine-readable reason on a `4xx` refusal, returned in
the body and written to `shared_audit.detail_code`. It is not the analytical
`reason_code` of a review journal row.

### What the codes are not

1. `A`–`F` and `1`–`6` are ordinal labels, not intervals and not probabilities.
   `B` is not "80 % reliable" and `2` is not "70 % likely".
2. M4 never averages, sums, multiplies, ranks numerically, converts to
   percentages or otherwise aggregates Admiralty codes. There is no composite
   "intelligence score" and no numeric conversion.
3. The two scales are independent. A reliable source can carry doubtful
   information (`A4`) and an unreliable source can carry confirmed information
   (`E1`). Neither code implies the other.
4. `F` and `6` mean "cannot be judged", not "bad". They are not `E` or `5`.
5. A code is a human judgment. M4 never derives `1` from the corroboration
   count, never derives a reliability code from the provider, and never maps
   provider `confidence`, `severity`, `rarity` or `trend` values to a code.
   Those remain provider values (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:417-418`).
6. `UNKNOWN` is not an Admiralty code. A missing rating is "not assessed", not
   `F6`.

## Data model

### Store placement and scoping decision

Ratings, reviews, origins and lineage concern **shared** evidence, so they live
in the M3 shared store `backend/cyberjab_shared/intel.db`. Business impact and
the customer list concern **customer** relevance, so they live in the M2 store
`backend/customer_private/context.db`. No table is added to the workforce store
or to `registry.db`.

The scoping decision is explicit:

- Admiralty assessments, reviews, origins and assignments are
  **evidence-scoped and shared**. They carry no customer id and are visible to
  every active workforce session, exactly as M3 evidence is
  (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:179-181`).
- Business impact is **customer-scoped**, because it is a judgment about one
  customer's business and is stored with that customer's relevance assessment.
- The shared store never reads `context.db`. The customer store may read shared
  evidence through the existing `evidence_lookup` seam
  (`backend/customer_context_routes.py:227-233`). This keeps the one-directional
  dependency M3 established (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:558-562`).

Consequence: a review queue cannot be filtered by customer. The reason and the
replacement read are in [Review queue](#review-queue-and-filters).

### `intel.db` additions

All statements are additive `CREATE TABLE/INDEX/TRIGGER IF NOT EXISTS` added to
the existing `SCHEMA` list (`backend/shared_intel.py:191-206`). `SCHEMA_VERSION`
stays `1` (`backend/shared_intel.py:36`).

#### `evidence_origins`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `origin_key` | TEXT | NOT NULL, UNIQUE, 3–200 chars, `^[a-z0-9][a-z0-9._:-]{2,199}$` |
| `origin_kind` | TEXT | `PROVIDER`, `PRIMARY_SOURCE`, `VENDOR_REPORT`, `COMMUNITY`, `UNKNOWN` |
| `label` | TEXT | NOT NULL, 1–300 chars, analyst-visible name |
| `created_at`, `created_by` | TEXT | NOT NULL |

One seeded row: `origin_key='provider:threadlinqs'`, kind `PROVIDER`,
label `Threadlinqs Intelligence`, `created_by='system'`,
`created_at=now()`, written with `INSERT OR IGNORE` during store initialization
beside the existing provider seed (`backend/shared_intel.py:609-631`). No origin
row holds provider text.

`origin_key` is lowercased and trimmed before insert. It is authored by an
analyst or seeded; it is never built from provider text and never resolved from
a URL. A trigger fixes `id`, `origin_key`, `origin_kind` and `label` after
insert. A mislabelled origin is not edited: it stops being assigned, and its
history keeps what was decided when it was.

Reusing an existing `origin_key` with a different `origin_kind` or `label` is
`409 ORIGIN_KEY_CONFLICT`; identical values reuse the stored row. Silently
keeping or silently overwriting a label would make the lineage wrong in a way
no later write can repair.

If the seeded row is missing at read time the request fails closed with
`503 ORIGIN_SEED_MISSING`. An origin is never `null` in a response, so the
digest can never depend on database repair history.

#### `evidence_origin_assignments`

Keyed by evidence **identity**, not by record id: a provider content update
inserts a new `evidence_records` row with a new id and the same identity, and a
lineage root does not change because the text changed.

| Column | Type | Constraints |
| --- | --- | --- |
| `sequence` | INTEGER | PRIMARY KEY AUTOINCREMENT; the journal order |
| `id` | TEXT | NOT NULL, UNIQUE, UUID |
| `provider_id` | TEXT | NOT NULL, part of the identity |
| `object_type` | TEXT | NOT NULL, part of the identity |
| `external_id` | TEXT | NOT NULL, part of the identity |
| `origin_id` | TEXT | NOT NULL, FK `evidence_origins(id)` |
| `note` | TEXT | NOT NULL, 1–1000 chars: why this identity traces to this origin |
| `supersedes_id` | TEXT | NULL, FK `evidence_origin_assignments(id)` |
| `created_at`, `created_by` | TEXT | NOT NULL |

Index `(provider_id, object_type, external_id, created_at DESC, id)`. `rowid`
may not appear in an index; ordering uses the explicit `sequence` column, which
survives `VACUUM` (an implicit `rowid` on a table with a text primary key does
not). The tuple must belong to an existing `evidence_records` row of the
installation's provider; it is validated in the service, not by a FK, because
the tuple is not unique on its own. Triggers reject `UPDATE` and `DELETE` (append-only) and reject an
insert whose `supersedes_id` names an assignment of another identity.

SQLite cannot express "exactly one effective assignment" as a constraint, so the
service enforces it inside `BEGIN IMMEDIATE`: the new row must name the current
newest assignment of that identity, or be the first for it; anything else is
`409`.

**Effective origin** is derived, never stored, and has two readings because an
assignment is a proposal:

- **Counting-effective** — the newest `ACCEPTED` assignment for the identity,
  else the seeded provider origin. Only this value enters `independent_lines`
  and the rating created against it.
- **Display-effective** — the newest assignment whatever its review state,
  returned with that state so a reader sees a pending correction.

A `PROPOSED` or `REJECTED` assignment never changes the count, so one analyst
cannot manufacture a line: a second actor is required exactly as for a rating.
An origin row created together with an assignment that is never accepted is
simply unused.

An assignment may only be proposed while at least one record of the identity is
`ACTIVE` and not tombstoned; otherwise `409 SUBJECT_NOT_CURRENT`. A tombstoned
identity is `404`, like an unknown one.

#### `admiralty_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `evidence_record_id` | TEXT | NULL, FK `evidence_records(id)` |
| `claim_id` | TEXT | NULL, opaque text, validated in the service |
| `origin_id` | TEXT | NOT NULL, FK `evidence_origins(id)`: the counting-effective origin at creation, server-set |
| `version` | INTEGER | NOT NULL, ≥ 1, monotonic per target |
| `source_reliability` | TEXT | NOT NULL, `A`–`F` |
| `information_credibility` | TEXT | NOT NULL, stored as text `'1'`–`'6'` |
| `analyst_confidence` | TEXT | NOT NULL, `LOW`, `MODERATE`, `HIGH` |
| `rationale` | TEXT | NOT NULL, 1–2000 chars |
| `author_kind` | TEXT | NOT NULL default `ANALYST`; `ANALYST` or `AUTOMATION` |
| `supersedes_id` | TEXT | NULL, FK `admiralty_assessments(id)` |
| `created_at`, `created_by` | TEXT | NOT NULL |

Constraints:

- `CHECK((evidence_record_id IS NULL) != (claim_id IS NULL))` — exactly one
  target, the same shape M2 uses for relevance
  (`backend/customer_context.py:161`).
- **No foreign key on `claim_id`.** The M3 tombstone deletes claim rows with
  `PRAGMA foreign_keys=ON` (`backend/shared_intel.py:1405-1407`, `:646`), so a
  FK would make any rated claim un-tombstoneable: the delete would raise,
  roll back the whole takedown transaction and surface as `503`. M2 stores
  `relevance_assessments.claim_id` as plain text for the same reason
  (`backend/customer_context.py:161`).
- Partial unique indexes `(evidence_record_id, version)` where
  `evidence_record_id IS NOT NULL` and `(claim_id, version)` where
  `claim_id IS NOT NULL`.
- Triggers reject `UPDATE` and `DELETE`, reject a duplicate id, and reject a
  `supersedes_id` whose target type or target id differs from the new row.
- No `review_state` and no `reviewed_by` column: the review state is derived
  from `reviews`, as inventory state and PIR status are derived in M2.

Credibility is text, not an integer, so a value can never be summed or compared
numerically by accident. `author_kind` is server-set: M4 requests can only
produce `ANALYST`; a body that sends the field is `422`. `AUTOMATION` stays
reserved and unused: M5's generator consumes assessments and writes hypotheses,
not ratings ([AI-facing read contract](#ai-facing-read-contract-forward-compatibility-with-m5)).

`origin_id` records the origin the analyst was rating against. It is never
recomputed, because `source_reliability` is a judgment about that origin as it
was. If the counting-effective origin later changes, the rating is reported with
`origin_changed=true` and is not silently re-attributed.

#### `reviews`

One append-only journal for all three reviewable kinds.

| Column | Type | Constraints |
| --- | --- | --- |
| `sequence` | INTEGER | PRIMARY KEY AUTOINCREMENT; the journal order |
| `id` | TEXT | NOT NULL, UNIQUE, UUID |
| `assessment_id` | TEXT | NULL, FK `admiralty_assessments(id)` |
| `claim_id` | TEXT | NULL, opaque text, validated in the service |
| `assignment_id` | TEXT | NULL, FK `evidence_origin_assignments(id)` |
| `from_state` | TEXT | NOT NULL, `PROPOSED`, `ACCEPTED`, `REJECTED`, `NEEDS_EVIDENCE` |
| `to_state` | TEXT | NOT NULL, same set, `to_state != from_state` |
| `reason_code` | TEXT | NULL; `INSUFFICIENT_SOURCE`, `SINGLE_ORIGIN`, `CONTRADICTED`, `OUTDATED`, `NOT_RELEVANT` |
| `note` | TEXT | NULL, 1–2000 chars when set |
| `actor_id` | TEXT | NOT NULL, workforce UUID |
| `request_id` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

Constraints: exactly one of `assessment_id`, `claim_id` and `assignment_id` is
set; an index on each subject column; triggers reject `UPDATE`, `DELETE` and
`from_state = to_state`. No column stores provider text.

Ordering is by `sequence`, not `created_at`: an autoincrement column is
monotonic for an append-only table and survives `VACUUM`, so two reviews written
in the same millisecond still have one deterministic winner. `created_at` is
display metadata only. `shared_audit` already uses a declared `sequence` for the
same reason.

**Effective review state** is derived: the `to_state` of the newest `reviews`
row for the subject, else `PROPOSED`. For claims the M3 column
`evidence_claims.review_state` stays the *recorded insert state*
(`backend/shared_intel.py:199`); M4 never updates it, and every response returns
both `recorded_review_state` and `review_state`.

An imported claim has **no workforce author**: `evidence_claims` has no author
column and M3 has no analyst claim-creation route, so `author_id` is `null` for
a `CLAIM` subject and the self-review ban cannot apply to it. Any active
workforce actor, including the one who ran the import, may review a claim. A
rating and an origin assignment do have `created_by` and keep the ban.

`reason_code` is the analytical reason of a review. Refusals are not journal
rows and carry a separate `refusal_code` (see [Refusals](#refusals-and-audit)),
so the two enums never collide.

### `context.db` additions

One table, additive, in the existing `SCHEMA` list
(`backend/customer_context.py:122-169`).

#### `business_impact_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `assessment_id` | TEXT | PK, FK `relevance_assessments(id)` |
| `business_impact` | TEXT | NOT NULL, `MATCHED`, `PARTIALLY_MATCHED`, `NOT_MATCHED`, `UNKNOWN` |
| `business_element` | TEXT | NOT NULL, `ASSET_CLASS`, `PROCESS`, `REVENUE`, `OBLIGATION`, `SAFETY`, `NONE` |
| `rationale` | TEXT | NOT NULL, 1–2000 chars |
| `created_at`, `created_by` | TEXT | NOT NULL |

`business_element` must not be `NONE` when `business_impact` is `MATCHED`,
`PARTIALLY_MATCHED` or `NOT_MATCHED`: every non-unknown judgment names the
element it judged. It must be `NONE` when the value is `UNKNOWN`
(`422 BUSINESS_ELEMENT_REQUIRED` otherwise). This is the checkable form of "name
the business element you judged": applicability and impact are different
judgments (`docs/cyberjab/spec-m2-customer-context-pir.md:432-488`), and an
unqualified "not relevant" is not an assessment.

Triggers reject `UPDATE` and `DELETE`, and reject a second row for one
assessment. The row is written in the same transaction as the relevance row it
belongs to; a failure writes neither.

Existing M2 and M3 relevance rows keep no business impact row. Their effective
business impact is `UNKNOWN` with `reason_code=BUSINESS_IMPACT_UNRECORDED`, and
no existing row is rewritten. This is why no version bump and no backfill is
needed.

Business impact is never edited: a correction is a new relevance assessment
that supersedes the previous one, and the old row stays readable on the
superseded assessment.

### Additive migration and schema versions

| Store | Change | Version | Existing dev databases |
| --- | --- | --- | --- |
| `intel.db` | four tables, indexes, triggers, one seeded origin | stays `1`; `_apply_schema` already runs on every open (`backend/shared_intel.py:621-631`) | objects appear on the next open; rows are untouched; no reimport, no rewrite |
| `context.db` | new table and triggers | stays `1`; `_apply_schema` runs on every open (`backend/customer_context.py:242-273`) | objects appear on the next open; the upgrade path writes exactly one `schema.ensure` audit event, a fresh database writes `context.schema.initialize` and none |

No `user_version` bump, no downgrade path and no data migration. Rolling back
M4 means restoring the previous `intel.db` and `context.db`; M1, M2 and M3 rows
are unaffected. A future destructive change needs a new version and an
owner-approved plan, as M2 already requires
(`docs/cyberjab/spec-m2-customer-context-pir.md:677-698`).

`_ensure_schema` in `customer_context.py:267-273` currently adds only
`SCOPE_COLUMNS` with `ALTER TABLE`, and only on the `user_version != 0` branch.
M4 does not extend that loop: the new table is created by
`CREATE TABLE IF NOT EXISTS` in `SCHEMA`, which `_apply_schema` already
executes on every open.

## Rules

These rules are normative and each has a test.

### Admiralty applied to an evidence record

1. A rating names exactly one evidence record (`evidence_record_id`) or one
   claim (`claim_id`); the target must belong to provider `threadlinqs`.
2. The evidence record must be `is_current=1`, `state='ACTIVE'` and not
   tombstoned. `LOCKED` is refused with `409 SUBJECT_NOT_CURRENT`; a tombstoned
   target is `404`, exactly like an unknown id, so a takedown leaves no
   existence oracle. An unknown or malformed id is `404`.
3. `source_reliability` describes the record's counting-effective origin, not
   the provider's self-description. A rating never copies, translates or rounds
   a provider field.
4. The pair is stored as two independent values. There is no combined code
   column, no "Admiralty string" parser and no ordering between pairs.
5. A rating is a proposal from creation. Acceptance makes it usable as an
   assessment input; a rating never adds a corroboration line — lines come from
   accepted claims.
6. Version 1 is the only version that may omit `supersedes_id`. Every later
   version must name the newest version of the same target; otherwise `409
   NOT_LATEST_VERSION`. A new version does not inherit review state and starts
   `PROPOSED`.
7. Only the newest version of a target may be reviewed. An older version stays
   readable but its review chain is frozen.
8. If the rated evidence record later stops being current, the rating stays
   readable (`200` on the detail read) and is reported with
   `evidence_current=false`; it cannot be reviewed and it does not contribute to
   any count. A tombstoned target is different: it is `404` on every route, and
   the row is read by nobody through the API.
9. Ratings are never deleted. A tombstone hides the target through the read
   rules above; the rating row and its audit stay in the store.
10. If the counting-effective origin of the identity changes after a rating was
    created, the rating is not rewritten. A rating response keeps the recorded
    `origin_key` the analyst judged against and adds `origin_changed=true`; the
    assessment bundle instead reports the identity's current counting-effective
    origin, so a bundle consumer always names the origin in force now and never
    a stale one. `origin_changed` is the same boolean in both places: it is
    false when the recorded origin still equals the current counting-effective
    one. M5's quality gate maps `origin_changed=true` to `NEEDS_EVIDENCE`.
    Re-rating is a new version.

### Admiralty applied to a claim

1. A claim rating rates the claim's content, not its evidence record. The claim's
   evidence record must satisfy the same current/active test.
2. `source_reliability` describes the counting-effective origin of the claim's
   evidence identity. Assignments are per identity; M4 has no claim-level origin
   and no table can override it.
3. Credibility at claim level and at record level may differ. M4 does not
   reconcile them, does not pick one, and does not prefer claim-level ratings in
   a count. Both are returned as recorded.
4. Claim ratings and claim reviews are separate: a rating is an opinion about
   the claim; a review is the accept/reject decision that makes the claim usable
   in corroboration. A claim can be accepted with no rating, and rated while
   still proposed.
5. Claim review is final for one claim row. A claim row belongs to one evidence
   version and a re-import with an unchanged content hash writes no new claim
   (`backend/shared_intel.py:1156-1161`), so a `REJECTED` claim stays rejected
   until the provider publishes a new version, which creates new `PROPOSED` rows.
   There is no re-open transition in M4; the UI states this instead of offering
   a dead button. Re-opening a rejection is open question 7.

### Origin and lineage

1. Every evidence identity has exactly one counting-effective origin.
2. An origin is a provenance root. A provider, a feed, a reseller, a blog that
   repeats a vendor report and a second dossier that rewrites the same report
   are one origin when they trace to the same root.
3. The default is the provider origin `provider:threadlinqs`. This is deliberate
   and conservative: with one provider, ten Threadlinqs dossiers are one line of
   reporting until two analysts record that they trace to different roots.
4. A distinct origin requires an assignment with a non-empty note that states the
   basis (for example a vendor attribution present in the dossier). The note is
   analyst text, not provider text, and the service does not parse the dossier to
   guess an origin.
5. An assignment is a proposal and starts `PROPOSED`. It becomes
   counting-effective only after a different workforce user accepts it.
6. Assignments are append-only and linear: the next assignment for an identity
   must supersede the current newest assignment. A correction is a new
   assignment, never an edit.
7. Origin keys are normalized to lowercase and trimmed. Two assignments with the
   same key share one origin and therefore one line.
8. Only the newest assignment is displayed; only the newest accepted assignment
   is counted. Superseded and rejected assignments stay readable as history.
9. A record that is tombstoned, not current, or `LOCKED` contributes no line. A
   tombstoned identity is `404` for a new assignment, like an unknown one; an
   identity whose records are all `LOCKED` or superseded is `409
   SUBJECT_NOT_CURRENT`.

### Independent line count

For a proposition `P` (the five claim key fields):

1. Consider current, `ACTIVE`, non-tombstoned evidence records of this
   installation's provider.
2. For each record, consider only the claims on its **current version** whose
   proposition equals `P` and whose effective review state is `ACCEPTED`.
3. Collect the counting-effective origin of each such record's identity; the
   count is the number of **distinct origins**, not the number of claims,
   records, versions or providers.
4. A record whose identity has no accepted assignment is at the seed origin, so
   its line is one, not zero.
5. Ratings, credibility, confidence, severity, provider values, business impact
   and dates never affect the count.
6. The response reports `basis=DISTINCT_ORIGINS`, the origins with at most 10
   evidence ids each and a `truncated` flag, and the excluded counts with their
   unit (`claims_not_accepted`, `claims_on_superseded_records`). It contains no
   title, summary, body, fields or rationale.
7. The count is capped at 100 lines with `truncated=true`; a cap is reported, not
   hidden.
8. Because claim review is per claim row, an evidence update creates new claim
   rows that start `PROPOSED`, so the count can drop until the new rows are
   reviewed. This is deliberate: the analyst accepted an assertion about a
   specific content version. Cross-version carry-forward is open question 3, not
   an implicit behaviour.
9. Origins survive a version bump, because an assignment is keyed to the
   identity; ratings do not, because a rating is a judgment about specific
   content. The two behaviours are tested separately.

### Customer relevance for an assessment

M4 does not re-implement M2. Two existing routes gain the same optional body
fields and the same response fields:

- `POST /customers/{customer_id}/evidence/{evidence_id}/relevance` (M3, an
  evidence target);
- `POST /customers/{customer_id}/pirs/{pir_id}/relevance` (M2, which already
  accepts a `claim_id`).

Both gain:

- body `business_impact` — optional; one of the four relevance values;
- body `business_element` — required with `business_impact`; the closed enum
  above;
- body `business_impact_rationale` — required with `business_impact`, 1–2000
  chars;
- response `business_impact` — `{recorded, effective, reason_code}`;
- response `assessment_overall`.

`reason_codes` is **not** changed. The unrecorded-impact gap lives in
`business_impact.reason_code`, so every existing M2/M3 response and assertion
keeps its exact value.

Rules:

1. The three M2 dimensions, the M2 forcing rules, the M2 reason-code order and
   the M2 `overall` stay exactly as merged. M4 reads the M2 `overall` and never
   recomputes it.
2. Business impact is a fourth, independent judgment. It is not gated on
   inventory and it is not downgraded by missing or stale inventory: a customer
   can care about a proposition without having telemetry for it.
3. `business_impact` needs a rationale in every case, including `UNKNOWN` (why it
   is unknown). Without a row, the effective value is `UNKNOWN`,
   `business_element=NONE` and the code is `BUSINESS_IMPACT_UNRECORDED`.
4. Applicability answers "does this touch the PIR or the customer's scope as
   evidenced"; business impact answers "if this is true, what happens to assets,
   processes, revenue, obligations or safety". They are answered separately and
   are not derived from each other.
5. `assessment_overall` is derived at read time, from the M2 **effective**
   `overall` and the recorded business impact:

   | M2 effective `overall` \ business impact | `MATCHED` | `PARTIALLY_MATCHED` | `NOT_MATCHED` | `UNKNOWN` |
   | --- | --- | --- | --- | --- |
   | `MATCHED` | `MATCHED` | `PARTIALLY_MATCHED` | `PARTIALLY_MATCHED` | `UNKNOWN` |
   | `PARTIALLY_MATCHED` | `PARTIALLY_MATCHED` | `PARTIALLY_MATCHED` | `PARTIALLY_MATCHED` | `UNKNOWN` |
   | `NOT_MATCHED` | `NOT_MATCHED` | `NOT_MATCHED` | `NOT_MATCHED` | `UNKNOWN` |
   | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` | `UNKNOWN` |

   The two surprising cells are deliberate: `MATCHED` with
   `business_impact=NOT_MATCHED` is `PARTIALLY_MATCHED`, because the customer's
   context matches but the consequence does not; and `NOT_MATCHED` applicability
   dominates every non-unknown impact.
6. `assessment_overall` is a derived label, not immutable history. The recorded
   judgment of record is the business impact row plus the M2 recorded
   dimensions; when inventory or the PIR moves, the derived label may move while
   `recorded` does not. Responses expose both.
7. The customer-scoped list of assessments is `GET
   /customers/{customer_id}/assessments`. It reads recorded relevance rows and
   their business impact; it writes nothing and reviews nothing.
8. M5's relevance gate reads `assessment_overall`, not applicability alone.

### UNKNOWN and inventory revision

1. Missing, unverified or stale inventory keeps forcing applicability and
   telemetry feasibility to `UNKNOWN` with the M2 codes; M4 adds no override and
   no exception (`docs/cyberjab/spec-m2-customer-context-pir.md:436-441`).
2. A missing inventory therefore makes `assessment_overall=UNKNOWN` even when
   business impact is `MATCHED`, because the M2 `overall` is already `UNKNOWN`.
3. `NOT_MATCHED` is never produced from absent data. The only source of
   `NOT_MATCHED` is an analyst judgment backed by a rationale, and for
   applicability M2's verified-inventory condition still applies.
4. The assessment list at customer level returns `inventory_revision_id` and the
   derived `inventory_revision_state` per item, so a reader sees which inventory
   the judgment used and whether it is now `MISSING`, `VERIFIED`, `STALE` or
   `SUPERSEDED`.
5. A PIR that is not active still forces `pir_alignment=UNKNOWN` with
   `PIR_NOT_ACTIVE`; business impact is unaffected, and `assessment_overall`
   becomes `UNKNOWN` through the M2 `overall`.

## Lifecycle

Three subjects share one state machine: an Admiralty assessment, a claim and an
origin assignment.

| From | Decision | To | Allowed | Conditions |
| --- | --- | --- | --- | --- |
| `PROPOSED` | `ACCEPT` | `ACCEPTED` | yes | actor ≠ author; target current and `ACTIVE` |
| `PROPOSED` | `REQUEST_EVIDENCE` | `NEEDS_EVIDENCE` | yes | actor ≠ author; note required |
| `PROPOSED` | `REJECT` | `REJECTED` | yes | actor ≠ author; note required |
| `NEEDS_EVIDENCE` | `ACCEPT` | `ACCEPTED` | yes | actor ≠ author |
| `NEEDS_EVIDENCE` | `REJECT` | `REJECTED` | yes | actor ≠ author; note required |
| `NEEDS_EVIDENCE` | `REQUEST_EVIDENCE` | `NEEDS_EVIDENCE` | no | `409 ILLEGAL_TRANSITION`, no-op is not a transition |
| `ACCEPTED` | any | any | no | `409 NEW_VERSION_REQUIRED`; a changed judgment is a new version or assignment |
| `REJECTED` | any | any | no | `409 NEW_VERSION_REQUIRED` |
| any | any | `PROPOSED` | no | `422`; proposals are created, not restored |
| any | any | any | no | target tombstoned: `404`; not current or not the newest version: `409` |

Additional rules:

1. The author of a proposal is `created_by`. Self-review is `403
   SEPARATION_OF_DUTIES` for all three decisions, not only for acceptance;
   withdrawing one's own proposal is not modelled. For a `CLAIM` subject there
   is no author (see the data model), so no self-review is possible.
2. The state written in a review row is `from_state` as observed inside the
   write transaction. A stale `from_state` cannot be supplied by the client.
3. Two concurrent reviews of one `PROPOSED` subject: exactly one `201`, the
   other `409 CONFLICT`, because the transition is checked under
   `BEGIN IMMEDIATE`.
4. `AUTOMATION` authors cannot review anything; only an active workforce actor
   can. A subject whose `author_kind` is `AUTOMATION` cannot be reviewed by any
   actor, whatever `created_by` says — the check is on the subject, not only on
   the reviewer. Neither M4 nor M5 creates an `AUTOMATION` rating, so this is a
   forward invariant with a test that inserts the row directly into a fixture
   database. Enabling machine-authored ratings needs a separate approved spec.
5. A review never changes the recorded rating values, the claim text, the
   assignment or the evidence row. It only appends a journal row.
6. For a claim subject, "current" means the claim's evidence record is
   `is_current=1`, `ACTIVE` and not tombstoned; there is no separate claim
   freshness.
7. Every review that reaches the service writes exactly one `shared_audit` row,
   including refusals (`deny`), which M3 left unwritten
   (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:280-284`). A request rejected
   by body validation before the service is not audited, as in M2/M3.
8. No Admiralty code value blocks `ACCEPT`. `F`, `6`, low reliability and a
   contradicting claim are reviewable like any other value; the reviewer records
   the decision. Automatic rejection by code value is not modelled, and absent
   data is never treated as `E` or `5`.

### Review queue and filters

`GET /api/mssp/intel/reviews` lists subjects whose derived state is `PROPOSED` by
default, newest first, with optional `state`, `subject_type` (`ADMIRALTY`,
`CLAIM` or `ORIGIN`), `since`, `until` (inclusive UTC dates on `created_at`),
`evidence_id`, and `origin` filters. Pagination filters before counting.

"Newest first" is the subject's own `created_at DESC, id`, not a review
timestamp: a proposed subject may have no review row yet.

A non-newest version is never listed: its review would be refused as
`NOT_LATEST_VERSION`, and a permanently undecidable row would train reviewers to
ignore the queue. `state=PROPOSED` therefore means "proposed and newest".

No subject whose target is tombstoned is listed, and none is readable by id:
that is the same `404` every other route returns, so a takedown is not undone by
a list endpoint. `GET /intel/assessments` applies the same exclusion; a rating of
a superseded-but-not-tombstoned record stays listed with
`evidence_current=false`, because the content still exists.

`origin` filters by the origin the subject resolves to: for a rating or a claim,
the counting-effective origin of its evidence identity. It is a join, and it is
the same value the queue item returns.

There is no `customer_id` filter, and the reason is structural: a shared rating
has no customer scope, and `intel.db` must not read `context.db`
(`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:558-562`). A customer filter
would reverse the dependency or copy customer ids into the shared store; both
are rejected. The customer-scoped read that does exist is
`GET /customers/{customer_id}/assessments`, which lists recorded relevance
assessments, not pending ratings. A combined customer view of pending ratings is
M5 work.

## Authorized access and HTTP contract

All new routes are additive and mounted from `backend/main.py` beside the
existing M2/M3 routers (`backend/main.py:618-626`). The existing middleware
already returns `Cache-Control: no-store` and `X-Request-ID` for every
`/api/mssp/` path, preserving a bounded client id
(`backend/customer_registry_routes.py:34-46`).

### Status matrix

One table, one code per situation. Tests assert the exact code, never a
disjunction.

| Situation | Code | Refusal code |
| --- | --- | --- |
| Missing, inactive or workstation-mode identity | `401` | framework shape, no refusal code, not audited |
| Not a Team Server deployment, self-review | `403` | `DEPLOYMENT_MODE`, `SEPARATION_OF_DUTIES` |
| Unknown, malformed or foreign id at the service | `404` | `NOT_FOUND` |
| Tombstoned target or identity, read or write | `404` | `NOT_FOUND` |
| `LOCKED` target, new rating or assignment | `409` | `SUBJECT_NOT_CURRENT` |
| Target not current (superseded version), new rating | `409` | `SUBJECT_NOT_CURRENT` |
| Review of a non-newest version | `409` | `NOT_LATEST_VERSION` |
| Review of a terminal subject | `409` | `NEW_VERSION_REQUIRED` |
| Illegal transition | `409` | `ILLEGAL_TRANSITION` |
| Concurrent duplicate review | `409` | `CONFLICT` |
| Version or assignment cap reached | `409` | `VERSION_LIMIT`, `ASSIGNMENT_LIMIT` |
| Origin key exists with different kind or label | `409` | `ORIGIN_KEY_CONFLICT` |
| Body or query rejected by the framework (unknown key, invalid code, integer credibility, empty rationale, out-of-range limit or date) | `422` | framework shape, no refusal code, not audited |
| Both target filters supplied; business element missing or forbidden | `422` | `VALIDATION`, `BUSINESS_ELEMENT_REQUIRED` |
| Seeded origin missing | `503` | `ORIGIN_SEED_MISSING` |
| Store unavailable or schema version unsupported | `503` | `STORE_UNAVAILABLE` |

An existing rating of a `LOCKED` or superseded target stays readable (`200`)
with `evidence_current=false` and `target_state` in the body. Only a *new*
rating is refused. Everything about a tombstoned target is `404`.

### Refusals and audit

A service-level refusal body is `{"detail": "<string>", "reason_code":
"<refusal code>"}`. The refusal code set is closed: `DEPLOYMENT_MODE`,
`SEPARATION_OF_DUTIES`, `NOT_FOUND`, `SUBJECT_NOT_CURRENT`,
`NOT_LATEST_VERSION`, `NEW_VERSION_REQUIRED`, `ILLEGAL_TRANSITION`, `CONFLICT`,
`VERSION_LIMIT`, `ASSIGNMENT_LIMIT`, `ORIGIN_KEY_CONFLICT`,
`ORIGIN_SEED_MISSING`, `BUSINESS_ELEMENT_REQUIRED`, `VALIDATION`,
`STORE_UNAVAILABLE`.

Two refusals never reach the service and therefore keep FastAPI's own body: a
`401` from the workforce dependency and a pydantic `422` for a malformed body or
query. They carry no `reason_code` and are not audited. Changing that shape
globally would alter M2/M3 bodies, one of which is asserted exactly, so the
exception is deliberate and narrow.

Every write and every service-level refusal appends one `shared_audit` row:

| Action | `entity_type` | `entity_id` | `detail_code` |
| --- | --- | --- | --- |
| `admiralty.create` | `ADMIRALTY_ASSESSMENT` | new rating id | `null` |
| `admiralty.review` | `REVIEW` | new review id | refusal code on `deny`, `null` on `allow` |
| `origin.create` | `ORIGIN` | new origin id | `null` |
| `origin.assign` | `ORIGIN_ASSIGNMENT` | new assignment id | `null` |
| `origin.review` | `REVIEW` | new review id | refusal code on `deny`, `null` on `allow` |
| `claim.review` | `REVIEW` | new review id | refusal code on `deny`, `null` on `allow` |
| `assessment.list` (`context_audit`) | `RELEVANCE` | `null` | `null` |

A `404 NOT_FOUND` on a tombstoned or unknown target is audited with
`entity_id` set to the requested id, so an auditor sees the attempt without a
route ever confirming existence to the caller.

No audit row contains rationale, note, title, summary or body text — only
identifiers, action names and codes.

### Routes

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `POST /intel/assessments` | Active workforce | Propose an Admiralty rating for one evidence record or claim |
| `GET /intel/assessments?evidence_id=&claim_id=&state=&limit=&offset=` | Active workforce | Rating history; identifiers, codes and the analyst rationale; no provider text |
| `GET /intel/assessments/{id}` | Active workforce | One rating with target identifiers, state and `origin_changed` |
| `GET /intel/reviews?state=&subject_type=&since=&until=&evidence_id=&origin=&limit=&offset=` | Active workforce | Review queue |
| `POST /intel/reviews` | Active workforce, actor ≠ author | Accept, reject or request evidence for a rating, a claim or an assignment |
| `POST /intel/evidence/{id}/origins` | Active workforce | Propose the origin of an evidence identity |
| `GET /intel/evidence/{id}/origins` | Active workforce | Display-effective origin, counting-effective origin and assignment history |
| `GET /intel/claims/{id}/corroboration` | Active workforce | Independent lines for the claim's proposition |
| `GET /intel/assessment-bundles?claim_id=…&schema_version=` | Active workforce | Assessment snapshot with schema version, snapshot marker and digest, 1–50 claims |
| `POST /customers/{customer_id}/evidence/{evidence_id}/relevance` | Grant + `PIR_MANAGE` (existing) | Existing route; optional business impact fields |
| `POST /customers/{customer_id}/pirs/{pir_id}/relevance` | Grant + `PIR_MANAGE` (existing) | Existing route; optional business impact fields and existing `claim_id` target |
| `GET /customers/{customer_id}/assessments?since=&until=&business_impact_recorded=&business_impact_effective=&limit=&offset=` | Grant | Customer assessment list |

Paths above are relative to `/api/mssp`. `POST /intel/reviews` replaces
would-be target-specific routes on purpose: one journal, one state machine, one
queue.

### Request and response shapes

`POST /intel/assessments`:

```json
{"evidence_record_id": "…", "source_reliability": "B",
 "information_credibility": "2", "analyst_confidence": "MODERATE",
 "rationale": "vendor report repeated by the provider; no primary sample seen"}
```

Exactly one of `evidence_record_id` and `claim_id`. `supersedes_id` is optional
for version 1 and required afterwards. `author_kind` and `created_by` are
server-set; sending them is `422`. The response is `201` with `id`,
`evidence_record_id` or `claim_id`, `version`, the three values, `rationale`,
`author_kind`, `review_state`, `latest_version`, `evidence_current`,
`origin_changed`, `origin_key`, `target_state`, `created_at` and `created_by`.
It carries no provider text.

A create that repeats the newest version exactly — same four values, same
rationale — is idempotent: `200` with the existing row, no new version and no
new audit row. A retry after a timeout therefore never creates a duplicate
version, and `409` keeps its single meaning of a genuine conflict.

`POST /intel/reviews`:

```json
{"subject_type": "ADMIRALTY", "subject_id": "…", "decision": "REJECT",
 "reason_code": "SINGLE_ORIGIN", "note": "all three dossiers share one origin"}
```

`decision` maps to `to_state` as `ACCEPT→ACCEPTED`,
`REJECT→REJECTED`, `REQUEST_EVIDENCE→NEEDS_EVIDENCE`. `subject_id` resolves by
`subject_type` to `assessment_id`, `claim_id` or `assignment_id`. `note` is
required for `REJECT` and `REQUEST_EVIDENCE`. A success returns `201` with the
journal row plus the subject's new derived `review_state`. A refusal returns
`403` or `409` with a refusal code, writes a `deny` audit row and writes no
journal row.

A queue item is
`{subject_type, subject_id, evidence_record_id, claim_id, assignment_id, state,
from_state, source_reliability, information_credibility, analyst_confidence,
rationale, proposition, author_id, author_kind, version, origin_key,
created_at}`. `rationale` is present for a rating, `proposition` for a claim,
`origin_key` for an assignment, and the rating fields are absent for a claim
with no rating. `author_id` is `null` for a claim. The proposition is the M3
claim key, which the M3 claims read already returns; no title, summary, body or
evidence text is added.

`POST /intel/evidence/{id}/origins`:

```json
{"origin_key": "vendor-report:acme-2026-11", "origin_kind": "VENDOR_REPORT",
 "label": "Acme vendor report, November 2026",
 "note": "dossier attributes the sample to this vendor report",
 "supersedes_id": null}
```

The origin is created when the key is new; an existing key with different kind
or label is `409 ORIGIN_KEY_CONFLICT`. `supersedes_id` must be the newest
assignment of the same identity, else `409 NOT_LATEST_VERSION`. The new
assignment is `PROPOSED` and the response is `201` with the assignment id, the
display-effective origin and the counting-effective origin. The record id in the
path is resolved to its identity.

`GET /intel/claims/{id}/corroboration`:

```json
{"claim_id": "…", "basis": "DISTINCT_ORIGINS", "independent_lines": 2,
 "proposition": {"subject_type": "THREAT", "subject_value": "TL-2026-0001",
                 "predicate": "uses_technique", "object_type": "TECHNIQUE",
                 "object_value": "T1059"},
 "origins": [{"origin_id": "…", "origin_key": "provider:threadlinqs",
              "origin_kind": "PROVIDER", "evidence_ids": ["…"], "truncated": false}],
 "excluded": {"claims_not_accepted": 2, "claims_on_superseded_records": 1},
 "truncated": false}
```

`independent_lines` is the length of `origins`. The two excluded counts carry
their own unit and are never summed together; a tombstoned record is not
counted at all, because its claims no longer exist. No other computed field
exists, so no client can turn the count into a percentage.

`GET /customers/{customer_id}/assessments` items reuse the M3 relevance view and
add `business_impact: {recorded, effective, reason_code, business_element}`,
`assessment_overall`, `inventory_revision_id` and `inventory_revision_state`.
Both filters apply to their own reading: `business_impact_recorded` matches rows
an analyst explicitly recorded, `business_impact_effective` matches the derived
value (where every pre-M4 row is `UNKNOWN`). Filters apply before counts and
pagination, as in M1. A foreign, malformed or missing customer returns the
uniform customer `404`.

### Limits

| Item | Limit |
| --- | --- |
| `rationale` | 1–2000 chars |
| review `note` | 1–2000 chars; required for `REJECT` and `REQUEST_EVIDENCE` |
| `reason_code` | one of the five fixed analytical codes, never free text |
| `claim_id` | ≤ 36 chars, validated as a UUID before any lookup or echo |
| `origin_key` | 3–200 chars, `^[a-z0-9][a-z0-9._:-]{2,199}$` |
| `origin.label` | 1–300 chars |
| origin `note` | 1–1000 chars |
| assignments per identity | 50, then `409 ASSIGNMENT_LIMIT` |
| evidence ids per origin in a corroboration response | 10, then `truncated=true` |
| independent lines | 100, then `truncated=true` |
| versions per target | 100, then `409 VERSION_LIMIT` |
| `GET /intel/assessments` target filters | exactly one of `evidence_id` and `claim_id`; both is `422` |
| pagination | `limit` 1–100 default 50, `offset` 0–5000 |
| list responses | `has_more` computed after the same filter, so a capped offset never hides rows silently |
| `since`/`until` | inclusive UTC dates, range ≤ 366 days |
| bundle | 1–50 claim ids, de-duplicated first-seen; 51 is `422` |

M4 adds no write rate limit. At the intended scale — one internal workforce,
one installation, a queue reviewed by hand — a per-user write limit would add
machinery without changing a real outcome; the row caps above bound the growth.
This is a recorded decision, not an oversight; revisit it when M5 or M6 add
automated writers.

## AI-facing read contract (forward compatibility with M5)

M5's generator consumes assessments; it never writes them. To keep that boundary
one-directional and to stop M5 from stitching its own view, M4 adds one
projection and three invariants.

The contract is a **function**, not a route:
`assessment_bundle(store, claim_ids, schema_version="m4.assessment-bundle.v1")`
in `backend/shared_intel.py` returns the body described below. The HTTP route is
a thin wrapper over it and passes the requested `schema_version` through
unchanged; M5's backend calls the function directly — never HTTP to its own
process and never a second copy of the reads. A test asserts that the route body
equals the function return for the same store state and version.

### `GET /intel/assessment-bundles`

`GET /api/mssp/intel/assessment-bundles?claim_id=…&claim_id=…&schema_version=`
accepts 1–50 claim ids and returns:

```json
{"schema_version": "m4.assessment-bundle.v1",
 "generated_at": "2026-11-28T12:00:00+00:00",
 "snapshot": {"reviews_sequence": 412},
 "items": [{"claim_id": "…", "evidence_record_id": "…", "evidence_state": "ACTIVE",
            "proposition": {"subject_type": "THREAT", "subject_value": "TL-2026-0001",
                            "predicate": "uses_technique", "object_type": "TECHNIQUE",
                            "object_value": "T1059"},
            "claim_review_state": "ACCEPTED",
            "assessment": {"id": "…", "version": 2, "source_reliability": "B",
                           "information_credibility": "3",
                           "analyst_confidence": "MODERATE",
                           "review_state": "ACCEPTED", "origin_changed": false},
            "assessment_state": "RATED",
            "origin": {"origin_id": "…", "origin_key": "provider:threadlinqs",
                       "origin_kind": "PROVIDER"},
            "proposition_independent_lines": 1, "basis": "DISTINCT_ORIGINS",
            "excluded": {"claims_not_accepted": 0, "claims_on_superseded_records": 0},
            "digest": "sha256:…"}],
 "missing": [{"claim_id": "…", "reason": "REJECTED"}],
 "digest": "sha256:…"}
```

Rules:

1. `items` contains claims whose effective review state is `ACCEPTED` or
   `NEEDS_EVIDENCE`. `missing` contains every other requested claim as
   `{claim_id, reason}` with `reason` in `PROPOSED`, `REJECTED`, `SUPERSEDED`,
   `UNKNOWN`. Reason codes only — no text — so M5 can map `NEEDS_EVIDENCE` to
   `NEEDS_EVIDENCE` and `REJECTED` to a rejected input, which a bare identifier
   would not allow. There is no `TOMBSTONED` reason: the tombstone deletes the
   claim rows, so a purged claim is indistinguishable from one that never
   existed and reports `UNKNOWN`.
2. `assessment` is the newest version of the target, and only if that version's
   derived review state is `ACCEPTED`; otherwise `assessment=null`. There is no
   fallback to an older accepted version — its review chain is frozen.
   `assessment_state` is then `NEEDS_EVIDENCE` when any version exists and
   `UNRATED` when none does. `PROPOSED` and `REJECTED` rating values never
   appear. `origin` is always the identity's current counting-effective origin,
   whether `assessment` is present or not, so a consumer always names the origin
   in force now; `origin_changed=true` says the origin the rating was judged
   against no longer equals that current one. `evidence_state` is always
   `ACTIVE` for an item today — a `LOCKED` record carries no claims and a
   superseded one is routed to `missing` — and it is bound in the digest so a
   future state cannot slip in unannounced.
3. The bundle carries no `rationale`, `note`, provider title, summary, body or
   `fields_json`. No origin evidence-id lists are returned: the count is the
   input M5 needs, and 50 claims times 100 origins of ids would be a needless
   payload. An item carries only its own `evidence_record_id`.
4. `proposition_independent_lines` is a property of the proposition, not of the
   claim: two accepted claims on the same proposition report the same number.
5. The per-item `digest` is `"sha256:" + sha256(canonical_json(P))` where
   `canonical_json` is
   `json.dumps(P, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
   encoded UTF-8 — the same convention as `shared_intel.content_hash`
   (`backend/shared_intel.py:87-90`). `P` is exactly this object, with `null`
   for absent values and lowercase `true`/`false`:

   ```json
   {"schema_version": "m4.assessment-bundle.v1",
    "claim_id": "…", "proposition": {"subject_type": "…", "subject_value": "…",
    "predicate": "…", "object_type": "…", "object_value": "…"},
    "evidence_record_id": "…", "evidence_state": "ACTIVE",
    "claim_review_state": "ACCEPTED",
    "assessment_id": "…", "assessment_version": 2,
    "source_reliability": "B", "information_credibility": "3",
    "analyst_confidence": "MODERATE", "assessment_review_state": "ACCEPTED",
    "origin_changed": false,
    "origin_id": "…", "origin_key": "provider:threadlinqs",
    "origin_kind": "PROVIDER", "assessment_state": "RATED",
    "proposition_independent_lines": 1, "basis": "DISTINCT_ORIGINS",
    "excluded": {"claims_not_accepted": 0, "claims_on_superseded_records": 0}}
   ```

   Not bound by a per-item digest, on purpose: `generated_at` and `snapshot`
   (per request, not per item) and `missing` (it never enters a hypothesis).
   A later M4 change to any bound item field produces a different per-item
   digest.

   A per-item digest cannot see a claim leaving the acceptance set: when an
   accepted claim later becomes `REJECTED` it leaves `items` and enters
   `missing`, and no surviving item digest changes. The bundle body therefore
   carries a top-level `digest` of its own:

   `digest = "sha256:" + sha256(canonical_json(B))` with
   `B = {"schema_version", "items", "missing"}`, the same `canonical_json`
   convention, and `items` and `missing` exactly the arrays returned in
   first-seen request order. `generated_at` and `snapshot` stay outside `B`
   because they are per request, not per input. A claim moving from `items` to
   `missing`, a change to any bound item field or a new `missing` reason all
   change the bundle `digest`, which is what M5 turns into `STALE_INPUT`. The
   per-item `digest` remains the reference M5 stores in
   `hypothesis_evidence_refs`; the two digests serve different scopes and both
   are required.

   **Golden vector.** With
   `claim_id=11111111-1111-4111-8111-111111111111`,
   `evidence_record_id=22222222-2222-4222-8222-222222222222`,
   `assessment_id=33333333-3333-4333-8333-333333333333`,
   `assessment_version=2`, `origin_id=44444444-4444-4444-8444-444444444444`,
   `origin_key=provider:threadlinqs`, `origin_kind=PROVIDER`,
   `source_reliability=B`, `information_credibility="3"`,
   `analyst_confidence=MODERATE`, `subject_value=TL-2026-0001`,
   `predicate=uses_technique`, `object_type=TECHNIQUE`,
   `object_value=T1059`, `subject_type=THREAT`, `evidence_state=ACTIVE`,
   `claim_review_state=ACCEPTED`, `assessment_review_state=ACCEPTED`,
   `assessment_state=RATED`, `proposition_independent_lines=1`,
   `origin_changed=false` and zero excluded counts, the canonical string is:

   ```text
   {"analyst_confidence":"MODERATE","assessment_id":"33333333-3333-4333-8333-333333333333","assessment_review_state":"ACCEPTED","assessment_state":"RATED","assessment_version":2,"basis":"DISTINCT_ORIGINS","claim_id":"11111111-1111-4111-8111-111111111111","claim_review_state":"ACCEPTED","evidence_record_id":"22222222-2222-4222-8222-222222222222","evidence_state":"ACTIVE","excluded":{"claims_not_accepted":0,"claims_on_superseded_records":0},"information_credibility":"3","origin_changed":false,"origin_id":"44444444-4444-4444-8444-444444444444","origin_key":"provider:threadlinqs","origin_kind":"PROVIDER","proposition":{"object_type":"TECHNIQUE","object_value":"T1059","predicate":"uses_technique","subject_type":"THREAT","subject_value":"TL-2026-0001"},"proposition_independent_lines":1,"schema_version":"m4.assessment-bundle.v1","source_reliability":"B"}
   ```

   and the expected digest is
   `sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f`.
   The test asserts this string, not merely that two requests agree, and it
   builds the preimage from the twenty bound fields so a bound field added later
   without a re-hash fails the test instead of silently keeping an old value.
6. `schema_version` is selected, not guessed. The request may pass it; the
   server answers `422` for a value it does not serve. During a transition a
   server may serve `v1` and `v2` side by side, so an in-flight M5 does not stop
   producing: `schema_version` selects a projection, it is not the endpoint's
   version. Any change to the item shape increments the constant.
7. Unknown or malformed claim ids are handled differently: a non-UUID value is
   `422`, because it can never be a real id; a well-formed but unknown UUID is
   omitted from `items` and listed in `missing` with `reason=UNKNOWN`. Both
   return the same body whether the id exists elsewhere or not. Evidence is
   shared, so this route exposes no customer existence. Duplicate ids are
   de-duplicated, first-seen order preserved.
8. The projection runs inside one explicit read transaction: `BEGIN`, every
   read, `COMMIT`. `snapshot` is
   `{"reviews_sequence": COALESCE(MAX(reviews.sequence), 0)}` read in that same
   transaction; `0` means no review has ever been written. `generated_at` uses
   the store's `now()` format. The marker exists so a caller can tell two
   bundles apart without hashing them; it is not a change detector, because the
   transaction already gives one consistent view.
9. The route reads only `intel.db`, writes nothing, calls no model, opens no
   socket, returns `Cache-Control: no-store`. `assessment_bundle()` and the
   route share one cap of 50 claim ids: the route answers `422` above it, and
   the function refuses the same way to a direct caller. A caller that holds
   more claims (M5 does) batches them into calls of at most 50 ids and composes
   one run-level snapshot from the batch digests; no single call may exceed the
   cap.

### Invariants M5 relies on

1. Every reliability and credibility value, including `F` and `6`, is a valid
   input to a hypothesis. No code value blocks acceptance and none triggers an
   automatic rejection; a low or unknown code changes wording and caveats only.
2. `NEEDS_EVIDENCE` is a real state, not an absence. It is visible in
   `items[].assessment_state` and `items[].claim_review_state`; a
   `NEEDS_EVIDENCE` claim is always an item, never a `missing[]` row, because
   `missing` carries only claims that cannot enter a hypothesis. M5 maps the
   state to `NEEDS_EVIDENCE`, never to `REJECTED`.
3. `author_kind=AUTOMATION` remains unused. M5's generator writes hypotheses, not
   ratings; machine-authored ratings need a separate approved spec.
4. `origin_changed=true` means the origin behind an accepted rating moved after
   the fact. M5 treats it as stale input, not as a fresh rating.

## Untrusted content isolation

M4 adds no free-text channel, but it does carry provider-derived strings:

1. `proposition` values (`subject_value`, `object_value` and the other three key
   fields) come from the provider and have **no length bound** in M3 today
   (`_validate_claims` bounds nothing). M4 stores what the provider supplied,
   does not truncate it, and returns it as a JSON string of whatever length it
   is. They are provider-derived data, not instructions: M5 must bound, quote
   and delimit each value, never concatenate it into instruction text. No M4
   route interprets their content or acts on it.
2. Ratings, origin notes and review notes are workforce text. They are stored,
   returned and audited as data, and the frontend renders them with
   `textContent`, never `innerHTML`. They are not part of the bundle.
   `origin_key` is the one piece of workforce-entered provenance text the bundle
   does carry: M5 delimits, labels and length-caps it exactly like a proposition
   value, and the egress policy decides whether a key that names a customer is
   admissible (see rule 6).
3. Corroboration and bundle responses carry identifiers, codes and counts; they
   carry no title, summary, body or claims text. Assessment responses carry the
   analyst rationale and no provider text.
4. The M4 read paths never echo provider values into a rating. A provider
   `confidence` stays in `fields_json`, unchanged.
5. No M4 route calls a model, opens a socket, resolves a URL or executes
   anything. There is no live provider path in M4.
6. Origin keys are analyst-authored or seeded. They are never derived from feed
   text, a URL or a provider id pattern.
7. Rationale and notes are shared text. An analyst must not paste
   customer-private content into them; the audit records who wrote what and
   when, and the frontend labels the fields "shared, visible to all workforce
   users".

## Test scenarios

1. Opening a version-1 `intel.db` created before M4 adds four tables in
   `intel.db`, the seed origin and the indexes without a version bump; every
   pre-existing row is unchanged, compared row by row.
2. Opening a version-1 `context.db` created before M4 adds
   `business_impact_assessments` and writes exactly one `schema.ensure` audit
   event; a reopen writes none; a fresh database writes
   `context.schema.initialize` and no `schema.ensure`.
3. An imported threat with no assignment reports counting-effective and
   display-effective origin `provider:threadlinqs` with kind `PROVIDER`.
4. Two evidence identities assigned to one origin produce
   `independent_lines=1`; accepting an assignment of one identity to a second
   origin produces `2`.
5. Ten Threadlinqs dossiers asserting one proposition with default origins
   produce `independent_lines=1`, not `10`.
6. One analyst alone cannot raise the count: a `PROPOSED` assignment leaves
   `independent_lines` unchanged, and only a second actor's `ACCEPT` changes it.
   A `REJECTED` assignment changes nothing. The author accepting their own
   assignment returns `403 SEPARATION_OF_DUTIES` and writes no journal row.
7. A second assignment without `supersedes_id` returns `409` and writes nothing;
   with the correct `supersedes_id` it becomes the display-effective proposal,
   the previous row stays readable, and the count still uses the newest
   **accepted** origin.
8. An origin assignment survives a provider content update: after a new record
   version with the same identity, the count and the assignment history are
   unchanged, and the old rating reports `evidence_current=false`.
9. A rating reports `origin_changed=true` after an accepted assignment changes
   the counting-effective origin, and the bundle digest changes with it.
10. Corroboration counts only `ACCEPTED` claims on current, `ACTIVE` evidence: a
    default `PROPOSED` claim contributes nothing, a `REJECTED` claim contributes
    nothing, and accepting one claim raises the count by one origin.
11. A claim on a superseded evidence version does not contribute, and its
    recorded acceptance is still readable in the claim history.
12. Tombstoning a record removes its line from a shared proposition and returns
    `404` for its own corroboration, its ratings and its origins; a claim of the
    purged identity appears in the bundle `missing` with `reason=UNKNOWN`;
    rating, assignment and audit rows survive in the store; a scan of every M4
    response body finds no substring of the purged `title` or `summary`.
13. A corroboration response contains no `title`, `summary`, `body`, `fields` or
    `rationale` keys and reports `basis=DISTINCT_ORIGINS`; assessment and queue
    responses carry the analyst rationale but no provider title, summary, body or
    fields.
14. An evidence rating stores `A`–`F` and `'1'`–`'6'` separately with version 1,
    author, confidence, rationale and audit, and reports
    `review_state=PROPOSED`.
15. `G`, `0`, `7`, an integer `1`, an empty rationale and an unknown body key
    each return `422` in the framework's own body (no `reason_code`, no audit
    row); `evidence_id` together with `claim_id` returns `422` with
    `reason_code=VALIDATION`.
16. A second rating of the same target without `supersedes_id` returns `409`;
    with the newest version id it creates version 2 and marks the older version
    `latest_version=false`. Reviewing version 1 afterwards returns `409
    NOT_LATEST_VERSION`.
17. An identical create repeats idempotently: `200`, same id, no new version, no
    new audit row.
18. The author accepting their own rating returns `403` with
    `SEPARATION_OF_DUTIES`, writes a `deny` audit row and no review row; the
    same holds for `REJECT` and `REQUEST_EVIDENCE`; a second active user gets
    `201`, the derived state is `ACCEPTED`, and exactly one `allow` audit row
    exists with `entity_type=REVIEW`.
19. `REJECT` and `REQUEST_EVIDENCE` without a note return `422`;
    `NEEDS_EVIDENCE → NEEDS_EVIDENCE` returns `409 ILLEGAL_TRANSITION`.
20. `ACCEPTED` is terminal: any further decision returns `409
    NEW_VERSION_REQUIRED`; a new version returns to `PROPOSED` and can be
    reviewed.
21. Two concurrent reviews of one proposal produce exactly one `201` and one
    `409 CONFLICT`, with one review row and one `allow` audit row.
22. Rating a `LOCKED` or superseded record returns `409 SUBJECT_NOT_CURRENT`;
    rating a tombstoned record returns `404`; an existing rating of a superseded
    record returns `200` with `evidence_current=false`.
23. Reviewing a claim writes a `reviews` row only; `evidence_claims.review_state`
    keeps its M3 value and the response shows both recorded and effective
    states; the claim's `author_id` is `null` and any active actor, including the
    importer, can review it.
24. An `AUTOMATION`-authored rating inserted directly into a fixture database
    cannot be reviewed by any actor: `403 SEPARATION_OF_DUTIES`.
25. `F`/`6` do not block `ACCEPT`: a rating with `F` and `6` is accepted by a
    second actor and returned with both codes unchanged.
26. Two rows of `reviews` with an identical `created_at` derive the state from
    the later insert, deterministically.
27. A customer B analyst gets the uniform customer `404` for customer A's
    assessment list and A's evidence relevance, and customer A reads both; the
    shared corroboration count is identical for both and exposes no customer id.
28. The M3 evidence relevance body without business impact still returns `201`
    and reports `business_impact.effective=UNKNOWN`,
    `reason_code=BUSINESS_IMPACT_UNRECORDED`, unchanged M2 values and unchanged
    `reason_codes` (exact list).
29. The M2 PIR relevance route accepts `business_impact` for a `claim_id`
    target, records it, and leaves `reason_codes` and `overall` unchanged for a
    body that omits it.
30. With no verified inventory, applicability and feasibility are `UNKNOWN` with
    `INVENTORY_MISSING` as the first code, a submitted business impact is kept,
    and `assessment_overall=UNKNOWN`.
31. `business_impact=NOT_MATCHED` with `business_element=ASSET_CLASS` is
    accepted with no inventory while applicability stays `UNKNOWN`;
    `business_element=NONE` with `NOT_MATCHED` is `422
    BUSINESS_ELEMENT_REQUIRED`; an empty rationale is `422`.
32. `assessment_overall` matches the 4×4 table in every cell, asserted one test
    per non-`UNKNOWN` cell; staling the inventory after the write changes the
    derived label while the recorded business impact is unchanged.
33. The customer assessment list filters by `since`, `until`,
    `business_impact_recorded` and `business_impact_effective` separately, with
    one pre-M4 row and one recorded `UNKNOWN` row in the fixture; filters apply
    before count and offset; a malformed customer UUID returns the same `404`
    body as a foreign one, and `offset>5000` or a 367-day range is `422`.
34. Every review-queue filter (`state`, `subject_type`, `since`, `until`,
    `evidence_id`, `origin`) returns exactly the expected subjects, ordering is
    `created_at DESC, id`, a tombstoned subject is absent, a non-newest proposed
    version is absent, pagination filters before counting, and `has_more` is
    true exactly when another page exists.
35. Both truncation caps report `truncated=true`: 11 evidence ids on one origin
    and 101 origins.
36. Every new route returns `401` without a session and `403` in workstation or
    non-Team-Server mode; no row is written on either path. One audit test walks
    all six write actions (`admiralty.create`, `admiralty.review`,
    `origin.create`, `origin.assign`, `origin.review`, `claim.review`) and
    asserts the exact `entity_type`, `entity_id` shape and `detail_code` for
    each, plus one `deny` row with its refusal code.
37. Schema scan: no credential column, no provider text column, no copied
    `title`/`summary` in the M4 tables; no column or response key matches
    `score|average|percent|probability|combined|rating_value`;
    `information_credibility` is TEXT; `shared_audit` rows contain identifiers
    and codes only, never rationale or note text.
38. Two bundle requests for the same accepted inputs return the same `digest`
    and the golden-vector test returns
    `sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f`;
    a new accepted assessment version changes the digest; a `PROPOSED` newer
    version makes the item `NEEDS_EVIDENCE` with `assessment=null`; a rejected
    claim appears only in `missing` with `reason=REJECTED`. A claim that moves
    from `items` to `missing` changes the bundle-level `digest` even though no
    per-item digest survives it, and `generated_at` never changes either digest.
39. A bundle response contains no `rationale`, `note`, `title`, `summary`,
    `body` or `fields_json` keys, carries `schema_version`, `snapshot` and the
    bundle `digest`, caps at 50 ids, returns `422` for 51 or for an unknown
    `schema_version`, de-duplicates repeated ids, and gives the same body for an
    unknown id as for a known id not visible to the caller.
40. Route body equals `assessment_bundle(store, ids)` for the same store state;
    an accept interleaved between two bundle reads changes `snapshot` or the
    digest, never produces a mixed item.
41. A bundle over a claim whose `subject_value` contains an instruction-like
    string returns it byte-identically in `proposition.subject_value`, changes no
    other field, and changes the digest only through that value; no response
    header, `detail` string or log line contains it, and the frontend renders it
    as text.
42. Frontend: `test-evidence-library.cjs`, `test-customer-inventory.cjs`,
    `test-customer-registry.cjs`, `test-pir-management.cjs` and
    `test-top-nav-mssp.cjs` stay green; the new rating and origin fields render;
    rationale is rendered as text, not HTML; the review queue shows empty,
    loading and locked states.

## Acceptance criteria

A1. `docs/cyberjab/spec-m4-assessment.md` and `m4-review-closures.md` land on
`m4/cti-20-assessment-spec` from `ce28b8d`, and `git diff --name-only
ce28b8d..HEAD` lists no file outside `docs/cyberjab/`.

A2. A rating stores `A`–`F` and `1`–`6` as two independent values with version,
author, confidence, rationale and audit; no schema column or response key
exposes an average, a percentage, a composite score or a numeric conversion, and
the M4 module contains no arithmetic on code values.

A3. A proposed rating, claim or origin assignment becomes usable only after a
different active workforce actor accepts it; self-review is refused for every
decision with a `deny` audit row; a claim has no author and is reviewable by any
active actor.

A4. The review journal is append-only, ordered by `sequence`, every transition is
one of the permitted ones, terminal states are terminal, and a stale or
concurrent transition returns `409` without a second row.

A5. Ten reports sharing one origin count as one independent line; two distinct
origins count as two; one analyst alone cannot change the count; the response
states `basis=DISTINCT_ORIGINS` and no probability or normalized value is
produced anywhere.

A6. Unassigned evidence has the provider origin; an origin change is a new
append-only assigned proposal that a second actor accepts; the count uses only
the counting-effective origin; an assignment survives a content version bump.

A7. Business impact is recorded as a fourth dimension with a rationale and a
business element, is not inventory-gated, and does not change the M2 recorded
values, the M2 `overall`, the M2 `reason_codes` or the M2 PIR route's existing
behaviour.

A8. `assessment_overall` is derived at read time and matches the 4×4 table in
every cell; a missing or unverified inventory never yields `NOT_MATCHED`.

A9. Both stores open at the existing schema version, gain the M4 objects on
open, needed no data migration, and left every pre-existing row unchanged.

A10. Every new response carries `Cache-Control: no-store` and `X-Request-ID`;
statuses and refusal codes follow the status matrix; no response contains
provider text where it is not needed.

A11. Customer A and customer B cannot read each other's assessments or evidence
relevance through any new route; shared ratings expose no customer identifier and
the corroboration count is customer-independent.

A12. `cd backend && python -m unittest discover` reports zero failures and the
same two platform/fixture skips as `ce28b8d`, with the pre-existing 222 tests
still passing alongside the new M4 tests; no existing M1/M2/M3 test file is
edited by M4. Editing an existing test to accommodate M4 is a gate failure, and
so is dropping or skipping one.

A13. The assessment bundle returns accepted inputs only, expresses
`NEEDS_EVIDENCE` and the reason for every missing claim, excludes free text,
carries a stable `schema_version`, a `snapshot`, the per-item golden-vector
digest, a bundle-level digest over `{schema_version, items, missing}` and the
50-claim cap.

A14. `assessment_bundle()` is the single projection: the route is a wrapper, M5
calls the function, and a test pins the equality.

## Security and isolation

1. **Server authorization on every route.** The M3 `workforce` dependency is the
   only identity path for `/intel/…`
   (`backend/shared_intel_routes.py:47-54`). The customer routes reuse the M2
   `_open` grant check and return the uniform `404`
   (`backend/customer_context.py:315-316`).
2. **No customer accounts and no new identity.** M4 adds no authentication path,
   no token, no role and no capability. Roles stay `admin` and `analyst`
   (`backend/auth_service.py:167`, `:285`).
3. **Self-review is refused** for ratings and origin assignments, by actor id,
   matching M2's actor-level separation of duties. A claim has no workforce
   author, so no self-review is possible there; this is stated rather than
   faked. The control is one-person-with-two-accounts, not a two-person control;
   the inherited M1 limit applies unchanged.
4. **Shared text is labelled.** Rationale and notes are visible to all workforce
   users. The UI labels them and the audit records authorship; a pasted customer
   name is a residual risk no schema can prevent.
5. **No cross-store writes.** `intel.db` never opens `context.db`; the customer
   store reads shared provenance through one injected function
   (`backend/customer_context_routes.py:227-233`).
6. **Tombstone continuity.** A tombstoned target is `404` on every route, read
   and write, and its claims are purged by M3. Rating, assignment and audit rows
   are retained in the store for retention and audit, and analyst text
   (rationale, notes, origin labels) is retained with them but is not served
   after the tombstone. Purge of analyst text is the same open decision M3
   recorded for provider text
   (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:647-651`); M4 does not claim
   the takedown is complete, and a response-scan test pins what is true.
7. **Audit.** `admiralty.create`, `admiralty.review`, `origin.create`,
   `origin.assign`, `origin.review`, `claim.review` with `allow`/`deny`,
   `request_id` and the refusal code in `detail_code`; `context_audit` gains
   `assessment.list`; `relevance.create` is reused. No text in audit.
8. **Concurrency.** Version, origin and transition checks run under
   `BEGIN IMMEDIATE`; the bundle reads under one `BEGIN` snapshot; unique
   indexes are the final guard.
9. **No egress.** No route in M4 can open a socket, call a model or fetch a URL.

## Regression M1–M3

- `registry.db` and every M1 route are untouched.
- `relevance_assessments` gains no column and keeps its append-only triggers;
  M2 arithmetic, `overall` and `reason_codes` are unchanged.
- The M2 PIR relevance route keeps its existing behaviour for a body without
  business impact, including its exact `reason_codes` order.
- `evidence_records`, `evidence_claims` and the import path are unchanged; M4
  only adds tables and reads. `evidence_claims.review_state` is never updated,
  and no FK is added that would block the tombstone delete.
- `shared_audit` gains new action strings but no shape change.
- The existing M3 relevance panel (`frontend/evidence-library.js`) keeps working;
  the new fields are additive.
- Both stores still open at version 1 and still fail closed on an unknown
  version.
- The exact gate is `cd backend && python -m unittest discover`: 222 tests, 2
  skipped, 0 failures, unchanged from `ce28b8d`. The two skips are
  platform-gated (POSIX permission bits) and fixture-gated (PR2 overlay), not
  M4-related.

## Delivery slices

Each slice is one PR with its own tests and no merge before green.

| Slice | Title for Linear | Kind | Depends on |
| --- | --- | --- | --- |
| M4.1 | Admiralty ratings, claim and rating review queue (backend) | backend | merged M2/M3 |
| M4.2 | Evidence origins and lineage-aware corroboration (backend) | backend | M4.1 |
| M4.3 | Business impact on customer relevance and assessment list (backend) | backend | merged M2/M3; parallel to M4.1 |
| M4.4 | Evidence rating panel and review queue (frontend) | frontend | M4.1 |
| M4.5 | Origin, corroboration and customer assessment views (frontend) | frontend | M4.2 and M4.3 |
| M4.6 | AI-facing assessment bundle with digest and schema version (backend) | backend | M4.2 |

Order: M4.1 → (M4.2 ‖ M4.3) → M4.4 → M4.6 → M4.5. M4.4, M4.5 and M4.6 touch
different files and can run in parallel once their backends land. M4.1 and M4.3
both edit the router block in `backend/main.py`; the second one rebases, and that
is the only expected conflict. M4.6 blocks M5.4.

## Open questions

1. **Review permission.** M4 lets any active workforce user review, with only the
   self-review ban. Options: (a) keep role-only, consistent with M3 shared read
   and M2 separation of duties; (b) add a shared `ASSESSMENT_REVIEW` capability,
   which needs a capability store for shared intel because `context_permissions`
   is customer-context machinery. Decision for M4: (a); (b) when M5 needs shared
   capabilities for hypothesis review.
2. **Default origin granularity.** (a) one origin per provider, which makes every
   Threadlinqs dossier one line until two analysts prove otherwise; (b) one
   origin per provider object, which would manufacture independence. Decision:
   (a).
3. **Cross-version claim review.** A provider content update resets claim review,
   so the line count can drop until re-reviewed. (a) accept the reset in M4;
   (b) carry acceptance forward by proposition key, which needs a claim identity
   across versions. Decision: (a) in M4, with the digest change visible to M5 as
   `STALE_INPUT`; (b) is owned by M5, which is the first slice that must track a
   proposition across versions. This closes the M3 forward reference
   (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:263`) with a named owner.
4. **Business impact on the PIR route.** Decided: allowed, because M5's unit is
   the claim proposition and the M2 route is the only route that targets a
   claim. Additive; no `reason_codes` or `overall` change.
5. **Ratings after tombstone.** Decided: keep the rating, assignment and audit
   rows; serve nothing for a tombstoned target; retain analyst text without
   serving it. Owner confirmation of the retention reading is still worth having,
   because it is a policy statement, not a code choice.
6. **Reliability inheritance.** A second artifact from an already accepted origin
   starts with no reliability suggestion. (a) no inheritance in M4; (b) show the
   origin's newest accepted pair as an unsaved suggestion in the rating form,
   still requiring a human to submit and a second human to accept. Decision:
   (a), (b) as an M5 UI behaviour with no stored default.
7. **Re-opening a rejected claim.** M4 has no re-open transition; a rejection is
   final for that claim row. Options: (a) keep it; (b) allow
   `REJECTED → NEEDS_EVIDENCE` by a different actor with a mandatory reason.
   Decision: (a) for M4; (b) if analysts report wrong rejections in practice.

## Non-goals

No hypothesis or Hypothesis Studio, no LLM or model call, no automatic rating or
proposal generation, no live provider call, no QRadar API or AQL, no DRAPE or
Athar integration, no report export, no validation outcomes, no scheduler, no
customer portal, no capability framework, no change to M1/M2/M3 table shapes
beyond the additive objects above, no backfill of existing relevance rows, and no
offensive automation.

## Sources

| Source | Use |
| --- | --- |
| `docs/cyberjab/product-spec.md:11-12`, `:25` | Relevance dimensions, Admiralty, lineage, M4 acceptance |
| `docs/cyberjab/spec-m2-customer-context-pir.md:371-398`, `:432-488`, `:677-698` | Relevance model, forcing rules, migration rules |
| `docs/cyberjab/spec-m3-threadlinqs-ingestion.md:19-24`, `:169-284`, `:558-562`, `:647-651` | Shared store, claims, audit, cross-store boundary, tombstone retention |
| `docs/cyberjab/security-model.md:21-29` | Shared vs customer-private boundaries |
| `backend/shared_intel.py:36`, `:87-90`, `:191-206`, `:598-638`, `:1087-1189`, `:1385-1415` | Store version, canonical hash, schema, dedup, provenance, tombstone |
| `backend/customer_context.py:18-29`, `:122-169`, `:264-279`, `:1315-1392`, `:1451-1460`, `:1506-1522` | Capabilities, schema, effective values, relevance views |
| `backend/customer_context_routes.py:195`, `:227-233`, `:382-403` | Claim-target relevance, evidence seam, M3 relevance routes |
| `backend/shared_intel_routes.py:39-70`, `:102-120` | Workforce dependency and error mapping |
| `backend/main.py:618-626`, `backend/customer_registry_routes.py:34-46` | Router mounting, `no-store` and `X-Request-ID` |
| `backend/auth_service.py:167`, `:285` | Roles `admin` and `analyst` only |
