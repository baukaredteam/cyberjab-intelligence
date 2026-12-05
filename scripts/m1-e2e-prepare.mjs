#!/usr/bin/env node
/**
 * Rebuild the disposable test database for the M1-07 runtime gate:
 * migrate down/up from clean, then seed, import fixtures and recompute relevance.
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

const env = {
  ...process.env,
  DATABASE_URL_MIGRATOR: migratorUrl,
  DATABASE_URL: runtimeUrl,
};

const steps = [
  ["alembic downgrade base", ["run", "alembic", "downgrade", "base"]],
  ["alembic upgrade head", ["run", "alembic", "upgrade", "head"]],
  ["seed", ["run", "python", "scripts/seed.py"]],
  ["import fixtures", ["run", "python", "scripts/import_fixtures.py"]],
  ["recompute relevance", ["run", "python", "scripts/recompute_relevance.py"]],
];

for (const [label, args] of steps) {
  console.log(`\n== ${label} ==`);
  const result = spawnSync("uv", args, {
    cwd: backendDir,
    env,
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
console.log("\nM1 test database prepared.");
