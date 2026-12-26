-- Synthetic M13 H-08 HUNT_REPORT fixtures for the m13-cti-loop Playwright gate.
-- Run as cyberjab_migrator through executeSql() in e2e/support/evidence.ts.
--
-- Fixed UUID family 00000000-0000-4000-8000-000000130* so the seed is
-- idempotent (it removes its own rows first) and the spec teardown can remove
-- exactly these rows without touching seeded baseline data.
--
-- For "Northwind Aviation" (the e2e client) the fixture creates:
--   * a harness run with two HUNT_REPORT_DRAFT artifacts in ACCEPTED status and
--     an H3 ACCEPT gate whose details pin expectedArtifactDigest/productId/
--     productRevisionId, plus its HUNT_REPORT product + revision (author is the
--     seeded reviewer, never the exporter) with two stored {artifactId,digest}
--     refs in reverse artifact order;
--   * a second HUNT_REPORT product whose run has an ACCEPTED draft but no H3
--     ACCEPT gate, used for the 409 PROVENANCE_MISMATCH branch;
--   * a foreign-tenant analyst (own organization only) for the 404 branch.
--
-- Immutable/guard triggers are disabled only inside this transaction and are
-- re-enabled before it ends.

BEGIN;

ALTER TABLE harness.gate_results DISABLE TRIGGER USER;
ALTER TABLE harness.artifacts DISABLE TRIGGER USER;
ALTER TABLE harness.runs DISABLE TRIGGER USER;
ALTER TABLE products.feedback_triage DISABLE TRIGGER USER;
ALTER TABLE products.feedback_tasks DISABLE TRIGGER USER;
ALTER TABLE products.deliveries DISABLE TRIGGER USER;
ALTER TABLE products.export_artifacts DISABLE TRIGGER USER;
ALTER TABLE products.product_revisions DISABLE TRIGGER USER;
ALTER TABLE governance.audit_events DISABLE TRIGGER USER;

DELETE FROM governance.audit_events
WHERE object_id IN (
  '00000000-0000-4000-8000-000000130901',
  '00000000-0000-4000-8000-000000130903'
);
DELETE FROM products.feedback_triage
WHERE feedback_id IN (
  SELECT f.id FROM products.feedback_tasks f
  JOIN products.deliveries d ON d.id = f.delivery_id
  WHERE d.product_id IN (
    '00000000-0000-4000-8000-000000130901',
    '00000000-0000-4000-8000-000000130903'
  )
);
DELETE FROM products.feedback_tasks
WHERE delivery_id IN (
  SELECT id FROM products.deliveries
  WHERE product_id IN (
    '00000000-0000-4000-8000-000000130901',
    '00000000-0000-4000-8000-000000130903'
  )
);
DELETE FROM products.deliveries
WHERE product_id IN (
  '00000000-0000-4000-8000-000000130901',
  '00000000-0000-4000-8000-000000130903'
);
DELETE FROM products.export_artifacts
WHERE product_id IN (
  '00000000-0000-4000-8000-000000130901',
  '00000000-0000-4000-8000-000000130903'
);
UPDATE products.products
SET current_revision_id = NULL
WHERE id IN (
  '00000000-0000-4000-8000-000000130901',
  '00000000-0000-4000-8000-000000130903'
);
DELETE FROM products.product_revisions
WHERE product_id IN (
  '00000000-0000-4000-8000-000000130901',
  '00000000-0000-4000-8000-000000130903'
);
DELETE FROM products.products
WHERE id IN (
  '00000000-0000-4000-8000-000000130901',
  '00000000-0000-4000-8000-000000130903'
);
DELETE FROM harness.gate_results
WHERE run_id IN (
  '00000000-0000-4000-8000-000000130701',
  '00000000-0000-4000-8000-000000130702'
);
DELETE FROM harness.run_events
WHERE run_id IN (
  '00000000-0000-4000-8000-000000130701',
  '00000000-0000-4000-8000-000000130702'
);
DELETE FROM harness.artifacts
WHERE run_id IN (
  '00000000-0000-4000-8000-000000130701',
  '00000000-0000-4000-8000-000000130702'
);
DELETE FROM harness.runs
WHERE id IN (
  '00000000-0000-4000-8000-000000130701',
  '00000000-0000-4000-8000-000000130702'
);
DELETE FROM identity.customer_access
WHERE user_id = '00000000-0000-4000-8000-0000001300f1'
   OR customer_id = '00000000-0000-4000-8000-0000001300f0';
DELETE FROM identity.user_roles
WHERE user_id = '00000000-0000-4000-8000-0000001300f1';
DELETE FROM identity.users
WHERE id = '00000000-0000-4000-8000-0000001300f1';
DELETE FROM customers.organizations
WHERE id = '00000000-0000-4000-8000-0000001300f0';

-- Flush the deferred revision-pointer FK events before re-enabling triggers.
SET CONSTRAINTS ALL IMMEDIATE;

ALTER TABLE governance.audit_events ENABLE TRIGGER USER;
ALTER TABLE products.product_revisions ENABLE TRIGGER USER;
ALTER TABLE products.export_artifacts ENABLE TRIGGER USER;
ALTER TABLE products.deliveries ENABLE TRIGGER USER;
ALTER TABLE products.feedback_tasks ENABLE TRIGGER USER;
ALTER TABLE products.feedback_triage ENABLE TRIGGER USER;
ALTER TABLE harness.runs ENABLE TRIGGER USER;
ALTER TABLE harness.artifacts ENABLE TRIGGER USER;
ALTER TABLE harness.gate_results ENABLE TRIGGER USER;

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES (
  '00000000-0000-4000-8000-0000001300f0', 'M13 H08 Foreign Tenant',
  'aviation', ARRAY['Kazakhstan'], ARRAY['m13-h08-synthetic'], 'qradar'
);

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES (
  '00000000-0000-4000-8000-0000001300f1', 'm13-h08-outsider@example.test',
  'M13 H08 Outsider', true
);

INSERT INTO identity.user_roles (user_id, role_name)
VALUES ('00000000-0000-4000-8000-0000001300f1', 'ANALYST');

INSERT INTO identity.customer_access (user_id, customer_id, access_level)
VALUES (
  '00000000-0000-4000-8000-0000001300f1',
  '00000000-0000-4000-8000-0000001300f0', 'write'
);

INSERT INTO harness.runs (
  id, customer_id, trigger_kind, trigger_ref, requested_by, status,
  current_stage, revision_id, idempotency_key, budget, budget_spent
)
VALUES
  (
    '00000000-0000-4000-8000-000000130701',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    'ANALYST_QUESTION',
    '{"analystQuestionDigest":"9999999999999999999999999999999999999999999999999999999999999999"}'::jsonb,
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local'),
    'WAITING_HUMAN', 'H3', '00000000-0000-4000-8000-0000001307a1',
    repeat('a', 64),
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":12}'::jsonb,
    '{}'::jsonb
  ),
  (
    '00000000-0000-4000-8000-000000130702',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    'ANALYST_QUESTION',
    '{"analystQuestionDigest":"8888888888888888888888888888888888888888888888888888888888888888"}'::jsonb,
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local'),
    'WAITING_HUMAN', 'H3', '00000000-0000-4000-8000-0000001307a2',
    repeat('b', 64),
    '{"maxTokens":1000,"maxCost":5,"maxToolCalls":10,"maxStages":12}'::jsonb,
    '{}'::jsonb
  );

INSERT INTO harness.artifacts (
  id, customer_id, run_id, stage, artifact_type, schema_version, body,
  digest, status, created_by
)
VALUES
  (
    '00000000-0000-4000-8000-000000130801',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    '00000000-0000-4000-8000-000000130701',
    'S7', 'HUNT_REPORT_DRAFT', 1,
    '{"summary":"M13 H08 synthetic hunt report artifact one"}'::jsonb,
    '6666666666666666666666666666666666666666666666666666666666666666',
    'ACCEPTED',
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local')
  ),
  (
    '00000000-0000-4000-8000-000000130802',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    '00000000-0000-4000-8000-000000130701',
    'S7', 'HUNT_REPORT_DRAFT', 1,
    '{"summary":"M13 H08 synthetic hunt report artifact two"}'::jsonb,
    '7777777777777777777777777777777777777777777777777777777777777777',
    'ACCEPTED',
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local')
  ),
  (
    '00000000-0000-4000-8000-000000130803',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    '00000000-0000-4000-8000-000000130702',
    'S7', 'HUNT_REPORT_DRAFT', 1,
    '{"summary":"M13 H08 synthetic hunt report artifact without gate"}'::jsonb,
    '8888888888888888888888888888888888888888888888888888888888888888',
    'ACCEPTED',
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local')
  );

INSERT INTO harness.gate_results (
  id, customer_id, run_id, artifact_id, gate, outcome, reason_code, details,
  decided_by
)
VALUES (
  '00000000-0000-4000-8000-000000130a01',
  (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
  '00000000-0000-4000-8000-000000130701',
  '00000000-0000-4000-8000-000000130801',
  'H3', 'ACCEPT', 'HUNT_PUBLISHED',
  jsonb_build_object(
    'expectedArtifactDigest',
    '6666666666666666666666666666666666666666666666666666666666666666',
    'productId', '00000000-0000-4000-8000-000000130901',
    'productRevisionId', '00000000-0000-4000-8000-000000130902'
  ),
  (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local')
);

INSERT INTO products.products (
  id, customer_id, hypothesis_id, product_type, harness_run_id,
  match_revision_id, created_by, current_revision_id
)
VALUES
  (
    '00000000-0000-4000-8000-000000130901',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    NULL, 'HUNT_REPORT', '00000000-0000-4000-8000-000000130701',
    NULL,
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local'),
    NULL
  ),
  (
    '00000000-0000-4000-8000-000000130903',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    NULL, 'HUNT_REPORT', '00000000-0000-4000-8000-000000130702',
    NULL,
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local'),
    NULL
  );

INSERT INTO products.product_revisions (
  id, product_id, customer_id, revision_no, title, body, source_refs,
  content_digest, created_by
)
VALUES
  (
    '00000000-0000-4000-8000-000000130902',
    '00000000-0000-4000-8000-000000130901',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    1,
    'M13 H-08 HUNT_REPORT valid (H3 ACCEPT)',
    'Synthetic HUNT_REPORT body for the M13 H-08 gate: H3 ACCEPT provenance is valid.',
    '[{"artifactId":"00000000-0000-4000-8000-000000130802","digest":"7777777777777777777777777777777777777777777777777777777777777777"},{"artifactId":"00000000-0000-4000-8000-000000130801","digest":"6666666666666666666666666666666666666666666666666666666666666666"}]'::jsonb,
    '9af23cb1ad1ae37a95c8b7eae057f0d2ca8b51d5f8b3ae90c0dc5879f9b35a6e',
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local')
  ),
  (
    '00000000-0000-4000-8000-000000130904',
    '00000000-0000-4000-8000-000000130903',
    (SELECT id FROM customers.organizations WHERE name = 'Northwind Aviation'),
    1,
    'M13 H-08 HUNT_REPORT without H3 ACCEPT',
    'Synthetic HUNT_REPORT body for the M13 H-08 gate: no H3 ACCEPT gate result exists.',
    '[{"artifactId":"00000000-0000-4000-8000-000000130803","digest":"8888888888888888888888888888888888888888888888888888888888888888"}]'::jsonb,
    '54c55fd9ee0b53a10806ce42b06c6590fd4c8dc32104680479cbc2542b925ed4',
    (SELECT id FROM identity.users WHERE email = 'reviewer@cyberjab.local')
  );

UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-000000130902'
WHERE id = '00000000-0000-4000-8000-000000130901';

UPDATE products.products
SET current_revision_id = '00000000-0000-4000-8000-000000130904'
WHERE id = '00000000-0000-4000-8000-000000130903';

COMMIT;

DO $$
BEGIN
  IF (SELECT count(*) FROM products.products
      WHERE id IN ('00000000-0000-4000-8000-000000130901',
                   '00000000-0000-4000-8000-000000130903')) <> 2 THEN
    RAISE EXCEPTION 'm13 hunt report fixture: products missing';
  END IF;
  IF (SELECT count(*) FROM harness.gate_results
      WHERE id = '00000000-0000-4000-8000-000000130a01'
        AND gate = 'H3' AND outcome = 'ACCEPT') <> 1 THEN
    RAISE EXCEPTION 'm13 hunt report fixture: H3 ACCEPT gate missing';
  END IF;
  RAISE NOTICE 'm13 hunt report fixture: rows are in place';
END
$$;
