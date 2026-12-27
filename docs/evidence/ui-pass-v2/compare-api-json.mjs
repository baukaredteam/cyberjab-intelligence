import fs from "node:fs";
import path from "node:path";

/** Compare normalized api-json captures (candidate vs a6a8765 base; m11/m12 also vs 72c513f). */
const repo = process.cwd();
const tr = path.join(repo, "test-results");
const tmp = "C:/Users/b.tole/AppData/Local/Temp/2/opencode";
const baseR2 = path.join(tmp, "ui-redesign-verify-r2-evidence");
const baseRedesign = path.join(tmp, "ui-redesign-verify-evidence");

const UUID = /[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/g;
const HEX32 = /\b[0-9a-fA-F]{32,}\b/g;
const ISO_TS = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?/g;
const HTTP_DATE = /\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4} \d{2}:\d{2}:\d{2} GMT\b/g;
const DROP = new Set(["date", "x-request-id", "content-length"]);
const normString = (s) =>
  s
    .replace(ISO_TS, "<TS>")
    .replace(HTTP_DATE, "<HTTP_DATE>")
    .replace(UUID, "<UUID>")
    .replace(HEX32, "<HEX>")
    .replace(/Runtime notification \d+/g, "Runtime notification <TAG>")
    .replace(/notification body [0-9a-f]{8}/g, "notification body <HEX8>")
    .replace(/\(обновлено [0-9a-f]{8}\)/g, "(обновлено <HEX8>)");
function norm(v, key = "") {
  if (typeof v === "string") return normString(v);
  if (Array.isArray(v)) return v.map((x) => norm(x));
  if (v && typeof v === "object") {
    const out = {};
    for (const k of Object.keys(v).sort()) {
      if (key === "headers" && DROP.has(k.toLowerCase())) continue;
      out[k] = norm(v[k], k);
    }
    return out;
  }
  return v;
}
function firstDiff(a, b, at = "$") {
  if (JSON.stringify(a) === JSON.stringify(b)) return null;
  if (typeof a !== typeof b || a === null || b === null) return `${at}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`;
  if (Array.isArray(a) !== Array.isArray(b)) return `${at}: array/object mismatch`;
  if (Array.isArray(a)) {
    if (a.length !== b.length) return `${at}.length: ${a.length} != ${b.length}`;
    for (let i = 0; i < a.length; i++) {
      const d = firstDiff(a[i], b[i], `${at}[${i}]`);
      if (d) return d;
    }
    return null;
  }
  if (typeof a === "object") {
    const ka = Object.keys(a);
    const kb = Object.keys(b);
    if (ka.join("|") !== kb.join("|")) return `${at} keys: [${ka}] != [${kb}]`;
    for (const k of ka) {
      const d = firstDiff(a[k], b[k], `${at}.${k}`);
      if (d) return d;
    }
    return null;
  }
  return `${at}: ${JSON.stringify(a)} != ${JSON.stringify(b)}`;
}
function readJson(f) {
  return JSON.parse(fs.readFileSync(f, "utf8"));
}
function latestArtifact(marker) {
  const dirs = fs.readdirSync(tr).map((name) => path.join(tr, name)).filter((d) => fs.statSync(d).isDirectory());
  const hits = dirs.filter((d) => fs.existsSync(path.join(d, "api-json", marker)));
  hits.sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs);
  return hits[0] ?? null;
}
function compareDirs(baseDir, candDir) {
  const bf = fs.readdirSync(baseDir).filter((f) => f.endsWith(".json")).sort();
  const cf = fs.readdirSync(candDir).filter((f) => f.endsWith(".json")).sort();
  const files = [];
  let identical = 0;
  let orderOnly = 0;
  for (const f of [...new Set([...bf, ...cf])].sort()) {
    if (!bf.includes(f) || !cf.includes(f)) {
      files.push({ file: f, identical: false, diff: `missing on ${!bf.includes(f) ? "base" : "candidate"}` });
      continue;
    }
    const a = norm(readJson(path.join(baseDir, f)));
    const b = norm(readJson(path.join(candDir, f)));
    const d = firstDiff(a, b);
    if (d === null) {
      identical += 1;
      files.push({ file: f, identical: true });
      continue;
    }
    // Order-only check: canonicalize arrays by sorting their JSON, and multi-line
    // strings by sorting their lines (e.g. HUNT_REPORT_DRAFT ACCEPTED/REJECTED rows
    // come from a random-UUID tie order in the seeded fixtures). Only used for the
    // secondary orderOnly classification; the primary equality above stays exact.
    const sortDeep = (v) =>
      Array.isArray(v)
        ? v.map(sortDeep).sort((x, y) => JSON.stringify(x).localeCompare(JSON.stringify(y)))
        : v && typeof v === "object"
          ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, sortDeep(v[k])]))
          : typeof v === "string"
            ? v.split("\n").sort().join("\n")
            : v;
    const od = firstDiff(sortDeep(a), sortDeep(b));
    if (od === null) orderOnly += 1;
    files.push({ file: f, identical: false, orderOnly: od === null, diff: d });
  }
  const nonIdentical = files.filter((x) => !x.identical);
  return {
    baseFiles: bf.length,
    candFiles: cf.length,
    identical,
    orderOnly,
    different: nonIdentical.filter((x) => !x.orderOnly),
    orderOnlyFiles: nonIdentical.filter((x) => x.orderOnly).map((x) => ({ file: x.file, diff: x.diff })),
  };
}

const SPECS = [
  { name: "m1-runtime", marker: "analysis-history-final.json", base: "r2-art-m1-runtime" },
  { name: "m10-hunt-ui", marker: "m10-customers.json", base: "r2-art-m10-hunt-ui" },
  { name: "m10-demo", marker: "m10-08-customers.json", base: "r2-art-m10-demo" },
  { name: "m11-runtime.probe", marker: "m11-09-customers.json", base: "r2-art-m11-runtime.probe" },
  { name: "m11-demo", marker: "m11-08-customers.json", base: "r2-art-m11-demo", base72: "base-art-m11-demo" },
  { name: "m12-copilot", marker: "m12-customers.json", base: "r2-art-m12-copilot", base72: "base-art-m12-copilot" },
  { name: "m13-cti-loop", marker: "m13-customers.json", base: "r2-art-m13-cti-loop" },
];

const report = { candidate: path.join(repo, "test-results", "<latest per spec>"), specs: {} };
for (const spec of SPECS) {
  const candDir = latestArtifact(spec.marker);
  if (!candDir) {
    report.specs[spec.name] = { error: `no candidate artifact with ${spec.marker}` };
    continue;
  }
  const entry = { candidate: path.relative(repo, candDir).replaceAll("\\", "/") };
  entry.vsA6a8765 = compareDirs(path.join(baseR2, spec.base, "api-json"), path.join(candDir, "api-json"));
  if (spec.base72) {
    entry.vs72c513f = compareDirs(path.join(baseRedesign, spec.base72, "api-json"), path.join(candDir, "api-json"));
  }
  report.specs[spec.name] = entry;
}
fs.writeFileSync(path.join(repo, "docs/evidence/ui-pass-v2/api-json-compare.json"), JSON.stringify(report, null, 2));

for (const [name, entry] of Object.entries(report.specs)) {
  if (entry.error) {
    console.log(`${name}: ERROR ${entry.error}`);
    continue;
  }
  for (const key of ["vsA6a8765", "vs72c513f"]) {
    const c = entry[key];
    if (!c) continue;
    console.log(`${name} ${key}: base=${c.baseFiles} cand=${c.candFiles} identical=${c.identical} orderOnly=${c.orderOnly} different=${c.different.length}`);
    for (const d of c.different) console.log(`   - ${d.file}: ${d.diff}`);
    for (const d of c.orderOnlyFiles ?? []) console.log(`   ~ ${d.file}: order-only (same elements; array/line order differs) e.g. ${d.diff}`);
  }
}
