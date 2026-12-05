#!/usr/bin/env node
/**
 * Local simulation of the CI psql environment for the M1-07 gate.
 *
 * Reads the disposable test database passwords from pgpass (the designated
 * local credential store), builds DSNs that carry the passwords in the URL,
 * sets PGPASSWORD to a deliberately wrong value (the CI job sets `postgres`),
 * and runs the normal gate. The passwords are never printed.
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const host = process.env.M1_DB_HOST ?? "localhost";
const port = process.env.M1_DB_PORT ?? "5432";
const database = process.env.M1_DB_NAME ?? "cyberjab_test";
const runId = process.argv[2] ?? `ci-simulation-${Date.now()}`;

function pgpassFile() {
  if (process.env.PGPASSFILE) {
    return process.env.PGPASSFILE;
  }
  if (process.env.APPDATA) {
    return path.join(process.env.APPDATA, "postgresql", "pgpass.conf");
  }
  if (process.env.HOME) {
    return path.join(process.env.HOME, ".pgpass");
  }
  throw new Error("No pgpass location available");
}

function splitLine(line) {
  const fields = [];
  let current = "";
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (char === "\\" && index + 1 < line.length) {
      current += line[index + 1];
      index += 1;
    } else if (char === ":") {
      fields.push(current);
      current = "";
    } else {
      current += char;
    }
  }
  fields.push(current);
  return fields;
}

function passwordFor(user) {
  const file = pgpassFile();
  if (!fs.existsSync(file)) {
    throw new Error(`pgpass file not found: ${file}`);
  }
  for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    if (!line || line.startsWith("#")) {
      continue;
    }
    const fields = splitLine(line);
    if (fields.length !== 5) {
      continue;
    }
    const [entryHost, entryPort, entryDatabase, entryUser, password] = fields;
    const match = (pattern, value) => pattern === "*" || pattern === value;
    if (
      match(entryHost, host) &&
      match(entryPort, port) &&
      match(entryDatabase, database) &&
      match(entryUser, user)
    ) {
      return password;
    }
  }
  throw new Error(`No pgpass entry for ${user}@${host}:${port}/${database}`);
}

const migrator = passwordFor("cyberjab_migrator");
const app = passwordFor("cyberjab_app");
const env = {
  ...process.env,
  PGPASSWORD: "postgres",
  DATABASE_URL_MIGRATOR: `postgresql+psycopg://cyberjab_migrator:${encodeURIComponent(migrator)}@${host}:${port}/${database}`,
  DATABASE_URL: `postgresql+psycopg://cyberjab_app:${encodeURIComponent(app)}@${host}:${port}/${database}`,
  M1_RUN_ID: runId,
};

const runner = path.join(repoRoot, "scripts", "run-m1-e2e.ps1");
const result = spawnSync(
  "powershell",
  ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", runner, "-RunId", runId, "-SkipBuild"],
  { cwd: repoRoot, env, stdio: "inherit" },
);
process.exit(result.status ?? 1);
