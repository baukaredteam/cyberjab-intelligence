# M4 — Intelligence assessment

Status: specification draft for review. No implementation, no provider call, no
model call and no merge is included in this branch. This document does not
approve delivery, a migration or a deployment.

## Scope

M4 adds the assessment layer on top of the merged M2 and M3 stores:

- two independent Admiralty scales — source reliability `A`–`F` and information
  credibility `1`–`6` — plus a separate analyst confidence and rationale, stored
  append-only with a version, an author, a derived review state and audit;
- an origin model and a lineage-aware corroboration count that reports the
  number of **distinct origins**, not the number of claims, reports or
  providers;
- business impact as a fourth customer relevance dimension, recorded next to
  the three M2 dimensions without re-implementing M2 arithmetic;
- a review queue for proposed ratings and machine-extracted claims with
  permitted transitions, reasons, audit and a self-review ban;
- a customer-scoped read of recorded relevance assessments.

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
`:263-268`). The third, cross-version claim deduplication, stays out of M4:
corroboration counts by proposition and origin instead, and carry-forward is an
open question below.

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

**Origin** — the provenance root of an evidence record: the entity from which
the report ultimately comes, not the surface that delivered it. One origin is
one line of reporting however many messages, dossiers, claims or provider
surfaces repeat it.

**Independent lines** — the count of distinct origins that currently support a
proposition through accepted claims. It is a count, never a probability, never
normalized and never a score.

**Proposition** — the existing claim key: `subject_type`, `subject_value`,
`predicate`, `object_type`, `object_value`
(`backend/shared_intel.py:199`). Two claims assert the same proposition when all
five fields match after the M3 normalization.

**Business impact** — an assessment of whether a proposition, if true, matters
to this customer's business: assets, processes, revenue, obligations or safety.
It is a fourth relevance dimension, not a severity, not a threat score and not
derived from industry or event volume.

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

Ratings, reviews and lineage concern **shared** evidence, so they live in the M3
shared store `backend/cyberjab_shared/intel.db`. Business impact and the
customer list concern **customer** relevance, so they live in the M2 store
`backend/customer_private/context.db`. No table is added to the workforce store
or to `registry.db`.

The scoping decision is explicit:

- Admiralty assessments, reviews and origins are **evidence-scoped and shared**.
  They carry no customer id and are visible to every active workforce session,
  exactly as M3 evidence is (`docs/cyberjab/spec-m3-threadlinqs-ingestion.md:179-181`).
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
label `Threadlinqs Intelligence`, written with `INSERT OR IGNORE` during store
initialization beside the existing provider seed
(`backend/shared_intel.py:609-631`). No origin row holds provider text.

`origin_key` is lowercased and trimmed before insert. It is authored by an
analyst or seeded; it is never built from provider text and never resolved from
a URL. A trigger fixes `id`, `origin_key`, `origin_kind` and `label` after
insert. A mislabelled origin is not edited: it stops being assigned, and its
history keeps what was decided when it was.

#### `evidence_origin_assignments`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `evidence_record_id` | TEXT | NOT NULL, FK `evidence_records(id)` |
| `origin_id` | TEXT | NOT NULL, FK `evidence_origins(id)` |
| `note` | TEXT | NOT NULL, 1–1000 chars: why these records share this origin |
| `supersedes_id` | TEXT | NULL, FK `evidence_origin_assignments(id)` |
| `created_at`, `created_by` | TEXT | NOT NULL |

Index `(evidence_record_id, created_at DESC, id)`. Triggers reject `UPDATE` and
`DELETE` (append-only) and reject an insert whose `supersedes_id` names an
assignment of another evidence record. SQLite cannot express "exactly one
effective assignment" as a constraint, so the service enforces it inside
`BEGIN IMMEDIATE`: the new row must name the current effective assignment, or be
the first for that record; anything else is `409`.

**Effective origin** is derived, never stored: the newest assignment for the
record, else the seeded provider origin. A record with no assignment therefore
has origin `provider:threadlinqs`. A missing assignment is a real answer, not a
gap to be filled heuristically.

#### `admiralty_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `evidence_record_id` | TEXT | NULL, FK `evidence_records(id)` |
| `claim_id` | TEXT | NULL, FK `evidence_claims(id)` |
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
not ratings
([AI-facing read contract](#ai-facing-read-contract-forward-compatibility-with-m5)).

#### `reviews`

One append-only journal for both reviewable kinds.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | TEXT | PK, UUID |
| `assessment_id` | TEXT | NULL, FK `admiralty_assessments(id)` |
| `claim_id` | TEXT | NULL, FK `evidence_claims(id)` |
| `from_state` | TEXT | NOT NULL, `PROPOSED`, `ACCEPTED`, `REJECTED`, `NEEDS_EVIDENCE` |
| `to_state` | TEXT | NOT NULL, same set, `to_state != from_state` |
| `reason_code` | TEXT | NULL; `INSUFFICIENT_SOURCE`, `SINGLE_ORIGIN`, `CONTRADICTED`, `OUTDATED`, `NOT_RELEVANT` |
| `note` | TEXT | NULL, 1–2000 chars when set |
| `actor_id` | TEXT | NOT NULL, workforce UUID |
| `request_id` | TEXT | NOT NULL |
| `created_at` | TEXT | NOT NULL |

Constraints: `CHECK((assessment_id IS NULL) != (claim_id IS NULL))`; index
`(created_at DESC, id)`; index on `assessment_id`; index on `claim_id`;
triggers reject `UPDATE`, `DELETE` and `from_state = to_state`. No column stores
provider text.

**Effective review state** is derived: the `to_state` of the newest `reviews` row
for the subject, else `PROPOSED`. For claims the M3 column
`evidence_claims.review_state` stays the *recorded insert state*
(`backend/shared_intel.py:199`); M4 never updates it, and every response returns
both `recorded_review_state` and `review_state`.

### `context.db` additions

One table, additive, in the existing `SCHEMA` list
(`backend/customer_context.py:122-169`).

#### `business_impact_assessments`

| Column | Type | Constraints |
| --- | --- | --- |
| `assessment_id` | TEXT | PK, FK `relevance_assessments(id)` |
| `business_impact` | TEXT | NOT NULL, `MATCHED`, `PARTIALLY_MATCHED`, `NOT_MATCHED`, `UNKNOWN` |
| `rationale` | TEXT | NOT NULL, 1–2000 chars |
| `created_at`, `created_by` | TEXT | NOT NULL |

Triggers reject `UPDATE` and `DELETE`, and reject a second row for one
assessment. The row is written in the same transaction as the relevance row it
belongs to; a failure writes neither.

Existing M2 and M3 relevance rows keep no business impact row. Their effective
business impact is `UNKNOWN` with `reason_code=BUSINESS_IMPACT_UNRECORDED`, and
no existing row is rewritten. This is why no version bump and no backfill is
needed.

### Additive migration and schema versions

| Store | Change | Version | Existing dev databases |
| --- | --- | --- | --- |
| `intel.db` | new tables, indexes, triggers, one seeded origin | stays `1`; `_apply_schema` already runs on every open (`backend/shared_intel.py:621-631`) | objects appear on the next open; rows are untouched; no reimport, no rewrite |
| `context.db` | new table and triggers | stays `1`; `_ensure_schema` already runs on every open (`backend/customer_context.py:242-273`) | objects appear on the next open; exactly one `schema.ensure` audit event is written by the open that adds them, none on a reopen |

No `user_version` bump, no downgrade path and no data migration. Rolling back
M4 means restoring the previous `intel.db` and `context.db`; M1, M2 and M3 rows
are unaffected. A future destructive change needs a new version and an
owner-approved plan, as M2 already requires
(`docs/cyberjab/spec-m2-customer-context-pir.md:677-698`).

`_ensure_schema` in `customer_context.py:267-273` currently adds only
`SCOPE_COLUMNS` with `ALTER TABLE`. M4 does not extend that loop: the new table
is created by `CREATE TABLE IF NOT EXISTS` in `SCHEMA`, which
`_apply_schema` already executes on every open.

## Rules

These rules are normative and each has a test.

### Admiralty applied to an evidence record

1. A rating names exactly one evidence record (`evidence_record_id`) or one
   claim (`claim_id`); the target must belong to provider `threadlinqs`.
2. The evidence record must be `is_current=1`, `state='ACTIVE'` and not
   tombstoned. `LOCKED` and `TOMBSTONED` are refused with `409`; an unknown id is
   `404`.
3. `source_reliability` describes the record's effective origin, not the
   provider's self-description. A rating never copies, translates or rounds a
   provider field.
4. The pair is stored as two independent values. There is no combined code
   column, no "Admiralty string" parser and no ordering between pairs.
5. A rating is a proposal from creation. It becomes usable for corroboration
   only after a different workforce user accepts it.
6. Version 1 is the only version that may omit `supersedes_id`. Every later
   version must name the newest version of the same target; otherwise `409`.
   A new version does not inherit review state and starts `PROPOSED`.
7. Only the newest version of a target may be reviewed. An older version stays
   readable but its review chain is frozen.
8. If the rated evidence record later stops being current, the rating stays
   readable and is reported with `evidence_current=false`; it cannot be
   reviewed and it does not contribute to any count.
9. Ratings are never deleted. A tombstone hides the target through the read
   rules below; the rating row and its audit stay.

### Admiralty applied to a claim

1. A claim rating rates the claim's content, not its evidence record. The claim's
   evidence record must satisfy the same current/active test.
2. `source_reliability` still describes the origin behind the claim, which is the
   origin of the claim's evidence record unless an assignment says otherwise.
3. Credibility at claim level and at record level may differ. M4 does not
   reconcile them, does not pick one, and does not prefer claim-level ratings in
   a count. Both are returned as recorded.
4. Claim ratings and claim reviews are separate: a rating is an opinion about
   the claim; a review is the accept/reject decision that makes the claim usable
   in corroboration. A claim can be accepted with no rating, and rated while
   still proposed.

### Origin and lineage

1. Every evidence record has exactly one effective origin.
2. An origin is a provenance root. A provider, a feed, a reseller, a blog that
   repeats a vendor report and a second dossier that rewrites the same report
   are one origin when they trace to the same root.
3. The default is the provider origin `provider:threadlinqs`. This is deliberate
   and conservative: with one provider, ten Threadlinqs dossiers are one line of
   reporting until a human records that they trace to different roots.
4. A distinct origin requires an assignment with a non-empty note that states the
   basis (for example a vendor attribution present in the dossier). The note is
   analyst text, not provider text, and the service does not parse the dossier to
   guess an origin.
5. Assignments are append-only and linear: the second assignment for a record
   must supersede the current effective assignment. A correction is a new
   assignment, never an edit.
6. Origin keys are normalized to lowercase and trimmed. Two assignments with the
   same key share one origin and therefore one line.
7. Only the newest assignment is effective; superseded assignments stay readable
   as history and are never counted.
8. An evidence record that is tombstoned, not current, or `LOCKED` contributes
   no line.

### Independent line count

For a proposition `P` (the five claim key fields):

1. Consider current, `ACTIVE`, non-tombstoned evidence records of this
   installation's provider.
2. For each record, consider only the claims on its **current version** whose
   proposition equals `P` and whose effective review state is `ACCEPTED`.
3. Collect the effective origin of each such record; the count is the number of
   **distinct origins**, not the number of claims, records, versions or
   providers.
4. A record whose origin differs from the seed but was never assigned is not
   possible: unassigned means the seed origin.
5. Ratings, credibility, confidence, severity, provider values and dates never
   affect the count.
6. The response reports `basis=DISTINCT_ORIGINS`, the origins with at most 10
   evidence ids each and a `truncated` flag, and the excluded claim counts. It
   contains no title, summary, body, fields or rationale.
7. The count is capped at 100 lines with `truncated=true`; a cap is reported, not
   hidden.
8. Because claim review is per claim row, an evidence update creates new claim
   rows that start `PROPOSED`, so the count can drop until the new rows are
   reviewed. This is deliberate: the analyst accepted an assertion about a
   specific content version. Cross-version carry-forward is an open question,
   not an implicit behaviour.

### Customer relevance for an assessment

M4 does not re-implement M2. The M3 evidence relevance route keeps its contract
and gains two optional body fields and three response fields
(`backend/customer_context_routes.py:399-403`):

- body `business_impact` — optional; one of the four relevance values;
- body `business_impact_rationale` — required when `business_impact` is present,
  1–2000 chars;
- response `business_impact` — `{recorded, effective}`;
- response `assessment_overall`;
- response `reason_codes` extended with `BUSINESS_IMPACT_UNRECORDED`.

Rules:

1. The three M2 dimensions, the M2 forcing rules, the M2 reason-code order and
   the M2 `overall` stay exactly as merged. M4 consumes `overall` as an input and
   never recomputes it.
2. Business impact is a fourth, independent judgment. It is not gated on
   inventory and it is not downgraded by missing or stale inventory: a customer
   can care about a proposition without having telemetry for it.
3. `business_impact` needs a rationale in every case, including `UNKNOWN` (why it
   is unknown). Without a row, the effective value is `UNKNOWN` and the code is
   `BUSINESS_IMPACT_UNRECORDED`.
4. `NOT_MATCHED` and `PARTIALLY_MATCHED` for business impact require a named
   business element in the rationale: an asset class, a process, a revenue line,
   an obligation or a safety impact. "Not relevant" alone is not a rationale.
5. `assessment_overall` is derived in this order:
   - `UNKNOWN` when the M2 `overall` is `UNKNOWN` or the business impact is
     `UNKNOWN`;
   - `NOT_MATCHED` when applicability is `NOT_MATCHED`;
   - `MATCHED` only when the M2 `overall` is `MATCHED` and the business impact is
     `MATCHED`;
   - `PARTIALLY_MATCHED` otherwise.
6. `reason_codes` keeps the M2 order and appends `BUSINESS_IMPACT_UNRECORDED`
   last, so `reason_code` (the first entry) is unchanged for every existing row
   and for every M2/M3 test.
7. The M2 PIR-scoped relevance route is unchanged and accepts no business
   impact; mirroring it is an open question, not a silent behaviour change.
8. A customer-scoped list of assessments is added for the "by customer and by
   date" view: `GET /customers/{customer_id}/assessments`. It reads recorded
   relevance rows and their business impact; it writes nothing and reviews
   nothing.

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

Two subjects share one state machine: an Admiralty assessment and a claim.

| From | Decision | To | Allowed | Conditions |
| --- | --- | --- | --- | --- |
| `PROPOSED` | `ACCEPT` | `ACCEPTED` | yes | actor ≠ author; target current and `ACTIVE` |
| `PROPOSED` | `REQUEST_EVIDENCE` | `NEEDS_EVIDENCE` | yes | actor ≠ author; note required |
| `PROPOSED` | `REJECT` | `REJECTED` | yes | actor ≠ author; note required |
| `NEEDS_EVIDENCE` | `ACCEPT` | `ACCEPTED` | yes | actor ≠ author |
| `NEEDS_EVIDENCE` | `REJECT` | `REJECTED` | yes | actor ≠ author; note required |
| `NEEDS_EVIDENCE` | `REQUEST_EVIDENCE` | `NEEDS_EVIDENCE` | no | `409`, no-op is not a transition |
| `ACCEPTED` | any | any | no | `409 NEW_VERSION_REQUIRED`; a changed judgment is a new version |
| `REJECTED` | any | any | no | `409 NEW_VERSION_REQUIRED` |
| any | any | `PROPOSED` | no | `422`; proposals are created, not restored |
| any | any | any | no | target tombstoned, not current, or not the newest version: `409` |

Additional rules:

1. The author of a proposal is `created_by`. Self-review is `403
   SEPARATION_OF_DUTIES` for all three decisions, not only for acceptance;
   withdrawing one's own proposal is not modelled.
2. The state written in a review row is `from_state` as observed inside the
   write transaction. A stale `from_state` cannot be supplied by the client.
3. Two concurrent reviews of one `PROPOSED` subject: exactly one `201`, the
   other `409`, because the transition is checked under `BEGIN IMMEDIATE`.
4. `AUTOMATION` authors cannot review anything; only an active workforce actor
   can. Neither M4 nor M5 creates an `AUTOMATION` rating, so this is a forward
   invariant with a test. Enabling machine-authored ratings needs a separate
   approved spec.
5. A review never changes the recorded rating values, the claim text or the
   evidence row. It only appends a journal row.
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
default, newest first, with optional `state`, `subject_type` (`ADMIRALTY` or
`CLAIM`), `since`, `until` (inclusive UTC dates on `created_at`), `evidence_id`,
and `origin` filters. Pagination filters before counting.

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
(`backend/customer_registry_routes.py:34-46`). Errors use the FastAPI
`{"detail": "<string>"}` shape; clients and tests assert status codes, not text.

| Status | Meaning |
| --- | --- |
| `401` | Missing, inactive or workstation-mode identity |
| `403` | Not a Team Server deployment; self-review; separation of duties |
| `404` | Unknown, foreign or hidden id, including a tombstoned target and a malformed UUID |
| `409` | State conflict: illegal transition, non-newest version, superseded or locked target, missing `supersedes_id`, duplicate concurrent review |
| `422` | Unknown body key, invalid code, missing rationale or note, invalid limit or date |
| `503` | Store unavailable or schema version unsupported |

No new capability is introduced. Rating, claim review and origin assignment need
an active workforce session, matching M3's shared read boundary and M2's
actor-level separation of duties
(`docs/cyberjab/spec-m2-customer-context-pir.md:108-118`). The customer assessment
list needs the M2 grant and returns the uniform customer `404`.

### Routes

| Method and path | Permission | Purpose |
| --- | --- | --- |
| `POST /intel/assessments` | Active workforce | Propose an Admiralty rating for one evidence record or claim |
| `GET /intel/assessments?evidence_id=&claim_id=&state=&limit=&offset=` | Active workforce | Rating history; identifiers and codes only |
| `GET /intel/assessments/{id}` | Active workforce | One rating with target identifiers and state |
| `GET /intel/reviews?state=&subject_type=&since=&until=&evidence_id=&origin=&limit=&offset=` | Active workforce | Review queue |
| `POST /intel/reviews` | Active workforce, actor ≠ author | Accept, reject or request evidence |
| `POST /intel/evidence/{id}/origins` | Active workforce | Assign the effective origin of one evidence record |
| `GET /intel/evidence/{id}/origins` | Active workforce | Effective origin and assignment history |
| `GET /intel/claims/{id}/corroboration` | Active workforce | Independent lines for the claim's proposition |
| `GET /intel/assessment-bundles?claim_id=…` | Active workforce | Accepted assessment snapshot with schema version and digest, 1–50 claims |
| `POST /customers/{customer_id}/evidence/{evidence_id}/relevance` | Grant + `PIR_MANAGE` (existing) | Unchanged route; optional business impact fields |
| `GET /customers/{customer_id}/assessments?since=&until=&business_impact=&limit=&offset=` | Grant | Customer assessment list |

Paths above are relative to `/api/mssp`. `POST /intel/reviews` replaces two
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
`created_at`, `created_by` and, when the target is an evidence record, its
`origin_key` and `origin_kind`. It carries no provider text.

`POST /intel/reviews`:

```json
{"subject_type": "ADMIRALTY", "subject_id": "…", "decision": "REJECT",
 "reason_code": "SINGLE_ORIGIN", "note": "all three dossiers share one origin"}
```

`decision` maps to `to_state` as `ACCEPT→ACCEPTED`,
`REJECT→REJECTED`, `REQUEST_EVIDENCE→NEEDS_EVIDENCE`. `subject_id` resolves to
`assessment_id` or `claim_id` by `subject_type`. `note` is required for
`REJECT` and `REQUEST_EVIDENCE`. A success returns `201` with the journal row
plus the subject's new derived `review_state`. A refusal returns `403`
(self-review) or `409` with a fixed `reason_code`, writes a `deny` audit row and
writes no journal row.

A queue item is
`{subject_type, subject_id, evidence_record_id, claim_id, state, from_state,
source_reliability, information_credibility, analyst_confidence, rationale,
proposition, author_id, author_kind, version, created_at}`. `rationale` is
present for a rating, `proposition` for a claim, and the rating fields are absent
for a claim with no rating. The proposition is the M3 claim key, which the M3
claims read already returns; no title, summary, body or evidence text is added.

`POST /intel/evidence/{id}/origins`:

```json
{"origin_key": "vendor-report:acme-2026-11", "origin_kind": "VENDOR_REPORT",
 "label": "Acme vendor report, November 2026",
 "note": "dossier attributes the sample to this vendor report",
 "supersedes_id": null}
```

The origin is created when the key is new. `supersedes_id` must be the current
effective assignment, else `409`. A success returns `201` with the effective
origin and the assignment id.

`GET /intel/claims/{id}/corroboration`:

```json
{"claim_id": "…", "basis": "DISTINCT_ORIGINS", "independent_lines": 2,
 "proposition": {"subject_type": "THREAT", "subject_value": "TL-2026-0001",
                 "predicate": "uses_technique", "object_type": "TECHNIQUE",
                 "object_value": "T1059"},
 "origins": [{"origin_id": "…", "origin_key": "provider:threadlinqs",
              "origin_kind": "PROVIDER", "evidence_ids": ["…"], "truncated": false}],
 "considered_claims": 3,
 "excluded": {"not_accepted": 2, "superseded": 1, "tombstoned": 0},
 "truncated": false}
```

`independent_lines` is the length of `origins`. No other computed field exists,
so no client can turn the count into a percentage.

`GET /customers/{customer_id}/assessments` items reuse the M3 relevance view and
add `business_impact: {recorded, effective}` and `assessment_overall`. Filters
apply before counts and pagination, as in M1. A foreign, malformed or missing
customer returns the uniform customer `404`.

### Limits

| Item | Limit |
| --- | --- |
| `rationale` | 1–2000 chars |
| review `note` | 1–2000 chars; required for `REJECT` and `REQUEST_EVIDENCE` |
| `reason_code` | one of the five fixed codes, never free text |
| `origin_key` | 3–200 chars, `^[a-z0-9][a-z0-9._:-]{2,199}$` |
| `origin.label` | 1–300 chars |
| origin `note` | 1–1000 chars |
| assignments per evidence record | unbounded history, one effective |
| evidence ids per origin in a corroboration response | 10, then `truncated=true` |
| independent lines | 100, then `truncated=true` |
| pagination | `limit` 1–100 default 50, `offset` ≥ 0 |
| versions per target | unbounded, one reviewed at a time |

## AI-facing read contract (forward compatibility with M5)

M5's generator consumes assessments; it never writes them. To keep that boundary
one-directional and to stop M5 from stitching its own view, M4 adds one read-only
projection and three invariants.

### `GET /intel/assessment-bundles`

`GET /api/mssp/intel/assessment-bundles?claim_id=…&claim_id=…` accepts 1–50 claim
ids and returns one machine-readable snapshot per claim:

```json
{"schema_version": "m4.assessment-bundle.v1",
 "generated_at": "2026-11-28T12:00:00Z",
 "items": [{"claim_id": "…", "evidence_record_id": "…",
            "proposition": {"subject_type": "THREAT", "subject_value": "TL-2026-0001",
                            "predicate": "uses_technique", "object_type": "TECHNIQUE",
                            "object_value": "T1059"},
            "assessment": {"id": "…", "version": 2, "source_reliability": "B",
                           "information_credibility": "3",
                           "analyst_confidence": "MODERATE",
                           "review_state": "ACCEPTED"},
            "assessment_state": "RATED",
            "origin": {"origin_id": "…", "origin_key": "provider:threadlinqs",
                       "origin_kind": "PROVIDER"},
            "independent_lines": 1, "basis": "DISTINCT_ORIGINS",
            "excluded": {"not_accepted": 0, "superseded": 0, "tombstoned": 0},
            "truncated": false,
            "digest": "sha256:…"}],
 "missing": ["claim-id-without-accepted-assessment"]}
```

Rules:

1. Only `ACCEPTED`, current, non-tombstoned claims are included. A claim with an
   `ACCEPTED` rating carries it and `assessment_state=RATED`; a claim with no
   accepted rating is included with `assessment=null` and
   `assessment_state=UNRATED`. Unknown credibility is an input, not an
   exclusion. `PROPOSED` and `REJECTED` ratings never appear. Claims that are
   `PROPOSED`, `REJECTED`, tombstoned, superseded or unknown appear in `missing`
   as identifiers only. Absence is never reported as a zero rating.
2. The bundle carries no `rationale`, `note`, provider title, summary, body or
   `fields_json`. Free analyst text is excluded by construction, so an M5 prompt
   builder cannot forward it by accident.
3. `digest` is SHA-256 over a canonical JSON of the item without `digest` (sorted
   keys, UTF-8, no whitespace): claim id, proposition, assessment id and version
   (or `null` when unrated), origin id and independent line count. It binds an AI
   proposal to the exact inputs it saw; a later M4 change produces a different
   digest and is detectable as `STALE_INPUT`.
4. `schema_version` is a constant. Any change to the item shape increments it,
   and M5 refuses an unknown value instead of guessing.
5. Unknown or malformed claim ids are omitted from `items`, listed in `missing`
   and return the same body whether the id exists elsewhere or not. Evidence is
   shared, so this route exposes no customer existence.
6. The route reads only `intel.db`, writes nothing, calls no model, opens no
   socket, returns `Cache-Control: no-store` and is capped at 50 ids (`422`
   above the cap).

### Invariants M5 relies on

1. Every reliability and credibility value, including `F` and `6`, is a valid
   input to a hypothesis. No code value blocks acceptance and none triggers an
   automatic rejection; a low or unknown code changes wording and caveats only.
2. `NEEDS_EVIDENCE` is a real state, not an absence. M5 maps it to
   `NEEDS_EVIDENCE`, never to `REJECTED`.
3. `author_kind=AUTOMATION` remains unused. M5's generator writes hypotheses, not
   ratings; machine-authored ratings need a separate approved spec.

## Untrusted content isolation

M4 adds no new channel for provider text:

1. Ratings, origin notes and review notes are workforce text. They are stored,
   returned and audited as data, and the frontend renders them with
   `textContent`, never `innerHTML`.
2. Corroboration, origin and assessment responses carry identifiers, codes and
   counts; they carry no title, summary, body, fields or claims text.
3. The M4 read paths never echo provider values into a rating. A provider
   `confidence` stays in `fields_json`, unchanged.
4. No M4 route calls a model, opens a socket, resolves a URL or executes
   anything. There is no live provider path in M4.
5. Origin keys are analyst-authored or seeded. They are never derived from feed
   text, a URL or a provider id pattern.
6. Rationale and notes are shared text. An analyst must not paste
   customer-private content into them; the audit records who wrote what and
   when, and the frontend labels the fields "shared, visible to all workforce
   users".

## Test scenarios

1. Opening a version-1 `intel.db` created before M4 adds the four tables, the
   seed origin and the indexes without a version bump; existing evidence, claims
   and audit rows are byte-identical afterwards.
2. Opening a version-1 `context.db` created before M4 adds
   `business_impact_assessments` and writes exactly one `schema.ensure` audit
   event; a reopen writes none.
3. An imported threat with no assignment reports effective origin
   `provider:threadlinqs` with kind `PROVIDER`.
4. Two evidence records assigned to one origin produce `independent_lines=1`;
   assigning one of them to a second origin produces `2`.
5. Ten Threadlinqs dossiers asserting one proposition with default origins
   produce `independent_lines=1`, not `10`.
6. A second assignment without `supersedes_id` returns `409` and writes nothing;
   with the correct `supersedes_id` it becomes effective, the previous row stays
   readable, and corroboration uses only the effective origin.
7. Corroboration counts only `ACCEPTED` claims on current, `ACTIVE` evidence: a
   default `PROPOSED` claim contributes nothing, a `REJECTED` claim contributes
   nothing, and accepting one claim raises the count by one origin.
8. A claim on a superseded evidence version does not contribute, and its
   recorded acceptance is still readable in the claim history.
9. Tombstoning a record removes its line from a shared proposition and returns
   `404` for its own corroboration; the rating and audit rows survive and the
   text stays empty.
10. A corroboration response contains no `title`, `summary`, `body`, `fields` or
    `rationale` keys and reports `basis=DISTINCT_ORIGINS`; rating and queue
    responses carry the analyst rationale but no provider title, summary, body or
    fields.
11. An evidence rating stores `A`–`F` and `'1'`–`'6'` separately with version 1,
    author, confidence and rationale, and reports `review_state=PROPOSED`.
12. `G`, `0`, `7`, an integer `1`, an empty rationale and an unknown body key
    each return `422`; provider `confidence` in evidence fields is never accepted
    as a rating.
13. A second rating of the same target without `supersedes_id` returns `409`;
    with the newest version id it creates version 2 and marks the older version
    `latest_version=false`.
14. The author accepting their own rating returns `403`, writes a `deny` audit
    row and no review row; a second active user gets `201`, the derived state is
    `ACCEPTED`, and exactly one `allow` audit row exists.
15. `REJECT` and `REQUEST_EVIDENCE` without a note return `422`;
    `NEEDS_EVIDENCE → NEEDS_EVIDENCE` returns `409`.
16. `ACCEPTED` is terminal: any further decision returns `409
    NEW_VERSION_REQUIRED`; a new version returns to `PROPOSED` and can be
    reviewed.
17. Two concurrent reviews of one proposal produce exactly one `201` and one
    `409`, with one review row and one `allow` audit row.
18. Rating a `LOCKED` or tombstoned record returns `409` or `404`; a rating whose
    evidence version later becomes superseded reports `evidence_current=false`,
    cannot be reviewed and is excluded from corroboration.
19. Reviewing a claim writes a `reviews` row only; `evidence_claims.review_state`
    keeps its M3 value and the response shows both recorded and effective states.
20. A customer B analyst gets the uniform customer `404` for customer A's
    assessment list and A's evidence relevance, and A's counts do not change;
    customer A reads both.
21. The M3 evidence relevance body without business impact still returns `201`
    and reports `business_impact.effective=UNKNOWN`, unchanged M2 values, and
    `BUSINESS_IMPACT_UNRECORDED` in `reason_codes`.
22. With no verified inventory, applicability and feasibility are `UNKNOWN` with
    `INVENTORY_MISSING` as the first code, a submitted business impact is kept,
    and `assessment_overall=UNKNOWN`.
23. `business_impact=NOT_MATCHED` with a named business element is accepted with
    no inventory, while applicability stays `UNKNOWN`; an empty rationale is
    `422`.
24. `assessment_overall` follows the stated order for the four combinations of
    M2 `overall` and business impact, including `NOT_MATCHED` over `MATCHED`.
25. The customer assessment list filters by `since`, `until` and
    `business_impact`, filters by customer before count and offset, and a
    malformed customer UUID returns the same `404` body as a foreign one.
26. Every new route returns `401` without a session and `403` in workstation or
    non-Team-Server mode; no row is written on either path.
27. Schema scan: no credential column, no provider text column, no copied
    `title`/`summary` in the M4 tables; `shared_audit` rows contain identifiers
    and codes only, never rationale or note text.
28. The full M2 and M3 suites pass unchanged, including reason-code order,
    inventory forcing, tombstone behaviour, import dedup and the M3 relevance
    route.
29. Two bundle requests for the same accepted inputs return the same `digest`;
    a new accepted assessment version changes it; a `PROPOSED` rating leaves the
    accepted claim in `items` as `UNRATED` with `assessment=null`, and a
    non-accepted claim appears only in `missing`.
30. A bundle response contains no `rationale`, `note`, `title`, `summary`,
    `body` or `fields_json` keys, carries `schema_version` and at most 50 ids,
    and returns `422` for 51 ids.
31. An `AUTOMATION` rating cannot be created through any M4 route, and M5 keeps
    that invariant; a request that sets `author_kind` is `422`.

## Acceptance criteria

A1. `docs/cyberjab/spec-m4-assessment.md` lands on `m4/cti-20-assessment-spec`
from `ce28b8d` and changes no file outside `docs/cyberjab/`.

A2. A rating stores `A`–`F` and `1`–`6` as two independent values with version,
author, confidence, rationale and audit; no API or schema artefact exposes an
average, a percentage, a composite score or a numeric conversion.

A3. A proposed rating becomes usable only after a different active workforce
actor accepts it; self-review is refused for every decision with a `deny` audit
row.

A4. The review journal is append-only, every transition is one of the permitted
ones, terminal states are terminal, and a stale or concurrent transition returns
`409` without a second row.

A5. Ten reports sharing one origin count as one independent line; two distinct
origins count as two; the response states `basis=DISTINCT_ORIGINS` and no
probability or normalized value is produced anywhere.

A6. Unassigned evidence has the provider origin; an origin change is a new
append-only assignment; the count uses only the effective origin.

A7. Business impact is recorded as a fourth dimension with a rationale, is not
inventory-gated, and does not change the M2 recorded values, the M2 `overall`,
the M2 reason-code order, or the M2 PIR route.

A8. `assessment_overall` is `UNKNOWN` whenever the M2 `overall` or business
impact is `UNKNOWN`; a missing or unverified inventory never yields
`NOT_MATCHED`.

A9. Both stores open at the existing schema version, gain the M4 objects on open,
needed no data migration, and left every pre-existing row unchanged.

A10. Every new response carries `Cache-Control: no-store` and `X-Request-ID`;
statuses follow the table; no response contains provider text where it is not
needed.

A11. Customer A and customer B cannot read each other's assessments, evidence
relevance or counts through any new route, and shared ratings expose no customer
identifier.

A12. The M1, M2 and M3 test suites pass unchanged with M4 in place.

A13. The assessment bundle returns accepted inputs only, excludes free text,
carries a stable `schema_version` and a digest that changes when an accepted
version changes, and is capped at 50 claims.

## Security and isolation

1. **Server authorization on every route.** The M3 `workforce` dependency is the
   only identity path for `/intel/…`
   (`backend/shared_intel_routes.py:47-54`). The customer list reuses the M2
   `_open` grant check and returns the uniform `404`
   (`backend/customer_context.py:315-316`).
2. **No customer accounts and no new identity.** M4 adds no authentication path,
   no token, no role and no capability. Roles stay `admin` and `analyst`
   (`backend/auth_service.py:167`, `:285`).
3. **Self-review is refused** for ratings and claims, by actor id, matching M2's
   actor-level separation of duties. This is a one-person-with-two-accounts
   control, not a two-person control; the inherited M1 limit applies unchanged.
4. **Shared text is labelled.** Rationale and notes are visible to all workforce
   users. The UI labels them and the audit records authorship; a pasted customer
   name is a residual risk no schema can prevent.
5. **No cross-store writes.** `intel.db` never opens `context.db`; the customer
   store reads shared provenance through one injected function
   (`backend/customer_context_routes.py:227-233`).
6. **Tombstone continuity.** A tombstoned target disappears from lists, counts
   and detail reads; ratings and audit keep identifiers only, so a takedown is
   not bypassed through the assessment surface.
7. **Audit.** Addition to `shared_audit`: `admiralty.create`, `admiralty.review`,
   `origin.create`, `origin.assign`, `claim.review`; `allow` on success, `deny`
   on refusal, with `request_id` and no text. `context_audit` gains
   `assessment.list`; `relevance.create` is reused.
8. **Concurrency.** Version, origin and transition checks run under
   `BEGIN IMMEDIATE`; unique indexes are the final guard.
9. **No egress.** No route in M4 can open a socket, call a model or fetch a URL.

## Regression M1–M3

- `registry.db` and every M1 route are untouched.
- `relevance_assessments` gains no column and keeps its append-only triggers;
  M2 arithmetic and reason-code order are unchanged, and the new code is appended
  last.
- The M2 PIR relevance route is unchanged; an old body still works.
- `evidence_records`, `evidence_claims` and the import path are unchanged; M4
  only adds tables and reads. `evidence_claims.review_state` is never updated.
- `shared_audit` gains new action strings but no shape change.
- The existing M3 relevance panel (`frontend/evidence-library.js`) keeps working;
  the new fields are additive.
- Both stores still open at version 1 and still fail closed on an unknown
  version.

## Delivery slices

Each slice is one PR with its own tests and no merge before green.

| Slice | Title for Linear | Kind | Depends on |
| --- | --- | --- | --- |
| M4.1 | Admiralty ratings, claim and rating review queue (backend) | backend | merged M2/M3 |
| M4.2 | Evidence origins and lineage-aware corroboration (backend) | backend | M4.1 (claims must be acceptable to count) |
| M4.3 | Business impact on customer relevance and assessment list (backend) | backend | merged M2/M3; parallel to M4.1/M4.2 |
| M4.4 | Evidence rating panel and review queue (frontend) | frontend | M4.1 |
| M4.5 | Origin, corroboration and customer assessment views (frontend) | frontend | M4.2 and M4.3 |
| M4.6 | AI-facing assessment bundle with digest and schema version (backend) | backend | M4.2 |

Order: M4.1 → M4.2 → M4.4, with M4.3 running in parallel, M4.6 after M4.2 and
M4.5 last. M4.4, M4.5 and M4.6 touch different files and can run in parallel once
their backends land. M4.6 blocks M5.4.

## Open questions

1. **Review permission.** M4 lets any active workforce user review, with only the
   self-review ban. Options: (a) keep role-only, consistent with M3 shared read
   and M2 separation of duties; (b) add a shared `ASSESSMENT_REVIEW` capability,
   which needs a capability store for shared intel because `context_permissions`
   is customer-context machinery. Recommendation: (a) for M4, (b) when M5 needs
   shared capabilities for hypothesis review.
2. **Default origin granularity.** Options: (a) one origin per provider, which
   makes every Threadlinqs dossier one line until proven otherwise; (b) one
   origin per provider object, which would manufacture independence. Recommendation:
   (a). A per-object default would let one feed corroborate itself.
3. **Cross-version claim review.** A provider content update resets claim review,
   so the line count can drop to zero until re-reviewed. Options: (a) accept the
   reset in M4; (b) carry acceptance forward by proposition key, which needs a
   claim identity across versions. Recommendation: (a) now, (b) with M5 where the
   hypothesis workflow already has to track propositions.
4. **Business impact on the M2 PIR route.** Options: (a) evidence-linked
   relevance only, keeping M2 byte-compatible; (b) mirror the two fields on the
   M2 route. Recommendation: (a) in M4, (b) as a separately reviewed additive
   change if analysts need impact without an evidence target.
5. **Ratings after tombstone.** Options: (a) keep the rating row and its audit,
   hide it from lists and detail reads; (b) purge analyst opinions with the
   provider text. Recommendation: (a) because the takedown targets provider
   content and the rating is our judgment, with the owner confirming the
   retention reading.
6. **Reliability inheritance.** A second artifact from an already accepted origin
   starts with no reliability suggestion. Options: (a) no inheritance in M4;
   (b) show the origin's newest accepted pair as an unsaved suggestion in the
   rating form, still requiring a human to submit and a second human to accept.
   Recommendation: (a), (b) as an M5 UI behaviour with no stored default.

Decisions taken for the M4 gate, which the owner may override: 1(a) role-only
review in M4, shared review capability when M5 needs it; 2(a) one provider origin
by default; 3(a) accept the claim-review reset in M4, detect the resulting digest
change in M5 as `STALE_INPUT`; 4(a) evidence-linked relevance only; 5(a) keep the
rating and its audit after a tombstone, with the retention reading still awaiting
owner confirmation; 6(a) no stored inheritance, with (b) an unsaved M5 suggestion
only. Only item 5 remains open for the owner.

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
| `docs/cyberjab/spec-m3-threadlinqs-ingestion.md:169-284`, `:558-562` | Shared store, claims, audit, cross-store boundary |
| `docs/cyberjab/security-model.md:21-29` | Shared vs customer-private boundaries |
| `backend/shared_intel.py:36`, `:191-206`, `:598-638`, `:1087-1189`, `:1356-1360`, `:1385-1415` | Store version, schema, dedup, provenance, tombstone |
| `backend/customer_context.py:18-29`, `:122-169`, `:264-279`, `:1315-1392`, `:1451-1460`, `:1506-1522` | Capabilities, schema, effective values, relevance views |
| `backend/customer_context_routes.py:227-233`, `:393-403` | Evidence seam and M3 relevance routes |
| `backend/shared_intel_routes.py:39-70`, `:102-120` | Workforce dependency and error mapping |
| `backend/main.py:618-626`, `backend/customer_registry_routes.py:34-46` | Router mounting, `no-store` and `X-Request-ID` |
| `backend/auth_service.py:167`, `:285` | Roles `admin` and `analyst` only |
