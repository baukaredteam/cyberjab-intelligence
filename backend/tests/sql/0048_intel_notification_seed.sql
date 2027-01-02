-- Synthetic fixtures for the 0048 INTEL_NOTIFICATION / feedback_triage probes
-- (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0048_intel_notification_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000108* so cleanup removes
-- exactly these rows. Products, deliveries, feedback tasks and triage rows are
-- written by the probe as cyberjab_app inside one transaction that is rolled back.

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000108a00', '0048 intel tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0048-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000108b00', '0048 intel tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0048-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000108a01', '0048-analyst-a@example.test',
   '0048 analyst A', true),
  ('00000000-0000-4000-8000-000000108a02', '0048-reviewer-a@example.test',
   '0048 reviewer A', true),
  ('00000000-0000-4000-8000-000000108b01', '0048-analyst-b@example.test',
   '0048 analyst B', true)
ON CONFLICT DO NOTHING;

INSERT INTO identity.user_roles (user_id, role_name)
VALUES
  ('00000000-0000-4000-8000-000000108a01', 'ANALYST'),
  ('00000000-0000-4000-8000-000000108a02', 'REVIEWER'),
  ('00000000-0000-4000-8000-000000108b01', 'ANALYST')
ON CONFLICT DO NOTHING;

INSERT INTO identity.customer_access (user_id, customer_id, access_level)
VALUES
  ('00000000-0000-4000-8000-000000108a01', '00000000-0000-4000-8000-000000108a00', 'write'),
  ('00000000-0000-4000-8000-000000108a02', '00000000-0000-4000-8000-000000108a00', 'write'),
  ('00000000-0000-4000-8000-000000108b01', '00000000-0000-4000-8000-000000108b00', 'write')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-000000108101', 'feed:0048-intel-probe-a'),
  ('00000000-0000-4000-8000-000000108102', 'feed:0048-intel-probe-b')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-000000108201',
   '00000000-0000-4000-8000-000000108101', 1,
   '0048 intel report A', 'Synthetic intel probe report A.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('a', 64)),
  ('00000000-0000-4000-8000-000000108202',
   '00000000-0000-4000-8000-000000108102', 1,
   '0048 intel report B', 'Synthetic intel probe report B.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('b', 64))
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-000000108301',
   '00000000-0000-4000-8000-000000108a00',
   '00000000-0000-4000-8000-000000108101', NULL),
  ('00000000-0000-4000-8000-000000108302',
   '00000000-0000-4000-8000-000000108b00',
   '00000000-0000-4000-8000-000000108102', NULL)
ON CONFLICT DO NOTHING;

INSERT INTO relevance.match_revisions (
  id, match_id, customer_id, report_id, report_revision_id,
  profile_revision_id, revision_no, rule_version, outcome, rationale,
  factors, content_digest, actor)
VALUES
  ('00000000-0000-4000-8000-000000108401',
   '00000000-0000-4000-8000-000000108301',
   '00000000-0000-4000-8000-000000108a00',
   '00000000-0000-4000-8000-000000108101',
   '00000000-0000-4000-8000-000000108201',
   NULL, 1, 'relevance-v2', 'MATCH', '0048 synthetic', '[]'::jsonb,
   repeat('c', 64), 'system'),
  ('00000000-0000-4000-8000-000000108403',
   '00000000-0000-4000-8000-000000108301',
   '00000000-0000-4000-8000-000000108a00',
   '00000000-0000-4000-8000-000000108101',
   '00000000-0000-4000-8000-000000108201',
   NULL, 2, 'relevance-v2', 'MATCH', '0048 synthetic 2', '[]'::jsonb,
   repeat('e', 64), 'system'),
  ('00000000-0000-4000-8000-000000108402',
   '00000000-0000-4000-8000-000000108302',
   '00000000-0000-4000-8000-000000108b00',
   '00000000-0000-4000-8000-000000108102',
   '00000000-0000-4000-8000-000000108202',
   NULL, 1, 'relevance-v2', 'NO_MATCH', '0048 synthetic', '[]'::jsonb,
   repeat('d', 64), 'system')
ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF (SELECT count(*) FROM customers.organizations
      WHERE id IN ('00000000-0000-4000-8000-000000108a00',
                   '00000000-0000-4000-8000-000000108b00')) = 2
     AND (SELECT count(*) FROM identity.users
          WHERE id IN ('00000000-0000-4000-8000-000000108a01',
                       '00000000-0000-4000-8000-000000108a02',
                       '00000000-0000-4000-8000-000000108b01')) = 3
     AND (SELECT count(*) FROM intelligence.reports
          WHERE id IN ('00000000-0000-4000-8000-000000108101',
                       '00000000-0000-4000-8000-000000108102')) = 2
     AND (SELECT count(*) FROM intelligence.report_revisions
          WHERE id IN ('00000000-0000-4000-8000-000000108201',
                       '00000000-0000-4000-8000-000000108202')) = 2
     AND (SELECT count(*) FROM relevance.matches
          WHERE id IN ('00000000-0000-4000-8000-000000108301',
                       '00000000-0000-4000-8000-000000108302')) = 2
     AND (SELECT count(*) FROM relevance.match_revisions
          WHERE id IN ('00000000-0000-4000-8000-000000108401',
                       '00000000-0000-4000-8000-000000108402',
                       '00000000-0000-4000-8000-000000108403')) = 3
     AND (SELECT version_num FROM public.alembic_version) IN ('0048', '0049', '0050', '0051') THEN
    RAISE NOTICE '0048 seed: rows and head are in place';
  ELSE
    RAISE EXCEPTION '0048 seed: fixtures or the 0048 schema are missing';
  END IF;
END
$$;
