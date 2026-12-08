-- Non-vacuity probes for migration 0027 (run as cyberjab_app, never migrator).
--
-- Covers INV-M4-01 (a source ref is mandatory and versioned), INV-M4-04/05/07
-- at the storage boundary (provenance vocabulary, no numeric score, single
-- origin), INV-M4-06 (versioned rows are immutable) and INV-M4-11
-- (append-only grants, forced RLS, definer-only shared reads).
--
-- Fixtures: 0027_assessment_schema_seed.sql (run as migrator first).
-- Every write below is rolled back, so the probe leaves no assessment history.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0027_assessment_schema_probe.sql

\set ON_ERROR_STOP off
\set failed false

\echo '== 0027 assessment schema probes: role and schema =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (
  to_regclass('assessment.claims') IS NOT NULL
  AND to_regclass('assessment.evidence') IS NOT NULL
  AND to_regclass('assessment.admiralty_ratings') IS NOT NULL
  AND to_regclass('review.assessment_reviews') IS NOT NULL
) AS ok \gset
\if :ok
  \echo 'PASS schema: the four assessment tables exist'
\else
  \echo 'FAIL schema: a 0027 table is missing'
  \set failed true
\endif

\echo '== 0027 grants, forced RLS and append-only surface =='

SELECT (
  has_table_privilege('cyberjab_app', 'assessment.claims', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.claims', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.claims', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.claims', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: claims is INSERT-only for cyberjab_app'
\else
  \echo 'FAIL grants: claims privileges are not INSERT-only'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'assessment.evidence', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.evidence', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.evidence', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.evidence', 'DELETE')
  AND has_table_privilege('cyberjab_app', 'assessment.admiralty_ratings', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.admiralty_ratings', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.admiralty_ratings', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'assessment.admiralty_ratings', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: evidence and ratings are INSERT-only for cyberjab_app'
\else
  \echo 'FAIL grants: evidence or ratings privileges changed'
  \set failed true
\endif

SELECT (
  has_table_privilege('cyberjab_app', 'review.assessment_reviews', 'INSERT')
  AND NOT has_table_privilege('cyberjab_app', 'review.assessment_reviews', 'SELECT')
  AND NOT has_table_privilege('cyberjab_app', 'review.assessment_reviews', 'UPDATE')
  AND NOT has_table_privilege('cyberjab_app', 'review.assessment_reviews', 'DELETE')
) AS ok \gset
\if :ok
  \echo 'PASS grants: assessment_reviews is INSERT-only for cyberjab_app'
\else
  \echo 'FAIL grants: assessment_reviews privileges changed'
  \set failed true
\endif

SELECT (count(*) = 4 AND bool_and(c.relrowsecurity AND c.relforcerowsecurity)) AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE (n.nspname, c.relname) IN (
  ('assessment', 'claims'),
  ('assessment', 'evidence'),
  ('assessment', 'admiralty_ratings'),
  ('review', 'assessment_reviews'))
\gset
\if :ok
  \echo 'PASS rls: every 0027 table has ENABLE+FORCE row security'
\else
  \echo 'FAIL rls: a 0027 table does not force row security'
  \set failed true
\endif

-- Direct reads are the whole point of the definer projections.
BEGIN;
SELECT count(*) FROM assessment.claims;
\set p1_state :SQLSTATE
ROLLBACK;
SELECT (:'p1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on assessment.claims rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on assessment.claims allowed (state=' :p1_state ')'
  \set failed true
\endif

BEGIN;
SELECT count(*) FROM review.assessment_reviews;
\set p2_state :SQLSTATE
ROLLBACK;
SELECT (:'p2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS read: direct SELECT on review.assessment_reviews rejected (42501)'
\else
  \echo 'FAIL read: direct SELECT on review.assessment_reviews allowed (state=' :p2_state ')'
  \set failed true
\endif

\echo '== 0027 source ref contract (INV-M4-01) =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000273a1',
  '00000000-0000-4000-8000-0000000273a2', 1, repeat('1', 64),
  '0027 probe claim without a source ref', 'FACT', 'CURATED', 1,
  '00000000-0000-4000-8000-0000000272a1');
\set p3_state :SQLSTATE
ROLLBACK;
SELECT (:'p3_state' = '23502') AS ok \gset
\if :ok
  \echo 'PASS source: a claim without source_ref_id is rejected (23502)'
\else
  \echo 'FAIL source: a claim without source_ref_id was accepted (state=' :p3_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000273a3',
  '00000000-0000-4000-8000-0000000273a4', 1, repeat('2', 64),
  '0027 probe claim with an unknown source ref', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271ff', 1);
\set p4_state :SQLSTATE
ROLLBACK;
SELECT (:'p4_state' = '23503') AS ok \gset
\if :ok
  \echo 'PASS source: an unknown source_ref_id is rejected (23503)'
\else
  \echo 'FAIL source: an unknown source_ref_id was accepted (state=' :p4_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000273a5',
  '00000000-0000-4000-8000-0000000273a6', 1, repeat('3', 64),
  '0027 probe claim without a source revision', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', NULL);
\set p5_state :SQLSTATE
ROLLBACK;
SELECT (:'p5_state' = '23502') AS ok \gset
\if :ok
  \echo 'PASS source: a claim without source_revision_no is rejected (23502)'
\else
  \echo 'FAIL source: a claim without source_revision_no was accepted (state=' :p5_state ')'
  \set failed true
\endif

\echo '== 0027 claim vocabulary and versioning (INV-M4-01/06) =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000274a1',
  '00000000-0000-4000-8000-0000000274a2', 1, repeat('4', 64),
  '0027 probe claim with an invalid kind', 'RUMOUR', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
\set p6_state :SQLSTATE
ROLLBACK;
SELECT (:'p6_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS kind: an unknown claim_kind is rejected (23514)'
\else
  \echo 'FAIL kind: an unknown claim_kind was accepted (state=' :p6_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000274a3',
  '00000000-0000-4000-8000-0000000274a4', 1, repeat('5', 64),
  '0027 probe claim with an invalid provenance', 'FACT', 'PROVIDER_VIBES',
  '00000000-0000-4000-8000-0000000271c1', 1);
\set p7_state :SQLSTATE
ROLLBACK;
SELECT (:'p7_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS provenance: an unknown provenance is rejected (23514)'
\else
  \echo 'FAIL provenance: an unknown provenance was accepted (state=' :p7_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, confidence, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000274a5',
  '00000000-0000-4000-8000-0000000274a6', 1, repeat('6', 64),
  '0027 probe claim with an invalid confidence', 'FACT', 'CURATED',
  'CERTAIN', '00000000-0000-4000-8000-0000000271c1', 1);
\set p8_state :SQLSTATE
ROLLBACK;
SELECT (:'p8_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS confidence: an unknown confidence is rejected (23514)'
\else
  \echo 'FAIL confidence: an unknown confidence was accepted (state=' :p8_state ')'
  \set failed true
\endif

-- Each provenance level is legal storage vocabulary; pending_research and
-- truncated are auditable flags, not labels that grant attribution.
BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, pending_research, caveat, truncated, source_ref_id,
  source_revision_no)
VALUES
  ('00000000-0000-4000-8000-000000027ba1',
   '00000000-0000-4000-8000-000000027bb1', 1, repeat('1', 64),
   '0027 provenance CURATED', 'FACT', 'CURATED', false, NULL, false,
   '00000000-0000-4000-8000-0000000271c1', 1),
  ('00000000-0000-4000-8000-000000027ba2',
   '00000000-0000-4000-8000-000000027bb2', 1, repeat('2', 64),
   '0027 provenance RESEARCHED_ASSESSMENT', 'ASSESSMENT',
   'RESEARCHED_ASSESSMENT', false, NULL, false,
   '00000000-0000-4000-8000-0000000271c1', 1),
  ('00000000-0000-4000-8000-000000027ba3',
   '00000000-0000-4000-8000-000000027bb3', 1, repeat('3', 64),
   '0027 provenance MACHINE_DERIVED', 'MACHINE_CORRELATION', 'MACHINE_DERIVED',
   false, NULL, true, '00000000-0000-4000-8000-0000000271c1', 1),
  ('00000000-0000-4000-8000-000000027ba4',
   '00000000-0000-4000-8000-000000027bb4', 1, repeat('4', 64),
   '0027 provenance COMMUNITY', 'FACT', 'COMMUNITY', true,
   '0027 probe caveat', false, '00000000-0000-4000-8000-0000000271c1', 1),
  ('00000000-0000-4000-8000-000000027ba5',
   '00000000-0000-4000-8000-000000027bb5', 1, repeat('5', 64),
   '0027 provenance UPSTREAM_AI_LABEL', 'ASSESSMENT', 'UPSTREAM_AI_LABEL',
   false, NULL, false, '00000000-0000-4000-8000-0000000271c1', 1);
SELECT (count(*) = 5
        AND bool_and(provenance IS NOT NULL)
        AND bool_and(truncated = (provenance = 'MACHINE_DERIVED'))
        AND bool_and(pending_research = (provenance = 'COMMUNITY'))) AS ok
FROM assessment.authorized_claim_feed()
WHERE claim_key IN (
  '00000000-0000-4000-8000-000000027bb1',
  '00000000-0000-4000-8000-000000027bb2',
  '00000000-0000-4000-8000-000000027bb3',
  '00000000-0000-4000-8000-000000027bb4',
  '00000000-0000-4000-8000-000000027bb5')
\gset
ROLLBACK;
\if :ok
  \echo 'PASS provenance: all five levels are stored with their audit flags'
\else
  \echo 'FAIL provenance: a provenance level or audit flag is not stored'
  \set failed true
\endif

-- A second revision is legal, a duplicate key/revision and a duplicate digest
-- are not. This is the DB half of INV-M4-06; the API picks revision_no + 1.
BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000275a1',
  '00000000-0000-4000-8000-0000000275a9', 1, repeat('a', 64),
  '0027 probe revision one', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000275a2',
  '00000000-0000-4000-8000-0000000275a9', 2, repeat('b', 64),
  '0027 probe revision two', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 2);
\set p9_ok :ERROR
\set p9_count :ROW_COUNT
ROLLBACK;
SELECT (:'p9_ok' = 'false' AND :'p9_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS versioning: a second revision of one claim_key is accepted'
\else
  \echo 'FAIL versioning: a second revision was refused'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000275a3',
  '00000000-0000-4000-8000-0000000275a8', 1, repeat('c', 64),
  '0027 probe duplicate revision', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000275a4',
  '00000000-0000-4000-8000-0000000275a8', 1, repeat('d', 64),
  '0027 probe duplicate revision number', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
\set p10_state :SQLSTATE
ROLLBACK;
SELECT (:'p10_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS versioning: a duplicate (claim_key, revision_no) is rejected (23505)'
\else
  \echo 'FAIL versioning: duplicate revision accepted (state=' :p10_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000275a5',
  '00000000-0000-4000-8000-0000000275a7', 1, repeat('e', 64),
  '0027 probe duplicate digest one', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000275a6',
  '00000000-0000-4000-8000-0000000275a7', 2, repeat('e', 64),
  '0027 probe duplicate digest two', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 2);
\set p11_state :SQLSTATE
ROLLBACK;
SELECT (:'p11_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS versioning: a duplicate (claim_key, content_digest) is rejected (23505)'
\else
  \echo 'FAIL versioning: duplicate digest accepted (state=' :p11_state ')'
  \set failed true
\endif

\echo '== 0027 immutability (INV-M4-06/11) =='

BEGIN;
UPDATE assessment.claims SET statement = 'mutated' WHERE id = '00000000-0000-4000-8000-0000000275a1';
\set p12_state :SQLSTATE
ROLLBACK;
SELECT (:'p12_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: UPDATE on assessment.claims rejected (42501)'
\else
  \echo 'FAIL immutable: UPDATE on assessment.claims allowed (state=' :p12_state ')'
  \set failed true
\endif

BEGIN;
DELETE FROM assessment.claims WHERE id = '00000000-0000-4000-8000-0000000275a1';
\set p13_state :SQLSTATE
ROLLBACK;
SELECT (:'p13_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS immutable: DELETE on assessment.claims rejected (42501)'
\else
  \echo 'FAIL immutable: DELETE on assessment.claims allowed (state=' :p13_state ')'
  \set failed true
\endif

\echo '== 0027 evidence and Admiralty vocabulary (INV-M4-02/04) =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000276a1',
  '00000000-0000-4000-8000-0000000276a2', 1, repeat('f', 64),
  '0027 probe claim for evidence', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.evidence (
  id, claim_id, source_ref_id, source_revision_no, locator, relation,
  content_digest, provenance)
VALUES (
  '00000000-0000-4000-8000-0000000276a3',
  '00000000-0000-4000-8000-0000000276a1',
  '00000000-0000-4000-8000-0000000271c1', 1, 'paragraph 4', 'SUPPORTS',
  repeat('1', 64), 'CURATED');
\set p14_ok :ERROR
\set p14_count :ROW_COUNT
ROLLBACK;
SELECT (:'p14_ok' = 'false' AND :'p14_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS evidence: a SUPPORTS row is accepted'
\else
  \echo 'FAIL evidence: a valid evidence row was refused'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000276a4',
  '00000000-0000-4000-8000-0000000276a5', 1, repeat('2', 64),
  '0027 probe claim for a bad relation', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.evidence (
  id, claim_id, source_ref_id, source_revision_no, relation,
  content_digest, provenance)
VALUES (
  '00000000-0000-4000-8000-0000000276a6',
  '00000000-0000-4000-8000-0000000276a4',
  '00000000-0000-4000-8000-0000000271c1', 1, 'PROVES',
  repeat('3', 64), 'CURATED');
\set p15_state :SQLSTATE
ROLLBACK;
SELECT (:'p15_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS evidence: an unknown relation is rejected (23514)'
\else
  \echo 'FAIL evidence: an unknown relation accepted (state=' :p15_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000277a1',
  '00000000-0000-4000-8000-0000000277a2', 1, repeat('4', 64),
  '0027 probe claim for ratings', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.evidence (
  id, claim_id, source_ref_id, source_revision_no, relation,
  content_digest, provenance)
VALUES (
  '00000000-0000-4000-8000-0000000277a3',
  '00000000-0000-4000-8000-0000000277a1',
  '00000000-0000-4000-8000-0000000271c1', 1, 'SUPPORTS',
  repeat('5', 64), 'CURATED');
INSERT INTO assessment.admiralty_ratings (
  id, claim_id, evidence_id, source_reliability, information_credibility,
  analyst_confidence, rationale, author_id, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000277a4',
  '00000000-0000-4000-8000-0000000277a1',
  '00000000-0000-4000-8000-0000000277a3', 'A', '4', 'MODERATE',
  '0027 probe rating A4', '00000000-0000-4000-8000-0000000272a2',
  repeat('6', 64));
\set p16_ok :ERROR
\set p16_count :ROW_COUNT
ROLLBACK;
SELECT (:'p16_ok' = 'false' AND :'p16_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS admiralty: the independent pair A4 is accepted'
\else
  \echo 'FAIL admiralty: a valid A4 pair was refused'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000277a5',
  '00000000-0000-4000-8000-0000000277a6', 1, repeat('7', 64),
  '0027 probe claim for a bad reliability', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.admiralty_ratings (
  id, claim_id, source_reliability, information_credibility,
  analyst_confidence, rationale, author_id, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000277a7',
  '00000000-0000-4000-8000-0000000277a5', 'G', '2', 'LOW',
  '0027 probe rating G2', '00000000-0000-4000-8000-0000000272a2',
  repeat('8', 64));
\set p17_state :SQLSTATE
ROLLBACK;
SELECT (:'p17_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS admiralty: reliability G is rejected (23514)'
\else
  \echo 'FAIL admiralty: reliability G accepted (state=' :p17_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000277a8',
  '00000000-0000-4000-8000-0000000277a9', 1, repeat('9', 64),
  '0027 probe claim for a bad credibility', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.admiralty_ratings (
  id, claim_id, source_reliability, information_credibility,
  analyst_confidence, rationale, author_id, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000277b1',
  '00000000-0000-4000-8000-0000000277a8', 'E', '7', 'LOW',
  '0027 probe rating E7', '00000000-0000-4000-8000-0000000272a2',
  repeat('a', 64));
\set p18_state :SQLSTATE
ROLLBACK;
SELECT (:'p18_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS admiralty: credibility 7 is rejected (23514)'
\else
  \echo 'FAIL admiralty: credibility 7 accepted (state=' :p18_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000277b2',
  '00000000-0000-4000-8000-0000000277b3', 1, repeat('b', 64),
  '0027 probe claim for empty rationale', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.admiralty_ratings (
  id, claim_id, source_reliability, information_credibility,
  analyst_confidence, rationale, author_id, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000277b4',
  '00000000-0000-4000-8000-0000000277b2', 'D', '3', 'LOW', '',
  '00000000-0000-4000-8000-0000000272a2', repeat('c', 64));
\set p19_state :SQLSTATE
ROLLBACK;
SELECT (:'p19_state' = '23514') AS ok \gset
\if :ok
  \echo 'PASS admiralty: an empty rationale is rejected (23514)'
\else
  \echo 'FAIL admiralty: an empty rationale accepted (state=' :p19_state ')'
  \set failed true
\endif

-- Credibility '1' is valid storage vocabulary but unreachable through the API
-- in M4: it needs two independent origins, which M4 does not have (waiver M7).
-- The API returns 422 SINGLE_ORIGIN; this probe pins only the DB half.
BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no)
VALUES (
  '00000000-0000-4000-8000-0000000277b5',
  '00000000-0000-4000-8000-0000000277b6', 1, repeat('d', 64),
  '0027 probe claim for credibility one', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1);
INSERT INTO assessment.admiralty_ratings (
  id, claim_id, source_reliability, information_credibility,
  analyst_confidence, rationale, author_id, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000277b7',
  '00000000-0000-4000-8000-0000000277b5', 'B', '1', 'LOW',
  '0027 probe rating B1', '00000000-0000-4000-8000-0000000272a2',
  repeat('e', 64));
\set p20_ok :ERROR
\set p20_count :ROW_COUNT
ROLLBACK;
SELECT (:'p20_ok' = 'false' AND :'p20_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS admiralty: credibility 1 is storage vocabulary (API blocks it, waiver M7)'
\else
  \echo 'FAIL admiralty: credibility 1 storage behaviour changed'
  \set failed true
\endif

\echo '== 0027 shared read path and review fail-closed =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000278a1',
  '00000000-0000-4000-8000-0000000278a2', 1, repeat('1', 64),
  '0027 probe claim for the definer feed', 'ASSESSMENT',
  'RESEARCHED_ASSESSMENT', '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
SELECT (count(*) = 1
        AND bool_and(confirmed_by_other_sources = false)
        AND bool_and(independent_lines = 1)
        AND bool_and(source_ref_id = '00000000-0000-4000-8000-0000000271c1'::uuid)
        AND bool_and(source_revision_no = 1)) AS ok
FROM assessment.authorized_claim_feed()
WHERE claim_key = '00000000-0000-4000-8000-0000000278a2'
\gset
ROLLBACK;
\if :ok
  \echo 'PASS feed: the definer projection returns the row with single-origin constants'
\else
  \echo 'FAIL feed: the definer projection is missing the row or its constants'
  \set failed true
\endif

SELECT (p.prosecdef AND p.proconfig::text LIKE '%search_path=assessment, pg_catalog%') AS ok
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE n.nspname = 'assessment' AND p.proname = 'authorized_claim_feed'
\gset
\if :ok
  \echo 'PASS feed: authorized_claim_feed is SECURITY DEFINER with a fixed search_path'
\else
  \echo 'FAIL feed: authorized_claim_feed is not a hardened definer'
  \set failed true
\endif

-- M4-B adds the author/reviewer INSERT policy. Until then the table is fail
-- closed for the runtime role, not accidentally writable.
BEGIN;
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000279a1', 'CLAIM',
  '00000000-0000-4000-8000-0000000278a1', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', '0027 probe premature review');
\set p21_state :SQLSTATE
ROLLBACK;
SELECT (:'p21_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS review: assessment_reviews is fail closed before the M4-B policy (42501)'
\else
  \echo 'FAIL review: assessment_reviews accepted a write without a policy (state=' :p21_state ')'
  \set failed true
\endif

\echo '== 0027 no numeric score keys and versioned source columns =='

SELECT count(*) = 0 AS ok
FROM information_schema.columns
WHERE table_schema IN ('assessment', 'review')
  AND table_name IN ('claims', 'evidence', 'admiralty_ratings', 'assessment_reviews')
  AND column_name ~ '(score|average|percent|probability|combined|rating_value)'
\gset
\if :ok
  \echo 'PASS score: no numeric score-like column exists'
\else
  \echo 'FAIL score: a numeric score-like column exists'
  \set failed true
\endif

SELECT (
  bool_and(column_name <> 'source_ref_id' OR is_nullable = 'NO')
  AND bool_and(column_name <> 'source_revision_no' OR is_nullable = 'NO')
) AS ok
FROM information_schema.columns
WHERE table_schema = 'assessment'
  AND table_name IN ('claims', 'evidence')
  AND column_name IN ('source_ref_id', 'source_revision_no')
\gset
\if :ok
  \echo 'PASS source: source_ref_id and source_revision_no are NOT NULL'
\else
  \echo 'FAIL source: a versioned source column is nullable'
  \set failed true
\endif

\if :failed
  -- ON_ERROR_STOP is off for the expected failures; turn it back on so a
  -- failed check is a non-zero exit.
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0027 assessment checks FAILED'; END $$;
\else
  \echo 'ALL 0027 ASSESSMENT CHECKS PASSED'
\endif
