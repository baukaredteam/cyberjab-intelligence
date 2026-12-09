-- Remove the synthetic 0032 fixtures (run as cyberjab_migrator).
--
-- The probe rolls every write back, so only the seed family remains. The
-- revocation table is deleted first because it references the seed revisions.
--
-- Usage:
--   psql "$MIGRATOR_URL" -v ON_ERROR_STOP=1 -f backend/tests/sql/0032_fts_cleanup.sql

\encoding UTF8
\set ON_ERROR_STOP on

DELETE FROM search.revocations
WHERE entity_id::text LIKE '00000000-0000-4000-8000-0000000320%';
DELETE FROM search.search_documents
WHERE entity_id::text LIKE '00000000-0000-4000-8000-0000000320%';

SELECT (count(*) = 0) AS ok
FROM search.search_documents
WHERE entity_id::text LIKE '00000000-0000-4000-8000-0000000320%' \gset
\if :ok
  \echo 'PASS cleanup: the 0032 document family is gone'
\else
  \echo 'FAIL cleanup: 0032 documents remain'
  DO $$ BEGIN RAISE EXCEPTION '0032 cleanup FAILED'; END $$;
\endif
