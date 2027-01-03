#!/usr/bin/env node
/**
 * Rebuild the disposable test database for the M3-01 runtime gate.
 *
 * Migrates down/up from clean to EXPECTED_HEAD (default 0050), seeds identities
 * and organizations, imports the synthetic fixtures and recomputes relevance.
 * The Playwright spec starts its own servers, exactly like the M1 gate.
 */
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const backendDir = path.join(repoRoot, "backend");

const migratorUrl =
  process.env.DATABASE_URL_MIGRATOR ??
  "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test";
const runtimeUrl =
  process.env.DATABASE_URL ??
  "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test";

// The gate pins its own head so the check keeps meaning what it says when a
// newer migration lands. Set EXPECTED_HEAD to gate an older branch; the default
// tracks the current branch head (0051).
const expectedHead = process.env.EXPECTED_HEAD ?? "0051";

const env = {
  ...process.env,
  DATABASE_URL_MIGRATOR: migratorUrl,
  DATABASE_URL: runtimeUrl,
};

// 0018-0022 reopen closed security holes on downgrade, 0023 refuses to drop
// open intake work, 0024 refuses to drop budget history, 0027-0029 refuse to
// drop assessment, hypothesis-lifecycle and provider-budget history, and
// 0030-0034 refuse to drop M5 release, delivery, search and memory history or
// the M6-R4 environment/declaration rows; 0035-0037 refuse to drop the M7 feed,
// onboarding and agent history; 0040-0042 refuse to drop the M8 egress,
// report-link and tenant-revision objects; 0043 refuses to drop the M9 agent
// control tables and the widened roles; 0044 refuses to drop the M10 hunt
// hypothesis tables; 0045 refuses to drop the M11 harness objects; 0046
// refuses to drop HUNT_REPORT products; 0047 refuses to drop the M12 copilot
// objects; 0048 refuses to drop INTEL_NOTIFICATION products or feedback triage
// rows; 0049 refuses to drop the M15 multiagent schema without a waiver; 0050
// refuses to drop the Threadlinqs sync storage without a waiver; 0051 refuses to
// drop redacted raw-log payloads without a waiver.
// This is a disposable database and its data is truncated first, so all owner
// waivers are explicit here and nowhere else.
const migrationEnv = {
  ...env,
  PGOPTIONS: [
    process.env.PGOPTIONS,
    "-c app.allow_security_regression=true",
    "-c app.allow_pending_job_drop=true",
    "-c app.allow_budget_history_drop=true",
    "-c app.allow_m4_assessment_drop=true",
    "-c app.allow_m4_status_drop=true",
    "-c app.allow_m5_release_drop=true",
    "-c app.allow_m5_delivery_drop=true",
    "-c app.allow_m5_fts_drop=true",
    "-c app.allow_m5_memory_drop=true",
    "-c app.allow_m6_r4_drop=true",
    "-c app.allow_m7_a_drop=true",
    "-c app.allow_m7_b_drop=true",
    "-c app.allow_m7_c_drop=true",
    "-c app.allow_m8_a_drop=true",
    "-c app.allow_m8_c_drop=true",
    "-c app.allow_m8_f_drop=true",
    "-c app.allow_m9_drop=true",
    "-c app.allow_m10_drop=true",
    "-c app.allow_m11_drop=true",
    "-c app.allow_m11_report_drop=true",
    "-c app.allow_m12_drop=true",
    "-c app.allow_m13_notification_drop=true",
    "-c app.allow_m15_drop=true",
    "-c app.allow_m15_05b_drop=true",
  ]
    .filter(Boolean)
    .join(" "),
};

// 0016 refuses to downgrade while relevance-v2 match revisions exist. The
// database is disposable, so clear application data first (keeping
// alembic_version) and let the schema downgrade run from a known state.
const resetScript = `
import os
from sqlalchemy import create_engine, text

engine = create_engine(os.environ["DATABASE_URL_MIGRATOR"])
with engine.begin() as connection:
    connection.execute(text("""
        DO $$
        DECLARE table_row record;
        BEGIN
          FOR table_row IN
            SELECT schemaname, tablename
            FROM pg_tables
            WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
              AND tablename <> 'alembic_version'
          LOOP
            EXECUTE format(
              'TRUNCATE TABLE %I.%I CASCADE',
              table_row.schemaname,
              table_row.tablename
            );
          END LOOP;
        END
        $$;
    """))
engine.dispose()
`;

const steps = [
  ["reset disposable data", ["run", "python", "-c", resetScript]],
  ["alembic downgrade base", ["run", "alembic", "downgrade", "base"]],
  [
    `alembic upgrade ${expectedHead}`,
    ["run", "alembic", "upgrade", expectedHead],
  ],
  ["seed", ["run", "python", "scripts/seed.py"]],
  ["import fixtures", ["run", "python", "scripts/import_fixtures.py"]],
  ["recompute relevance", ["run", "python", "scripts/recompute_relevance.py"]],
];

for (const [label, args] of steps) {
  console.log(`\n== ${label} ==`);
  const result = spawnSync("uv", args, {
    cwd: backendDir,
    env: migrationEnv,
    stdio: "inherit",
    windowsHide: true,
  });
  if (result.error) {
    console.error(`${label} failed to start: ${result.error.message}`);
    process.exit(1);
  }
  if (result.status !== 0) {
    console.error(`${label} failed with exit code ${result.status}`);
    process.exit(result.status ?? 1);
  }
}

console.log("\n== alembic current ==");
const current = spawnSync("uv", ["run", "alembic", "current"], {
  cwd: backendDir,
  env: migrationEnv,
  encoding: "utf8",
  windowsHide: true,
});
if (current.error) {
  console.error(`alembic current failed to start: ${current.error.message}`);
  process.exit(1);
}
if (current.status !== 0) {
  console.error(`alembic current failed with exit code ${current.status}`);
  process.exit(current.status ?? 1);
}
const revisionLine = current.stdout.trim().split(/\r?\n/).at(-1) ?? "";
process.stdout.write(`${revisionLine}\n`);
if (!revisionLine.startsWith(expectedHead)) {
  console.error(`expected head revision ${expectedHead}, got: ${revisionLine}`);
  process.exit(1);
}

console.log(`\nM3 test database prepared at head ${expectedHead}.`);
