-- Non-vacuity probes for the 0027 review policy (run as cyberjab_app).
--
-- Covers INV-M4-09 (author != reviewer, fail closed), AC-09 (self-review and
-- authorless denial at the storage boundary) and the action-set fixture for
-- `CLAIM_PROPOSED` / `ADMIRALTY_PROPOSED` (INV-M4-09, §4 #17). The policy reads
-- the author through the SECURITY DEFINER `assessment.latest_proposal_actor`,
-- because shared claim/rating audit rows have no customer id and are invisible
-- to the runtime role through `audit_events_read`.
--
-- Fixtures: 0027_assessment_schema_seed.sql (run as cyberjab_migrator first).
-- Every write below is rolled back, so the probe leaves no assessment history.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0027_review_policy_probe.sql
--
-- The final default-privileges check reconnects as cyberjab_migrator through
-- psql \connect (same host/database) to create the function whose default ACL
-- is under test; pgpass must therefore know both roles.

\set ON_ERROR_STOP off
\set failed false

\echo '== 0027 review policy: role, policy and definer author =='

SELECT (current_user = 'cyberjab_app') AS ok \gset
\if :ok
  \echo 'PASS role: running as cyberjab_app'
\else
  \echo 'FAIL role: this probe must run as cyberjab_app, not' :USER
  \set failed true
\endif

SELECT (count(*) = 1) AS ok
FROM pg_policies
WHERE schemaname = 'review'
  AND tablename = 'assessment_reviews'
  AND policyname = 'assessment_reviews_insert'
  AND with_check LIKE '%latest_proposal_actor%'
  AND with_check LIKE '%app.current_user_id()%'
\gset
\if :ok
  \echo 'PASS policy: assessment_reviews_insert checks caller and proposer'
\else
  \echo 'FAIL policy: assessment_reviews_insert is missing or too weak'
  \set failed true
\endif

SELECT (
  assessment.latest_proposal_actor(
    'CLAIM', '00000000-0000-4000-8000-0000000301a1')
  IS NULL
) AS ok
\gset
\if :ok
  \echo 'PASS definer: an unknown subject has no proposer (NULL)'
\else
  \echo 'FAIL definer: latest_proposal_actor returned a row for nothing'
  \set failed true
\endif

\echo '== 0027 review policy: fail closed without a proposal =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301a1',
  '00000000-0000-4000-8000-0000000301a2', 1, repeat('1', 64),
  '0027 review probe without a proposal', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a2', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a1', 'CLAIM',
  '00000000-0000-4000-8000-0000000301a1', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', 'probe no proposal');
\set p1_state :SQLSTATE
ROLLBACK;
SELECT (:'p1_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS fail-closed: no proposal audit event -> 42501'
\else
  \echo 'FAIL fail-closed: a review without a proposal was accepted (state=' :p1_state ')'
  \set failed true
\endif

\echo '== 0027 review policy: self-review and authorless deny =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301a3',
  '00000000-0000-4000-8000-0000000301a4', 1, repeat('2', 64),
  '0027 review probe self review', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id, customer_id,
  correlation_id, payload)
VALUES (
  '00000000-0000-4000-8000-0000000302a1',
  '00000000-0000-4000-8000-0000000272a1', 'CLAIM_PROPOSED', 'claim',
  '00000000-0000-4000-8000-0000000301a3',
  '00000000-0000-4000-8000-0000000301a3', NULL, '0027-probe', '{}'::jsonb);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a1', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a2', 'CLAIM',
  '00000000-0000-4000-8000-0000000301a3', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a1', 'probe self review');
\set p2_state :SQLSTATE
ROLLBACK;
SELECT (:'p2_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS self-review: the proposer cannot review their own claim (42501)'
\else
  \echo 'FAIL self-review: the proposer reviewed their own claim (state=' :p2_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301a5',
  '00000000-0000-4000-8000-0000000301a6', 1, repeat('3', 64),
  '0027 review probe authorless', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1, NULL);
INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id, customer_id,
  correlation_id, payload)
VALUES (
  '00000000-0000-4000-8000-0000000302a2', NULL, 'CLAIM_PROPOSED', 'claim',
  '00000000-0000-4000-8000-0000000301a5',
  '00000000-0000-4000-8000-0000000301a5', NULL, '0027-probe', '{}'::jsonb);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a2', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a3', 'CLAIM',
  '00000000-0000-4000-8000-0000000301a5', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', 'probe authorless');
\set p3_state :SQLSTATE
ROLLBACK;
SELECT (:'p3_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS authorless: a NULL proposer fails closed (42501)'
\else
  \echo 'FAIL authorless: a NULL proposer was accepted (state=' :p3_state ')'
  \set failed true
\endif

\echo '== 0027 review policy: cross-review and action-set fixture =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301a7',
  '00000000-0000-4000-8000-0000000301a8', 1, repeat('4', 64),
  '0027 review probe cross review', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id, customer_id,
  correlation_id, payload)
VALUES (
  '00000000-0000-4000-8000-0000000302a3',
  '00000000-0000-4000-8000-0000000272a1', 'CLAIM_PROPOSED', 'claim',
  '00000000-0000-4000-8000-0000000301a7',
  '00000000-0000-4000-8000-0000000301a7', NULL, '0027-probe', '{}'::jsonb);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a2', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a4', 'CLAIM',
  '00000000-0000-4000-8000-0000000301a7', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', 'probe cross review');
\set p4_ok :ERROR
\set p4_count :ROW_COUNT
ROLLBACK;
SELECT (:'p4_ok' = 'false' AND :'p4_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS cross-review: a different reviewer is accepted'
\else
  \echo 'FAIL cross-review: a different reviewer was refused'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301a9',
  '00000000-0000-4000-8000-0000000301aa', 1, repeat('5', 64),
  '0027 review probe wrong action', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id, customer_id,
  correlation_id, payload)
VALUES (
  '00000000-0000-4000-8000-0000000302a4',
  '00000000-0000-4000-8000-0000000272a1', 'CLAIM_COMMIT', 'claim',
  '00000000-0000-4000-8000-0000000301a9',
  '00000000-0000-4000-8000-0000000301a9', NULL, '0027-probe', '{}'::jsonb);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a2', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a5', 'CLAIM',
  '00000000-0000-4000-8000-0000000301a9', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', 'probe wrong action');
\set p5_state :SQLSTATE
ROLLBACK;
SELECT (:'p5_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS action-set: only CLAIM_PROPOSED authorises a claim review (42501)'
\else
  \echo 'FAIL action-set: an unrelated action authorised a review (state=' :p5_state ')'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301ab',
  '00000000-0000-4000-8000-0000000301ac', 1, repeat('6', 64),
  '0027 review probe rating', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
INSERT INTO assessment.admiralty_ratings (
  id, claim_id, source_reliability, information_credibility,
  analyst_confidence, rationale, author_id, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000303a1',
  '00000000-0000-4000-8000-0000000301ab', 'A', '4', 'MODERATE',
  'probe rating A4', '00000000-0000-4000-8000-0000000272a1',
  repeat('7', 64));
INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id, customer_id,
  correlation_id, payload)
VALUES (
  '00000000-0000-4000-8000-0000000302a5',
  '00000000-0000-4000-8000-0000000272a1', 'ADMIRALTY_PROPOSED', 'rating',
  '00000000-0000-4000-8000-0000000303a1',
  '00000000-0000-4000-8000-0000000303a1', NULL, '0027-probe', '{}'::jsonb);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a2', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a6', 'RATING',
  '00000000-0000-4000-8000-0000000303a1', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', 'probe rating review');
\set p6_ok :ERROR
\set p6_count :ROW_COUNT
ROLLBACK;
SELECT (:'p6_ok' = 'false' AND :'p6_count' = '1') AS ok \gset
\if :ok
  \echo 'PASS rating: ADMIRALTY_PROPOSED authorises a rating review'
\else
  \echo 'FAIL rating: a rating review with a proposal was refused'
  \set failed true
\endif

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301ad',
  '00000000-0000-4000-8000-0000000301ae', 1, repeat('8', 64),
  '0027 review probe rating wrong action', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
INSERT INTO assessment.admiralty_ratings (
  id, claim_id, source_reliability, information_credibility,
  analyst_confidence, rationale, author_id, content_digest)
VALUES (
  '00000000-0000-4000-8000-0000000303a2',
  '00000000-0000-4000-8000-0000000301ad', 'B', '2', 'LOW',
  'probe rating B2', '00000000-0000-4000-8000-0000000272a1',
  repeat('9', 64));
INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id, customer_id,
  correlation_id, payload)
VALUES (
  '00000000-0000-4000-8000-0000000302a6',
  '00000000-0000-4000-8000-0000000272a1', 'CLAIM_PROPOSED', 'rating',
  '00000000-0000-4000-8000-0000000303a2',
  '00000000-0000-4000-8000-0000000303a2', NULL, '0027-probe', '{}'::jsonb);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a2', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a7', 'RATING',
  '00000000-0000-4000-8000-0000000303a2', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', 'probe rating bad action');
\set p7_state :SQLSTATE
ROLLBACK;
SELECT (:'p7_state' = '42501') AS ok \gset
\if :ok
  \echo 'PASS action-set: CLAIM_PROPOSED does not authorise a rating (42501)'
\else
  \echo 'FAIL action-set: an action from the other subject authorised a rating (state=' :p7_state ')'
  \set failed true
\endif

\echo '== 0027 review policy: one decision per subject =='

BEGIN;
INSERT INTO assessment.claims (
  id, claim_key, revision_no, content_digest, statement, claim_kind,
  provenance, source_ref_id, source_revision_no, created_by)
VALUES (
  '00000000-0000-4000-8000-0000000301af',
  '00000000-0000-4000-8000-0000000301b0', 1, repeat('a', 64),
  '0027 review probe second decision', 'FACT', 'CURATED',
  '00000000-0000-4000-8000-0000000271c1', 1,
  '00000000-0000-4000-8000-0000000272a1');
INSERT INTO governance.audit_events (
  id, actor_id, action, object_type, object_id, revision_id, customer_id,
  correlation_id, payload)
VALUES (
  '00000000-0000-4000-8000-0000000302a7',
  '00000000-0000-4000-8000-0000000272a1', 'CLAIM_PROPOSED', 'claim',
  '00000000-0000-4000-8000-0000000301af',
  '00000000-0000-4000-8000-0000000301af', NULL, '0027-probe', '{}'::jsonb);
SELECT set_config(
  'app.user_id', '00000000-0000-4000-8000-0000000272a2', true);
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a8', 'CLAIM',
  '00000000-0000-4000-8000-0000000301af', 'ACCEPT',
  '00000000-0000-4000-8000-0000000272a2', 'probe first decision');
INSERT INTO review.assessment_reviews (
  id, subject_type, subject_id, decision, reviewer_id, rationale)
VALUES (
  '00000000-0000-4000-8000-0000000304a9', 'CLAIM',
  '00000000-0000-4000-8000-0000000301af', 'REJECT',
  '00000000-0000-4000-8000-0000000272a2', 'probe second decision');
\set p8_state :SQLSTATE
ROLLBACK;
SELECT (:'p8_state' = '23505') AS ok \gset
\if :ok
  \echo 'PASS unique: a second decision on the same subject is rejected (23505)'
\else
  \echo 'FAIL unique: a second decision was accepted (state=' :p8_state ')'
  \set failed true
\endif

\echo '== 0027 default privileges: a new migrator function is not PUBLIC-executable =='

-- The default ACL belongs to the creating role, so only the migrator can
-- reproduce it. psql keeps its client variables (including :failed) and the
-- ON_ERROR_STOP setting across \connect, and the local pgpass entry supplies
-- the migrator password. The function is created and rolled back in one
-- transaction, so the probe leaves no object behind.
\connect - cyberjab_migrator
SELECT (current_user = 'cyberjab_migrator') AS is_migrator \gset
\if :is_migrator
  \set ok false
  BEGIN;
  CREATE FUNCTION assessment._m4_default_privilege_probe()
  RETURNS integer
  LANGUAGE sql
  AS 'SELECT 1';
  SELECT coalesce((
    SELECT (
      p.proacl IS NOT NULL
      AND NOT EXISTS (
        SELECT 1
        FROM aclexplode(p.proacl) AS acl
        WHERE acl.grantee = 0 AND acl.privilege_type = 'EXECUTE'
      )
      AND NOT has_function_privilege('cyberjab_app', p.oid, 'EXECUTE')
    )
    FROM pg_proc p
    JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'assessment'
      AND p.proname = '_m4_default_privilege_probe'
  ), false) AS ok
  \gset
  ROLLBACK;
\else
  \set ok false
\endif
\if :ok
  \echo 'PASS default privileges: a new migrator function has no PUBLIC EXECUTE'
\else
  \echo 'FAIL default privileges: a new migrator function is PUBLIC-executable'
  \set failed true
\endif

\if :failed
  \set ON_ERROR_STOP on
  DO $$ BEGIN RAISE EXCEPTION '0027 review policy checks FAILED'; END $$;
\else
  \echo 'ALL 0027 REVIEW POLICY CHECKS PASSED'
\endif
