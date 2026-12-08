# ADR-009 - Claims, evidence and Admiralty ratings

- **Status:** accepted (finalized by M4-B)
- **Date:** 2026-12-08
- **Implementation:** M4-A and M4-B, migration `0027_assessment_claims_evidence`
- **Invariants:** INV-M4-01, INV-M4-02, INV-M4-03, INV-M4-04, INV-M4-05,
  INV-M4-06, INV-M4-07, INV-M4-09, INV-M4-10, INV-M4-11, INV-M4-14

## Context

M3 stops at "a report revision was ingested". It does not model what an analyst
asserts about that report, which exact source revision backs the assertion, or how
much confidence the analyst places in the source. M4 needs those rows before any
customer analysis or hypothesis can cite them, and it needs them without widening
the analyst API into provider internals.

The existing review path (`customers.revision_approvals`, `review.review_decisions`)
is bound to customer context revisions and hypothesis revisions. Reusing it for
claim decisions would either break the 0026 self-approval guard or force customer
semantics onto shared intelligence. It is therefore not reused.

## Decision

1. **New `assessment` schema with append-only rows.**
   `assessment.claims` stores one immutable row per revision; versions share a
   `claim_key`, with `UNIQUE(claim_key, revision_no)` and
   `UNIQUE(claim_key, content_digest)`. `assessment.evidence` attaches locator,
   relation (`SUPPORTS` / `CONTRADICTS` / `NONDIAGNOSTIC`), provenance and audit
   flags to a claim. `assessment.admiralty_ratings` stores the two independent
   human scales plus a separate analyst confidence.

2. **A claim is versioned by source, not by provider name.**
   Every claim and evidence row carries `source_ref_id` (NOT NULL, FK to
   `intelligence.source_refs`) and `source_revision_no`, plus a content digest.
   The DTO exposes only the opaque UUID. A new source revision produces a new
   claim revision; the old review stays as history and stops being active
   (derived `active`, M4-B). No provider name, protocol, spend or raw error is
   stored in this schema.

3. **Provenance and honest uncertainty are explicit.**
   `provenance` is one of `CURATED`, `RESEARCHED_ASSESSMENT`, `MACHINE_DERIVED`,
   `COMMUNITY`, `UPSTREAM_AI_LABEL`. `pending_research`, `caveat`, `truncated`,
   `freshness_basis` and `as_of` are columns, so a truncated payload or a stale
   engine view is auditable instead of being silently smoothed over.

4. **Admiralty is two independent codes, never a number.**
   `source_reliability` is `A`-`F` or NULL (UNKNOWN); `information_credibility`
   is `'1'`-`'6'` or NULL. Both are `varchar(1)` with CHECK constraints; there is
   no arithmetic, no average, no percentage and no composite rating column.
   `analyst_confidence` is `LOW` / `MODERATE` / `HIGH`.

5. **Single origin in M4 is a server constant.**
   A claim has one versioned source ref, so `independent_lines` is `1` and
   `confirmed_by_other_sources` is `false`. Neither is a client-writable column:
   the ORM exposes them as read-only properties and the definer projection
   returns the constants. Credibility `'1'` remains valid storage vocabulary but
   is unreachable through the API in M4 (it needs two independent origins); the
   API returns `SINGLE_ORIGIN`. Triangulation is the M7 waiver.

6. **Append-only privileges, forced RLS, definer reads.**
   The runtime role gets `INSERT` only on the new tables. It never gets `SELECT`,
   `UPDATE` or `DELETE`: shared rows are read through
   `assessment.authorized_claim_feed()` and
   `assessment.authorized_evidence_feed()`, both `SECURITY DEFINER` with a fixed
   `search_path`, mirroring `intelligence.authorized_report_feed()`. Every table
   has ENABLE+FORCE row security, an explicit migrator policy for the definer,
   and an `app.forbid_mutation()` trigger that blocks UPDATE/DELETE for every
   role.

7. **Claim reviews live in a new review table.**
   `review.assessment_reviews` has `subject_type` (`CLAIM` / `RATING`),
   `subject_id`, `decision`, `from_state`, `reviewer_id` and one row per subject.
   The INSERT policy is fail closed: the reviewer must equal
   `app.current_user_id()` and the latest `CLAIM_PROPOSED` / `ADMIRALTY_PROPOSED`
   audit event for the subject must exist with an actor different from the
   reviewer. Shared claim/rating audit rows have no customer id, so the author is
   read through the definer `assessment.latest_proposal_actor(...)`; a direct
   `EXISTS` under the scoped `audit_events_read` policy would always be false.
   `customers.revision_approvals`, `review.review_decisions` and the 0026 guard
   are untouched.

8. **Admiralty ratings and claim reviews are append-only API paths.**
   `POST /assessment/claims`, `/evidence`, `/admiralty-ratings` write immutable
   rows; `POST /assessment/claims/{id}:review` appends one decision on the exact
   revision. Author = reviewer is a 403 with a denial audit; an authorless row is
   403, never 500. A non-head revision, a second decision and a repeated decision
   after `REQUEST_EVIDENCE` are 409. An advisory lock on
   `(subject_type, subject_id)` plus `UNIQUE(subject_type, subject_id)` make 20
   concurrent decisions resolve to one 201 and nineteen 409s, never a 500.

9. **`active` is derived on read, never stored.**
   A review on claim revision N is active only for `ACCEPT` while N is the head
   revision of its `claim_key`. A new revision N+1 therefore makes the old
   approval inactive without an UPDATE; the decision row stays readable. Rows
   remain immutable and every UPDATE/DELETE is blocked by
   `app.forbid_mutation()`.

10. **The review policy derives from the proposed action set, not a drift-prone
    list.** `latest_proposal_actor` recognises exactly `CLAIM_PROPOSED` and
    `ADMIRALTY_PROPOSED`; a different action for the same subject is denied. The
    SQL probe pins that fixture (INV-M4-09, §4 #17). The dictionary is closed:
    TLP 2.0 is `CLEAR` / `GREEN` / `AMBER` / `AMBER+STRICT` / `RED` (NULL means
    UNKNOWN), severity is `CRITICAL` / `HIGH` / `MEDIUM` / `LOW` / `INFO`.

## Consequences

- A claim cannot exist without an exact source revision; a missing or unknown
  `source_ref_id` fails at the database boundary before any API mapping.
- Clients cannot set single-origin or confidence flags; the API type contract is
  `extra="forbid"` (M4-B) and the database has no such columns.
- Read paths must go through the definer projections; a direct `SELECT` under
  the runtime role is a privilege error, not an empty result.
- The schema is additive. 0001-0026, `intelligence.source_refs`,
  `governance.audit_events` and all immutable history are unchanged.
- Numeric scoring and cross-provider origin identity are deliberately absent;
  adding either needs the M7 waiver and a new migration.

## Rollback and forward recovery

The downgrade guard runs before any DDL and refuses while any of the four tables
holds a row unless the owner sets `app.allow_m4_assessment_drop=true`. With the
waiver it drops the seven functions, `review.assessment_reviews`,
`assessment.admiralty_ratings`, `assessment.evidence`, `assessment.claims` and
the `assessment` schema. Re-running `upgrade head` recreates empty tables; rows
removed with the waiver are not recovered, so they must be exported into an
evidence artifact first. The migration never updates or deletes a row from
0001-0026, `intelligence.source_refs` or `governance.audit_events`.

The 0028 hypothesis lifecycle uses the same refuse-before-DDL order. While any
`analysis.hypotheses` row carries `OBSERVATION_SUPPORTED` or
`INSUFFICIENT_DATA`, the downgrade raises before it drops anything, even with
`app.allow_m4_status_drop=true` (`0028_hypothesis_validation_lifecycle.py`).
Forward recovery therefore happens **before** the downgrade, not after: each
such hypothesis is moved to `APPROVED` or `DRAFT` through a new human revision
(never by mutating an existing revision), then the operator retries `downgrade`
with the waiver; `upgrade head` restores the six-state CHECK and the validation
tables. M4 does not automate this procedure.

## M4-B resolution

- **Review policy.** `assessment_reviews_insert` checks the caller and the
  proposer through `assessment.latest_proposal_actor(...)`; a missing, NULL or
  equal actor is a 42501 at the storage boundary, fail closed. The policy is
  proven by `backend/tests/sql/0027_review_policy_probe.sql`.
- **Service contract.** `POST /assessment/claims` returns 422 for a missing or
  mismatched `source_revision_no` and 404 for an unknown source ref. A client
  `confirmed_by_other_sources` is rejected by `extra="forbid"`. Credibility
  `'1'` is a 422 `SINGLE_ORIGIN` with the M7 waiver marked in code.
- **Review contract.** Self-review and an unknown author are 403 (the denial is
  audited on a separate connection); a stale revision, a second decision and a
  decision after `REQUEST_EVIDENCE` are 409. Concurrent decisions resolve to one
  201 and nineteen 409s.
- **Derived state.** `review_state` is the latest decision or `PENDING`;
  `active` is `ACCEPT` and head-revision only. A new revision deactivates the
  previous approval without mutating it.
- **Schema hardening.** `source_revision_no` is re-checked by a BEFORE INSERT
  trigger against the cited report revision (mismatch is 23514). Evidence has
  `UNIQUE(id, claim_id)` and ratings carry the composite
  `(evidence_id, claim_id)` FK, so evidence cannot be attached across claims.
  Function EXECUTE is removed from PUBLIC by a **global**
  `ALTER DEFAULT PRIVILEGES FOR ROLE cyberjab_migrator REVOKE EXECUTE ON
  FUNCTIONS FROM PUBLIC`, not by an `IN SCHEMA assessment` variant: PostgreSQL
  accepts the schema-scoped statement but records no default ACL, so a new
  function still gets `proacl = NULL` and is executable by PUBLIC. The global
  form is defense-in-depth for **every** function the migrator creates from now
  on, in `assessment` and in all later schemas, not just the seven in this
  migration; each runtime entry point gets an explicit `GRANT EXECUTE` to
  `cyberjab_app`, and `assert_source_revision` stays trigger-only. The downgrade
  issues the opposite global `GRANT EXECUTE ON FUNCTIONS TO PUBLIC` so a
  rollback does not leave that restriction behind. `source_ref_info`,
  `authorized_rating_feed` and `authorized_assessment_review_feed` are
  definer-only reads.
- **Downgrade.** `backend/tests/test_0027_downgrade_guard.py` proves a claim row
  refuses `downgrade 0026` without `app.allow_m4_assessment_drop=true`, accepts
  it with the waiver, and `upgrade head` recreates an empty schema.
