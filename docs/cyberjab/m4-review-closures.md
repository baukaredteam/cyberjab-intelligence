# M4 review closures

Two independent reviews of `docs/cyberjab/spec-m4-assessment.md` at `309ce92`:
a technical review (`review-m4-tech.md`, T1–T32) and a QA/security review
(`review-m4-security.md`, S1–S20). This table records what changed in the
revision and where. It is not a claim that the revision passed re-review; the
delta review is a separate step.

| ID | Resolution | Section |
| --- | --- | --- |
| T1 | `claim_id` has no foreign key in `admiralty_assessments` or `reviews`; it is opaque text validated in the service, because the M3 tombstone deletes claim rows with foreign keys on | Data model → `admiralty_assessments`, `reviews` |
| T2 | `reason_codes` is untouched; the unrecorded-impact gap is `business_impact.reason_code` | Customer relevance, test 28 |
| T3 | Record rule 5 no longer says a rating is usable for corroboration; a rating never adds a line | Admiralty on a record |
| T4 | Origin assignments are keyed to evidence identity `(provider_id, object_type, external_id)` and survive a content version bump; ratings stay per record | Data model, origin rules, test 8 |
| T5 | Digest preimage is one literal object with canonical-JSON rules and a golden vector | Bundle rule 5 |
| T6 | The projection runs in one read transaction and returns `snapshot` | Bundle rule 8, test 40 |
| T7 | `missing` carries a closed reason code, so `NEEDS_EVIDENCE` is distinguishable from `REJECTED` | Bundle rule 1, invariant 2 |
| T8 | `assessment_overall` is a full 4×4 table, one assertion per cell, derived at read time | Customer relevance rule 5, test 32 |
| T9 | Business impact is allowed on the PIR relevance route, which already targets a claim | Customer relevance, open question 4, test 29 |
| T10 | `business_element` closed enum, required for `NOT_MATCHED` and `PARTIALLY_MATCHED` | `business_impact_assessments`, test 31 |
| T11 | `assessment_bundle(store, claim_ids)` named as the only projection; the route is a wrapper | Bundle preamble, A14, test 40 |
| T12 | Only the newest version is used; a non-accepted newest version yields `NEEDS_EVIDENCE` with no fallback | Bundle rule 2, test 38 |
| T13 | One status matrix replaces the contradictory rules; test 18 asserts one code per case | Status matrix, rule 2, test 22 |
| T14 | `reason_code` (journal) and `refusal_code` (response and audit) are separate closed sets | Refusals and audit |
| T15 | Reusing an `origin_key` with a different kind or label is `409 ORIGIN_KEY_CONFLICT` | `evidence_origins` |
| T16 | A business impact correction is a new relevance assessment that supersedes the previous one | `business_impact_assessments` |
| T17 | Excluded counts carry their unit and are never summed; the always-zero tombstone key is gone | Line-count rule 6 |
| T18 | An identical create returns the existing row with `200` and writes nothing | Request shapes, test 17 |
| T19 | Audit table fixes `entity_type`, `entity_id` and `detail_code` per action | Refusals and audit |
| T20 | Applicability and business impact are defined against each other; M5 reads `assessment_overall` | Customer relevance rule 4, test 32 |
| T21 | Queue filters, the `origin` join, both truncation caps and a `503` have tests | Tests 34, 35, 12 |
| T22 | The `AUTOMATION` review test inserts the row directly into a fixture database | Lifecycle rule 4, test 24 |
| T23 | Four frontend scenarios, including the existing suites | Test 42 |
| T24 | `schema_version` is selected by the request; the server may serve two versions during a transition | Bundle rule 6, test 39 |
| T25 | The seed origin has `created_by='system'`; a missing seed fails closed with `503 ORIGIN_SEED_MISSING` | `evidence_origins` |
| T26 | `generated_at` uses the store's `now()` format | Bundle example |
| T27 | `security-model.md` distinguishes assessment reviews (shared) from hypothesis reviews (customer-private) | `docs/cyberjab/security-model.md` |
| T28 | `GET /intel/assessments` is described as codes plus analyst rationale | Routes |
| T29 | The `_ensure_schema` citation is corrected; a fresh database writes `initialize`, not `ensure` | Migration, test 2 |
| T30 | A11 no longer claims customer-scoped counts | A11, test 27 |
| T31 | Test 1 compares rows one by one; cross-version dedup gets a named owner in M5; table counts are stated | Test 1, open question 3 |
| T32 | Duplicate claim ids are de-duplicated first-seen; the count is named `proposition_independent_lines` | Bundle rules 4 and 7 |
| S1 | Origin assignments are proposals; a second actor must accept before the count moves | Origin rules, test 6 |
| S2 | Items carry `claim_review_state` and `assessment_state`; `missing` carries reasons | Bundle rules 1–2 |
| S3 | One status matrix; a tombstoned target is `404` everywhere | Status matrix |
| S4 | `admiralty_assessments.origin_id` is recorded at creation; a later change reports `origin_changed` | Data model, record rule 10, test 9 |
| S5 | Closed as documented limitation: analyst text is retained in the store and is not served after a tombstone; the purge policy stays with the open M3 retention decision; a response-scan test pins it | Security 6, test 12 |
| S6 | An imported claim has no author; `author_id` is `null` and any active actor may review it | Data model, lifecycle rule 1, test 23 |
| S7 | Closed as documented limitation: claim review is final per claim row, the UI says so, and re-opening is open question 7 | Claim rule 5, open question 7 |
| S8 | Proposition values are stated to be provider-derived strings; M5 must delimit them; an injection fixture test is added | Untrusted content, test 41 |
| S9 | One digest definition with a golden vector | Bundle rule 5 |
| S10 | `assessment_overall` is derived at read time, not stored as history | Customer relevance rules 5–6 |
| S11 | Two separate filters: `business_impact_recorded` and `business_impact_effective` | Routes, test 33 |
| S12 | The regression gate names the exact command, the count and the two skips, and forbids editing existing tests | A12, Regression |
| S13 | `reviews` is ordered by `rowid`, not by a random id or a coarse timestamp | Data model, test 26 |
| S14 | The claim-level "unless an assignment says otherwise" clause is deleted | Claim rule 2 |
| S15 | The item carries `evidence_state` | Bundle rule 1 |
| S16 | Audit actions and refusal codes have a table and per-action tests | Refusals and audit, test 18 |
| S17 | Limits added for offset, date range, versions, assignments, bundle ids; the absent write rate limit is a recorded decision | Limits |
| S18 | The bundle returns no evidence ids | Bundle rule 3 |
| S19 | Refusals carry `reason_code` in the body, not only in prose | Refusals and audit, status matrix |
| S20 | Assertions that could not fail were replaced or removed: absence scan, enumerated cells, dead clause removed, M5 clause moved | A2, tests 32, 37 |

## Delta re-review

A second pass by the same two reviewers on `94d7f20` found 18 new technical
items and 5 security items. All are closed in this revision; the identifiers
below are the reviewers' own.

| ID | Resolution | Section |
| --- | --- | --- |
| T-N1, S9 | The golden digest was computed without `evidence_state`. Recomputed with the twenty bound fields: `sha256:2d7d7363dad2ceec01bacf484be693942676a92f41f68399d5d4adeed15ba75f`. The canonical preimage string is now published beside it | Bundle rule 5, test 38 |
| T-N2 | Bundle rule 2 no longer opens with the fallback it forbids: the newest version is used only if accepted | Bundle rule 2 |
| T-N3 | `rowid` cannot be an index column. The assignment index uses `(provider_id, object_type, external_id, created_at DESC, id)` | `evidence_origin_assignments` |
| T-N4, S-N4 | A pydantic `422` and a dependency `401` keep the framework body and are not audited; the service-level refusal contract applies to everything that reaches the service | Status matrix, Refusals, test 15 |
| T-N5, S-N5 | "No evidence ids" meant no origin evidence-id lists; the item keeps its own `evidence_record_id`. The non-existent 300-char M3 cap claim is removed, and test 41 asserts round-trip, digest effect and absence from headers/logs | Bundle rule 3, Untrusted 1, test 41 |
| T-N6 | `origin` in an item is the origin the rating was judged against, or the counting-effective origin when unrated; `origin_changed` carries the drift | Bundle rule 2 |
| T-N7, S-N2 | `TOMBSTONED` is not a `missing` reason: the tombstone deletes claim rows, so a purged claim reports `UNKNOWN` | Bundle rule 1, test 12 |
| T-N8 | A malformed `claim_id` is `422`; a well-formed unknown UUID is `missing[UNKNOWN]`; test 12 no longer expects a per-entry `404` | Bundle rule 7, Limits, test 12 |
| T-N9 | Origin rule 9 splits: tombstoned identity `404`, all-`LOCKED` or superseded `409 SUBJECT_NOT_CURRENT` | Origin rule 9 |
| T-N10 | `snapshot` is one value, `{"reviews_sequence": COALESCE(MAX(sequence), 0)}`, and the claim that it detects a race is removed | Bundle rule 8 |
| T-N11, T-N18 | The queue excludes non-newest subjects and orders by the subject's `created_at DESC, id` | Review queue |
| T-N12 | The seam takes the projection version: `assessment_bundle(store, claim_ids, schema_version=�)` | Bundle preamble, A14, test 40 |
| T-N13, S16 | Matrix gains a `422 BUSINESS_ELEMENT_REQUIRED` row and a `NOT_FOUND` code for service 404s; the framework exceptions are named; an audit test walks all six write actions | Status matrix, Refusals, test 36 |
| T-N14 | `evidence_state` is documented as constant `ACTIVE` in an item and bound so a future state cannot pass unnoticed | Bundle rule 2 |
| T-N15 | `business_element` is required for every non-unknown impact, including `MATCHED` | `business_impact_assessments` |
| T-N16, S13 | `reviews` and `evidence_origin_assignments` carry `sequence INTEGER PRIMARY KEY AUTOINCREMENT`; `id` is `UNIQUE` text; ordering survives `VACUUM` | Data model, A4, test 26 |
| T-N17 | `excluded` is nested in both the corroboration response and the bundle item | Corroboration example |
| S-N1 | Tombstoned subjects are excluded from the review queue and the assessment list, and `404` by id | Review queue |
| S-N3 | A12 is restated so it can pass: zero failures and the same two skips, with the pre-existing 222 tests still green | A12 |
| S-N4 | A subject with `author_kind=AUTOMATION` is unreviewable by any actor, not only by its author | Lifecycle rule 4, test 24 |
| S-N5 | See T-N5 | Untrusted 1, test 41 |
| S1 (rest) | The origin self-review case is asserted in test 6; assignments are capped at 50 per identity | Origin rule 5, Limits, test 6 |
| S17 (rest) | Every list returns `has_more` computed after the same filter | Limits, test 34 |
