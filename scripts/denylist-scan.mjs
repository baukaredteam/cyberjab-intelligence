#!/usr/bin/env node
/**
 * Denylist scan for the M1 release gate (AC-15).
 *
 * Terms are private configuration: pass DENYLIST_TERMS (comma/newline separated),
 * DENYLIST_FILE (one term per line) or keep a gitignored .denylist-terms file at
 * the repository root. The scan never echoes the terms themselves.
 *
 * Usage:
 *   node scripts/denylist-scan.mjs [--require-all] [--out report.json] <target...>
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const skipDirectories = new Set([
  ".git",
  "node_modules",
  ".venv",
  "__pycache__",
  ".pytest_cache",
  ".mypy_cache",
  ".ruff_cache",
]);

function usage(message) {
  console.error(message);
  console.error(
    "usage: node scripts/denylist-scan.mjs [--require-all] [--out report.json] <target...>",
  );
  process.exit(2);
}

function parseArgs(argv) {
  const targets = [];
  let requireAll = false;
  let out = null;
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--require-all") {
      requireAll = true;
    } else if (arg === "--out") {
      out = argv[index + 1] ?? null;
      index += 1;
    } else if (arg === "--help" || arg === "-h") {
      usage("Denylist scan");
    } else {
      targets.push(arg);
    }
  }
  return { targets, requireAll, out };
}

function loadTerms() {
  const values = [];
  if (process.env.DENYLIST_TERMS) {
    values.push(...process.env.DENYLIST_TERMS.split(/[\n,]+/));
  }
  if (process.env.DENYLIST_FILE) {
    const file = path.resolve(process.env.DENYLIST_FILE);
    if (!fs.existsSync(file)) {
      usage(`DENYLIST_FILE does not exist: ${file}`);
    }
    values.push(...fs.readFileSync(file, "utf8").split(/\r?\n/));
  }
  const localFile = path.join(repoRoot, ".denylist-terms");
  if (values.length === 0 && fs.existsSync(localFile)) {
    values.push(...fs.readFileSync(localFile, "utf8").split(/\r?\n/));
  }
  const unique = [...new Set(values.map((term) => term.trim().toLowerCase()).filter(Boolean))];
  if (unique.length === 0) {
    usage(
      "No denylist configured. Set DENYLIST_TERMS, DENYLIST_FILE or create a gitignored .denylist-terms file.",
    );
  }
  return unique;
}

function walk(target) {
  const stats = fs.statSync(target);
  if (stats.isFile()) {
    return [target];
  }
  const files = [];
  for (const entry of fs.readdirSync(target, { withFileTypes: true })) {
    const full = path.join(target, entry.name);
    if (entry.isDirectory()) {
      if (!skipDirectories.has(entry.name)) {
        files.push(...walk(full));
      }
    } else if (entry.isFile()) {
      files.push(full);
    }
  }
  return files;
}

function isText(buffer) {
  const sample = buffer.subarray(0, Math.min(buffer.length, 8192));
  return !sample.includes(0);
}

const { targets, requireAll, out } = parseArgs(process.argv.slice(2));
if (targets.length === 0) {
  usage("At least one scan target is required.");
}
const terms = loadTerms();
const resolvedTargets = targets.map((target) => path.resolve(target));

const missing = resolvedTargets.filter((target) => !fs.existsSync(target));
if (missing.length > 0) {
  if (requireAll) {
    usage(`Missing required scan targets:\n${missing.join("\n")}`);
  }
  for (const target of missing) {
    console.error(`warning: target does not exist: ${target}`);
  }
}

const files = [];
for (const target of resolvedTargets) {
  if (fs.existsSync(target)) {
    files.push(...walk(target));
  }
}

const hits = [];
let filesScanned = 0;
for (const file of files) {
  let buffer;
  try {
    buffer = fs.readFileSync(file);
  } catch (cause) {
    console.error(`warning: cannot read ${file}: ${cause.message}`);
    continue;
  }
  if (!isText(buffer)) {
    continue;
  }
  filesScanned += 1;
  const text = buffer.toString("utf8").toLowerCase();
  terms.forEach((term, termIndex) => {
    let position = text.indexOf(term);
    let count = 0;
    while (position !== -1) {
      count += 1;
      position = text.indexOf(term, position + term.length);
    }
    if (count > 0) {
      hits.push({ file: path.relative(repoRoot, file) || file, term_index: termIndex, count });
    }
  });
}

const report = {
  generated_at: new Date().toISOString(),
  terms_loaded: terms.length,
  targets: resolvedTargets.map((target) => path.relative(repoRoot, target) || target),
  missing_targets: missing.map((target) => path.relative(repoRoot, target) || target),
  files_scanned: filesScanned,
  total_hits: hits.reduce((sum, hit) => sum + hit.count, 0),
  hits,
};
const serialized = `${JSON.stringify(report, null, 2)}\n`;
if (out) {
  fs.mkdirSync(path.dirname(path.resolve(out)), { recursive: true });
  fs.writeFileSync(path.resolve(out), serialized, "utf8");
}
process.stdout.write(serialized);

if (report.total_hits > 0) {
  console.error(
    `DENYLIST FAIL: ${report.total_hits} hit(s) across ${new Set(hits.map((hit) => hit.file)).size} file(s).`,
  );
  process.exit(1);
}
console.error(
  `DENYLIST PASS: 0 hits; ${terms.length} term(s) across ${filesScanned} text file(s).`,
);
