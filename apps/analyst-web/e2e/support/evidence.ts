import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

import { test, type Page } from "@playwright/test";

import {
  artifactsDir,
  backendUrl,
  databaseUrlMigrator,
  frontendUrl,
  psqlBinary,
  repoRoot,
  runId,
} from "./env";

export type StepRecord = {
  name: string;
  status: "passed" | "failed" | "skipped";
  started_at: string;
  duration_ms: number;
  error?: string;
};

export type ConsoleRecord = {
  at: string;
  type: string;
  text: string;
  location: string;
};

export type NetworkRecord = {
  at: string;
  method: string;
  url: string;
  status: number | null;
  resource_type: string;
  failure: string | null;
};

export const steps: StepRecord[] = [];
const consoleRecords: ConsoleRecord[] = [];
const networkRecords: NetworkRecord[] = [];
const unexpected: string[] = [];
const expectedTransitions: string[] = [];
const startedAt = new Date();

export async function runStep(name: string, body: () => Promise<void>): Promise<void> {
  const started = Date.now();
  const startedIso = new Date().toISOString();
  try {
    await test.step(name, body);
    steps.push({
      name,
      status: "passed",
      started_at: startedIso,
      duration_ms: Date.now() - started,
    });
  } catch (cause) {
    steps.push({
      name,
      status: "failed",
      started_at: startedIso,
      duration_ms: Date.now() - started,
      error: cause instanceof Error ? cause.message : String(cause),
    });
    throw cause;
  }
}

export function skipStep(name: string, reason: string): void {
  steps.push({
    name,
    status: "skipped",
    started_at: new Date().toISOString(),
    duration_ms: 0,
    error: reason,
  });
}

function now(): string {
  return new Date().toISOString();
}

export function watchPage(page: Page): void {
  page.on("console", (message) => {
    const record: ConsoleRecord = {
      at: now(),
      type: message.type(),
      text: message.text(),
      location: `${message.location().url}:${message.location().lineNumber}`,
    };
    consoleRecords.push(record);
    if (message.type() === "error") {
      unexpected.push(`console.error: ${record.text}`);
    }
  });
  page.on("pageerror", (error) => {
    unexpected.push(`pageerror: ${error.message}`);
  });
  page.on("requestfailed", (request) => {
    const record: NetworkRecord = {
      at: now(),
      method: request.method(),
      url: request.url(),
      status: null,
      resource_type: request.resourceType(),
      failure: request.failure()?.errorText ?? "unknown",
    };
    networkRecords.push(record);
    if (request.url().includes("/api/")) {
      unexpected.push(`request failed: ${request.method()} ${request.url()} (${record.failure})`);
    }
  });
  page.on("response", (response) => {
    const request = response.request();
    const resourceType = request.resourceType();
    if (resourceType !== "fetch" && resourceType !== "xhr" && resourceType !== "document") {
      return;
    }
    const record: NetworkRecord = {
      at: now(),
      method: request.method(),
      url: response.url(),
      status: response.status(),
      resource_type: resourceType,
      failure: null,
    };
    if (response.url().includes("/api/") || response.url().includes("/health")) {
      networkRecords.push(record);
    }
    if (response.url().includes("/api/") && response.status() >= 400) {
      unexpected.push(`API ${response.status()}: ${request.method()} ${response.url()}`);
    }
    if (response.url().includes("/api/") && response.status() >= 500) {
      unexpected.push(`API 5xx: ${request.method()} ${response.url()}`);
    }
  });
}

export function unexpectedMessages(): string[] {
  return [...unexpected];
}

/** Move deliberately induced transition noise (e.g. a restart abort) out of the gate. */
export function drainUnexpected(reason: string): string[] {
  const taken = unexpected.splice(0, unexpected.length);
  if (taken.length > 0) {
    expectedTransitions.push(...taken.map((message) => `${reason}: ${message}`));
  }
  return taken;
}

export function writeArtifact(relativePath: string, content: string): string {
  const target = path.join(artifactsDir, relativePath);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  fs.writeFileSync(target, content, "utf8");
  return target;
}

export function writeJsonArtifact(relativePath: string, data: unknown): string {
  return writeArtifact(relativePath, `${JSON.stringify(data, null, 2)}\n`);
}

export async function screenshot(page: Page, name: string): Promise<void> {
  const target = path.join(artifactsDir, "screenshots", `${name}.png`);
  fs.mkdirSync(path.dirname(target), { recursive: true });
  await page.screenshot({ path: target, fullPage: true });
}

function commandVersion(command: string, args: string[]): string {
  const result =
    process.platform === "win32" && command === "pnpm"
      ? spawnSync("cmd.exe", ["/d", "/s", "/c", "pnpm --version"], {
          encoding: "utf8",
          windowsHide: true,
        })
      : spawnSync(command, args, { encoding: "utf8", windowsHide: true });
  return result.status === 0 ? result.stdout.trim().split("\n")[0] ?? "" : "unavailable";
}

function gitSha(): string {
  if (process.env.M1_COMMIT_SHA) {
    return process.env.M1_COMMIT_SHA;
  }
  const result = spawnSync("git", ["rev-parse", "HEAD"], {
    cwd: repoRoot,
    encoding: "utf8",
    windowsHide: true,
  });
  return result.status === 0 ? result.stdout.trim() : "unknown";
}

function psqlEnv(): NodeJS.ProcessEnv {
  const raw = databaseUrlMigrator.replace("postgresql+psycopg://", "postgresql://");
  const url = new URL(raw);
  return {
    ...process.env,
    PGHOST: url.hostname,
    PGPORT: url.port || "5432",
    PGUSER: decodeURIComponent(url.username),
    PGDATABASE: url.pathname.replace(/^\//, ""),
  };
}

function runSql(label: string, sql: string): string {
  const result = spawnSync(
    psqlBinary(),
    ["-X", "-v", "ON_ERROR_STOP=1", "-c", sql],
    { encoding: "utf8", env: psqlEnv(), windowsHide: true },
  );
  if (result.status !== 0) {
    throw new Error(`psql ${label} failed: ${result.stderr}`);
  }
  return result.stdout;
}

export function executeSql(sql: string): string {
  return runSql("execute", sql);
}

export function snapshotSql(): string[] {
  const written: string[] = [];
  const snapshots: { name: string; query: string }[] = [
    {
      name: "hypothesis_revisions.csv",
      query:
        "COPY (SELECT h.id AS hypothesis_id, a.id AS analysis_id, a.customer_id, " +
        "a.report_id, h.status, r.revision_no, r.id AS revision_id, r.statement, " +
        "r.content_digest, r.created_at, u.email AS author_email " +
        "FROM analysis.hypothesis_revisions r " +
        "JOIN analysis.hypotheses h ON h.id = r.hypothesis_id " +
        "JOIN analysis.analyses a ON a.id = h.analysis_id " +
        "LEFT JOIN identity.users u ON u.id = r.author_id " +
        "ORDER BY r.created_at, r.revision_no) TO STDOUT WITH CSV HEADER",
    },
    {
      name: "review_decisions.csv",
      query:
        "COPY (SELECT d.id, d.decision, d.rationale, d.created_at, " +
        "d.hypothesis_id, d.hypothesis_revision_id, r.revision_no, u.email AS reviewer_email " +
        "FROM review.review_decisions d " +
        "JOIN analysis.hypothesis_revisions r ON r.id = d.hypothesis_revision_id " +
        "LEFT JOIN identity.users u ON u.id = d.reviewer_id " +
        "ORDER BY d.created_at) TO STDOUT WITH CSV HEADER",
    },
    {
      name: "products.csv",
      query:
        "COPY (SELECT p.id, p.customer_id, p.hypothesis_id, r.revision_no, r.title, " +
        "r.body, r.source_refs, r.content_digest, r.created_at " +
        "FROM products.products p " +
        "JOIN products.product_revisions r ON r.id = p.current_revision_id " +
        "ORDER BY r.created_at) TO STDOUT WITH CSV HEADER",
    },
    {
      name: "audit_events.csv",
      query:
        "COPY (SELECT e.occurred_at, e.action, e.object_type, e.object_id, e.revision_id, " +
        "u.email AS actor_email, e.correlation_id, e.payload " +
        "FROM governance.audit_events e " +
        "LEFT JOIN identity.users u ON u.id = e.actor_id " +
        "ORDER BY e.occurred_at, e.id) TO STDOUT WITH CSV HEADER",
    },
    {
      name: "matches.csv",
      query:
        "COPY (SELECT m.customer_id, m.report_id, r.revision_no, r.outcome, " +
        "r.rule_version, r.content_digest, r.created_at " +
        "FROM relevance.matches m " +
        "JOIN relevance.match_revisions r ON r.id = m.current_revision_id " +
        "ORDER BY m.customer_id, m.report_id) TO STDOUT WITH CSV HEADER",
    },
  ];
  for (const snapshot of snapshots) {
    writeArtifact(path.join("sql", snapshot.name), runSql(snapshot.name, snapshot.query));
    written.push(path.join(artifactsDir, "sql", snapshot.name));
  }
  const counts = runSql(
    "counts",
    "SELECT json_build_object(" +
      "'analyses', (SELECT count(*) FROM analysis.analyses), " +
      "'hypothesis_revisions', (SELECT count(*) FROM analysis.hypothesis_revisions), " +
      "'review_decisions', (SELECT count(*) FROM review.review_decisions), " +
      "'products', (SELECT count(*) FROM products.products), " +
      "'audit_events', (SELECT count(*) FROM governance.audit_events))",
  );
  writeArtifact(path.join("sql", "counts.json"), counts);
  written.push(path.join(artifactsDir, "sql", "counts.json"));
  return written;
}

export function finalizeEvidence(extra: Record<string, unknown>): string {
  fs.mkdirSync(artifactsDir, { recursive: true });
  fs.writeFileSync(
    path.join(artifactsDir, "console.log"),
    `${consoleRecords.map((entry) => JSON.stringify(entry)).join("\n")}\n`,
    "utf8",
  );
  fs.writeFileSync(
    path.join(artifactsDir, "network.log"),
    `${networkRecords
      .map((entry) =>
        [
          entry.at,
          entry.method,
          entry.status ?? "FAILED",
          entry.url,
          entry.failure ?? "",
        ].join("\t"),
      )
      .join("\n")}\n`,
    "utf8",
  );
  let sqlFiles: string[] = [];
  let sqlError: string | null = null;
  try {
    sqlFiles = snapshotSql();
  } catch (cause) {
    sqlError = cause instanceof Error ? cause.message : String(cause);
  }
  const summary = {
    run_id: runId,
    commit_sha: gitSha(),
    branch: commandVersion("git", ["branch", "--show-current"]),
    started_at: startedAt.toISOString(),
    finished_at: new Date().toISOString(),
    backend_url: backendUrl,
    frontend_url: frontendUrl,
    artifacts_dir: artifactsDir,
    versions: {
      node: process.version,
      pnpm: commandVersion("pnpm", ["--version"]),
      uv: commandVersion("uv", ["--version"]),
      python: commandVersion("python", ["--version"]),
    },
    steps,
    console: {
      total: consoleRecords.length,
      errors: consoleRecords.filter((entry) => entry.type === "error").length,
    },
    network: {
      total: networkRecords.length,
      failed: networkRecords.filter((entry) => entry.status === null).length,
      http_4xx: networkRecords.filter((entry) => (entry.status ?? 0) >= 400 && (entry.status ?? 0) < 500).length,
      http_5xx: networkRecords.filter((entry) => (entry.status ?? 0) >= 500).length,
    },
    unexpected_errors: unexpected,
    expected_transition_events: expectedTransitions,
    sql: { files: sqlFiles, error: sqlError },
    ...extra,
  };
  return writeJsonArtifact("summary.json", summary);
}
