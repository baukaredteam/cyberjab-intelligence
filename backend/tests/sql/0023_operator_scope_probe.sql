-- Alias entry point for the 0023 non-vacuity probes.
--
-- The probe body lives in 0023_operator_scope.sql (the path named by the
-- design note and by the 0018-0022 convention). This file exists so the
-- ticket's 0023_operator_scope_probe.sql name resolves to the same checks;
-- \ir includes it relative to this file, so both names run identically.
--
-- Usage:
--   psql "$APP_URL" -f backend/tests/sql/0023_operator_scope_probe.sql

\ir 0023_operator_scope.sql
