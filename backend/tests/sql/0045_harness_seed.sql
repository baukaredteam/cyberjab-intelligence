-- Synthetic fixtures for the 0045 harness probes (run as cyberjab_migrator).
--
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0045_harness_seed.sql
--
-- Fixed UUID family 00000000-0000-4000-8000-000000105* so cleanup can remove
-- exactly these rows. Runs, events, artifacts, gate results and hunt evidence
-- are written by the probe through the SECURITY DEFINER functions in one
-- transaction that is rolled back, so the probe exercises the real write path.

\set ON_ERROR_STOP on

INSERT INTO customers.organizations (id, name, sector, geo, platforms, siem)
VALUES
  ('00000000-0000-4000-8000-000000105a00', '0045 harness tenant A',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0045-synthetic'], 'qradar'),
  ('00000000-0000-4000-8000-000000105b00', '0045 harness tenant B',
   'aviation', ARRAY['Kazakhstan'], ARRAY['0045-synthetic'], 'qradar')
ON CONFLICT DO NOTHING;

INSERT INTO identity.users (id, email, display_name, is_synthetic)
VALUES
  ('00000000-0000-4000-8000-000000105a01', '0045-analyst-a@example.test',
   '0045 analyst A', true),
  ('00000000-0000-4000-8000-000000105a02', '0045-reviewer-a@example.test',
   '0045 reviewer A', true),
  ('00000000-0000-4000-8000-000000105b01', '0045-analyst-b@example.test',
   '0045 analyst B', true)
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.reports (id, source_key)
VALUES
  ('00000000-0000-4000-8000-000000105101', 'feed:0045-harness-probe-a'),
  ('00000000-0000-4000-8000-000000105102', 'feed:0045-harness-probe-b'),
  ('00000000-0000-4000-8000-000000105103', 'feed:0045-harness-probe-c')
ON CONFLICT DO NOTHING;

INSERT INTO intelligence.report_revisions (
  id, report_id, revision_no, title, summary, affected_platforms,
  applicability, sectors, geography, content_digest)
VALUES
  ('00000000-0000-4000-8000-000000105201',
   '00000000-0000-4000-8000-000000105101', 1,
   '0045 harness report A',
   'Synthetic sentence used as a verbatim hunt evidence quote.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('a', 64)),
  ('00000000-0000-4000-8000-000000105202',
   '00000000-0000-4000-8000-000000105102', 1,
   '0045 harness report B',
   'Synthetic sentence used as a verbatim hunt evidence quote.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('b', 64)),
  ('00000000-0000-4000-8000-000000105203',
   '00000000-0000-4000-8000-000000105103', 1,
   '0045 harness report C',
   'Synthetic sentence used as a verbatim hunt evidence quote.',
   ARRAY['synthetic-vpn'], 'partial', ARRAY['aviation'], ARRAY['Kazakhstan'],
   repeat('a', 64))
ON CONFLICT DO NOTHING;

INSERT INTO relevance.matches (id, customer_id, report_id, current_revision_id)
VALUES
  ('00000000-0000-4000-8000-000000105301',
   '00000000-0000-4000-8000-000000105a00',
   '00000000-0000-4000-8000-000000105101', NULL),
  ('00000000-0000-4000-8000-000000105302',
   '00000000-0000-4000-8000-000000105b00',
   '00000000-0000-4000-8000-000000105102', NULL),
  ('00000000-0000-4000-8000-000000105303',
   '00000000-0000-4000-8000-000000105a00',
   '00000000-0000-4000-8000-000000105103', NULL)
ON CONFLICT DO NOTHING;

DO $$
BEGIN
  IF (SELECT count(*) FROM customers.organizations
      WHERE id IN ('00000000-0000-4000-8000-000000105a00',
                   '00000000-0000-4000-8000-000000105b00')) = 2
     AND (SELECT count(*) FROM identity.users
          WHERE id IN ('00000000-0000-4000-8000-000000105a01',
                       '00000000-0000-4000-8000-000000105a02',
                       '00000000-0000-4000-8000-000000105b01')) = 3
     AND (SELECT count(*) FROM intelligence.reports
          WHERE id IN ('00000000-0000-4000-8000-000000105101',
                       '00000000-0000-4000-8000-000000105102',
                       '00000000-0000-4000-8000-000000105103')) = 3
     AND (SELECT count(*) FROM intelligence.report_revisions
          WHERE id IN ('00000000-0000-4000-8000-000000105201',
                       '00000000-0000-4000-8000-000000105202',
                       '00000000-0000-4000-8000-000000105203')) = 3
     AND (SELECT count(*) FROM relevance.matches
          WHERE id IN ('00000000-0000-4000-8000-000000105301',
                       '00000000-0000-4000-8000-000000105302',
                       '00000000-0000-4000-8000-000000105303')) = 3
     AND (SELECT version_num FROM public.alembic_version) IN ('0045', '0046', '0047', '0048', '0049', '0050', '0051') THEN
    RAISE NOTICE '0045 seed: rows and head are in place';
  ELSE
    RAISE EXCEPTION '0045 seed: fixtures or the 0045 schema are missing';
  END IF;
END
$$;
