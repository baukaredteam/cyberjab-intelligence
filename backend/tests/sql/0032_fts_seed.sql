-- Synthetic fixtures for the 0032 scoped-FTS probes (run as cyberjab_migrator).
--
-- The family is fixed and idempotent: entity ids live under the
-- 00000000-0000-4000-8000-0000000320xx prefix, revisions under ...0321xx.
-- 60 Northwind documents carry the shared token "northwind"; five Meridian
-- documents carry the same token so the probe can prove scope isolation. Two
-- extra Northwind rows cover Cyrillic and an identifier-shaped token.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0032_fts_seed.sql

\encoding UTF8
\set ON_ERROR_STOP on

DELETE FROM search.revocations
WHERE entity_id::text LIKE '00000000-0000-4000-8000-0000000320%';
DELETE FROM search.search_documents
WHERE entity_id::text LIKE '00000000-0000-4000-8000-0000000320%';

INSERT INTO search.search_documents (
  customer_id, entity_type, entity_id, revision_id, content_digest, title, body,
  source_refs)
SELECT
  org.id,
  'REPORT',
  ('00000000-0000-4000-8000-0000000320' || lpad(n::text, 2, '0'))::uuid,
  ('00000000-0000-4000-8000-0000000321' || lpad(n::text, 2, '0'))::uuid,
  repeat(lpad(n::text, 2, '0'), 32),
  'Synthetic advisory ' || n || ' Northwind',
  'Northwind aviation synthetic advisory ' || n
    || ' covering phishing infrastructure and mitigation steps.',
  jsonb_build_array(
    jsonb_build_object(
      'entity', 'REPORT',
      'revision_id', '00000000-0000-4000-8000-0000000321' || lpad(n::text, 2, '0'),
      'digest', repeat(lpad(n::text, 2, '0'), 32)
    )
  )
FROM customers.organizations org
CROSS JOIN generate_series(1, 60) AS n
WHERE org.name = 'Northwind Aviation';

INSERT INTO search.search_documents (
  customer_id, entity_type, entity_id, revision_id, content_digest, title, body,
  source_refs)
SELECT
  org.id,
  'REPORT',
  ('00000000-0000-4000-8000-0000000320' || lpad((60 + n)::text, 2, '0'))::uuid,
  ('00000000-0000-4000-8000-0000000321' || lpad((60 + n)::text, 2, '0'))::uuid,
  repeat(lpad((60 + n)::text, 2, '0'), 32),
  'Synthetic advisory ' || (60 + n) || ' Meridian',
  'Northwind aviation synthetic advisory ' || (60 + n)
    || ' stored for the second customer only.',
  jsonb_build_array(
    jsonb_build_object(
      'entity', 'REPORT',
      'revision_id', '00000000-0000-4000-8000-0000000321'
        || lpad((60 + n)::text, 2, '0'),
      'digest', repeat(lpad((60 + n)::text, 2, '0'), 32)
    )
  )
FROM customers.organizations org
CROSS JOIN generate_series(1, 5) AS n
WHERE org.name = 'Meridian Fintech';

INSERT INTO search.search_documents (
  customer_id, entity_type, entity_id, revision_id, content_digest, title, body,
  source_refs)
SELECT
  org.id,
  'REPORT',
  '00000000-0000-4000-8000-000000032090',
  '00000000-0000-4000-8000-000000032190',
  repeat('90', 32),
  'Кибератака на энергетический сектор',
  'Кибератака эксплуатирует уязвимость и требует проверки сегментации сети.',
  jsonb_build_array(
    jsonb_build_object(
      'entity', 'REPORT',
      'revision_id', '00000000-0000-4000-8000-000000032190',
      'digest', repeat('90', 32)
    )
  )
FROM customers.organizations org
WHERE org.name = 'Northwind Aviation';

INSERT INTO search.search_documents (
  customer_id, entity_type, entity_id, revision_id, content_digest, title, body,
  source_refs)
SELECT
  org.id,
  'REPORT',
  '00000000-0000-4000-8000-000000032091',
  '00000000-0000-4000-8000-000000032191',
  repeat('91', 32),
  'CVE-2026-0001 advisory',
  'CVE-2026-0001 is exploited in the synthetic lab only.',
  jsonb_build_array(
    jsonb_build_object(
      'entity', 'REPORT',
      'revision_id', '00000000-0000-4000-8000-000000032191',
      'digest', repeat('91', 32)
    )
  )
FROM customers.organizations org
WHERE org.name = 'Northwind Aviation';

SELECT (
  (SELECT count(*) FROM search.search_documents
   WHERE entity_id::text LIKE '00000000-0000-4000-8000-0000000320%') = 67
  AND (SELECT count(*) FROM search.search_documents d
       JOIN customers.organizations o ON o.id = d.customer_id
       WHERE o.name = 'Northwind Aviation'
         AND d.entity_id::text LIKE '00000000-0000-4000-8000-0000000320%') = 62
) AS ok \gset
\if :ok
  \echo 'PASS seed: 62 Northwind and 5 Meridian synthetic documents are present'
\else
  \echo 'FAIL seed: the 0032 document family is incomplete'
  DO $$ BEGIN RAISE EXCEPTION '0032 seed FAILED'; END $$;
\endif
