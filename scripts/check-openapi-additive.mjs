#!/usr/bin/env node
/**
 * Additive OpenAPI guard for the analyst contract (M15-07, OQ-02).
 *
 * The analyst contract is frozen: `contracts/analyst/openapi.json` may gain new
 * paths and new `components.schemas`, but every path and schema that already
 * existed at the golden ref must stay byte-for-byte identical. The golden is
 * read from git (`git show <base>:contracts/analyst/openapi.json`), so no
 * network, database or working-tree checkout of the base is required.
 *
 * Usage:
 *   node scripts/check-openapi-additive.mjs [--base <ref>]
 *
 * Exit 0 prints `OPENAPI ADDITIVE PASS`; any changed or removed existing path,
 * schema, securityScheme, parameter, response, requestBody or header is a
 * violation and exits 1 with a JSON report on stdout.
 */
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const currentPath = path.join(repoRoot, "contracts", "analyst", "openapi.json");

const IGNORED_TOP_LEVEL = new Set(["info", "openapi", "tags", "servers", "security"]);
const COMPONENT_BUCKETS = [
  "schemas",
  "securitySchemes",
  "parameters",
  "responses",
  "requestBodies",
  "headers",
];

function usage(message) {
  console.error(message);
  console.error("usage: node scripts/check-openapi-additive.mjs [--base <ref>]");
  process.exit(2);
}

function parseArgs(argv) {
  let base = "b659fe1";
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--base") {
      base = argv[index + 1] ?? base;
      index += 1;
    } else if (arg === "--help" || arg === "-h") {
      usage("OpenAPI additive check");
    } else {
      usage(`unknown argument: ${arg}`);
    }
  }
  return { base };
}

function deepEqual(left, right) {
  if (left === right) {
    return true;
  }
  if (Array.isArray(left) || Array.isArray(right)) {
    if (!Array.isArray(left) || !Array.isArray(right) || left.length !== right.length) {
      return false;
    }
    return left.every((item, index) => deepEqual(item, right[index]));
  }
  if (left && right && typeof left === "object" && typeof right === "object") {
    const leftKeys = Object.keys(left);
    const rightKeys = Object.keys(right);
    if (leftKeys.length !== rightKeys.length) {
      return false;
    }
    return leftKeys.every(
      (key) => Object.hasOwn(right, key) && deepEqual(left[key], right[key]),
    );
  }
  return false;
}

function readGolden(base) {
  let raw;
  try {
    raw = execFileSync("git", ["show", `${base}:contracts/analyst/openapi.json`], {
      cwd: repoRoot,
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
    });
  } catch (cause) {
    usage(`cannot read the golden contract at ${base}: ${cause.message}`);
  }
  return JSON.parse(raw);
}

function readCurrent() {
  if (!fs.existsSync(currentPath)) {
    usage(`current contract is missing: ${currentPath}`);
  }
  return JSON.parse(fs.readFileSync(currentPath, "utf8"));
}

const { base } = parseArgs(process.argv.slice(2));
const golden = readGolden(base);
const current = readCurrent();

const violations = [];
const addedPaths = [];
const addedSchemas = [];

function compareBucket(kind, goldenBucket, currentBucket) {
  const bucket = goldenBucket ?? {};
  const target = currentBucket ?? {};
  for (const key of Object.keys(bucket)) {
    if (!Object.hasOwn(target, key)) {
      violations.push({ kind, path: key, detail: "removed" });
    } else if (!deepEqual(target[key], bucket[key])) {
      violations.push({ kind, path: key, detail: "changed" });
    }
  }
}

compareBucket("path", golden.paths, current.paths);
for (const name of Object.keys(golden.components?.schemas ?? {})) {
  const target = current.components?.schemas ?? {};
  if (!Object.hasOwn(target, name)) {
    violations.push({ kind: "schema", path: name, detail: "removed" });
  } else if (!deepEqual(target[name], golden.components.schemas[name])) {
    violations.push({ kind: "schema", path: name, detail: "changed" });
  }
}
for (const bucketName of COMPONENT_BUCKETS.filter((name) => name !== "schemas")) {
  compareBucket(
    `components.${bucketName}`,
    golden.components?.[bucketName],
    current.components?.[bucketName],
  );
}

for (const key of Object.keys(current.paths ?? {})) {
  if (!Object.hasOwn(golden.paths ?? {}, key)) {
    addedPaths.push(key);
  }
}
for (const name of Object.keys(current.components?.schemas ?? {})) {
  if (!Object.hasOwn(golden.components?.schemas ?? {}, name)) {
    addedSchemas.push(name);
  }
}

const report = {
  base,
  existing_paths: Object.keys(golden.paths ?? {}).length,
  existing_schemas: Object.keys(golden.components?.schemas ?? {}).length,
  added_paths: addedPaths.sort(),
  added_schemas: addedSchemas.sort(),
  violations,
};
process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);

if (violations.length > 0) {
  console.error(
    `OPENAPI ADDITIVE FAIL: ${violations.length} existing element(s) changed or removed vs ${base}.`,
  );
  process.exit(1);
}
console.error(
  `OPENAPI ADDITIVE PASS: ${report.existing_paths} paths and ${report.existing_schemas} schemas unchanged vs ${base}; ` +
    `${addedPaths.length} path(s) and ${addedSchemas.length} schema(s) added.`,
);
