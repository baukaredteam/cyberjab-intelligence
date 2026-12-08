# ADR-009 - Claims, evidence and Admiralty ratings

- **Status:** draft (finalized by M4-B)
- **Date:** 2026-12-08
- **Implementation:** M4-A, migration `0027_assessment_claims_evidence`
- **Invariants:** INV-M4-01, INV-M4-02, INV-M4-04, INV-M4-05, INV-M4-06, INV-M4-07, INV-M4-11, INV-M4-14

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
   M4-A creates the table, RLS and append-only grants; M4-B adds the
   author/reviewer INSERT policy derived from the audit trail. Until that policy
   exists the table is fail closed for the runtime role, which is proven by the
   0027 SQL probe. `customers.revision_approvals`, `review.review_decisions` and
   the 0026 guard are untouched.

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
waiver it drops the two functions, `review.assessment_reviews`,
`assessment.admiralty_ratings`, `assessment.evidence`, `assessment.claims` and
the `assessment` schema. Re-running `upgrade head` recreates empty tables; rows
removed with the waiver are not recovered, so they must be exported into an
evidence artifact first. The migration never updates or deletes a row from
0001-0026, `intelligence.source_refs` or `governance.audit_events`.

## Open points for M4-B

- The `assessment_reviews_insert` policy (author from `governance.audit_events`,
  `actor_id <> reviewer_id`, fail closed) and the review service.
- Derived `review_state` / `active` for `ClaimOut`, CAS by exact revision and the
  409 on a second decision.
- API-level `422` for a missing `source_ref_id`, `404` for an unknown one and
  `422 SINGLE_ORIGIN` for credibility `'1'`.
