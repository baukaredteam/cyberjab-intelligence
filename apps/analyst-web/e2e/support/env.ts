import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

/** apps/analyst-web */
export const appDir = path.resolve(here, "../..");
/** repository root */
export const repoRoot = path.resolve(appDir, "../..");
export const backendDir = path.join(repoRoot, "backend");
export const frontendDir = appDir;

export const runId =
  process.env.M1_RUN_ID ?? new Date().toISOString().replace(/[:.]/g, "-");

export const artifactsDir = process.env.M1_ARTIFACTS_DIR
  ? path.resolve(process.env.M1_ARTIFACTS_DIR)
  : path.join(repoRoot, "test-results", runId);

export const backendUrl = process.env.M1_BACKEND_URL ?? "http://127.0.0.1:8000";
export const frontendUrl = process.env.M1_FRONTEND_URL ?? "http://127.0.0.1:5173";

export const databaseUrl =
  process.env.DATABASE_URL ??
  "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test";
export const databaseUrlMigrator =
  process.env.DATABASE_URL_MIGRATOR ??
  "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test";

export const identities = {
  analyst: "analyst@cyberjab.local",
  reviewer: "reviewer@cyberjab.local",
  limited: "limited@cyberjab.local",
} as const;

export function ensureArtifacts(): void {
  for (const directory of [
    artifactsDir,
    path.join(artifactsDir, "screenshots"),
    path.join(artifactsDir, "api-json"),
    path.join(artifactsDir, "sql"),
  ]) {
    fs.mkdirSync(directory, { recursive: true });
  }
}

export function backendEnv(): NodeJS.ProcessEnv {
  return {
    ...process.env,
    APP_ENV: "development",
    AUTH_MODE: "mock",
    ENABLE_DEV_IDENTITY: "1",
    DATABASE_URL: databaseUrl,
    DATABASE_URL_MIGRATOR: databaseUrlMigrator,
    LOG_LEVEL: process.env.LOG_LEVEL ?? "INFO",
  };
}

export function psqlBinary(): string {
  if (process.env.PSQL_BIN) {
    return process.env.PSQL_BIN;
  }
  const windowsDefault = "C:\\Program Files\\PostgreSQL\\18\\bin\\psql.exe";
  if (process.platform === "win32" && fs.existsSync(windowsDefault)) {
    return windowsDefault;
  }
  return "psql";
}
