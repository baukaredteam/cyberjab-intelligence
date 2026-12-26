import fs from "node:fs";
import path from "node:path";

const ev = process.argv[2];
const UUID = /[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/g;
const HEX32 = /\b[0-9a-fA-F]{32,}\b/g;
const ISO_TS = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})/g;
const HTTP_DATE = /\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{4} \d{2}:\d{2}:\d{2} GMT\b/g;
const DROP_HEADERS = new Set(["date", "x-request-id", "content-length"]);

function normString(s) {
  return s
    .replace(ISO_TS, "<TS>")
    .replace(HTTP_DATE, "<HTTP_DATE>")
    .replace(UUID, "<UUID>")
    .replace(HEX32, "<HEX>");
}

function norm(value, key = "") {
  if (Array.isArray(value)) return value.map((v) => norm(v));
  if (value && typeof value === "object") {
    const out = {};
    for (const k of Object.keys(value).sort()) {
      if (key === "headers" && DROP_HEADERS.has(k.toLowerCase())) continue;
      out[k] = norm(value[k], k);
    }
    return out;
  }
  if (typeof value === "string") return normString(value);
  return value;
}

function firstDiff(a, b, at = "$") {
  if (a === b) return null;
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

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, "utf8"));
}

const report = { generatedAt: new Date().toISOString(), m12: {}, m11: {} };

// ---------- m12 network ----------
const m12BaseNet = readJson(path.join(ev, "base-art-m12-copilot-r2", "m12-ui", "network.json"));
const m12CandNet = readJson(path.join(ev, "art-m12-copilot", "m12-ui", "network.json"));
{
  const nb = JSON.parse(normString(JSON.stringify(m12BaseNet)));
  const nc = JSON.parse(normString(JSON.stringify(m12CandNet)));
  report.m12.network = {
    identicalNormalized: firstDiff(nb, nc) === null,
    diff: firstDiff(nb, nc),
    baseApiRequestCount: m12BaseNet.apiRequestCount,
    candApiRequestCount: m12CandNet.apiRequestCount,
    baseCopilotPaths: m12BaseNet.copilotPaths.length,
    candCopilotPaths: m12CandNet.copilotPaths.length,
    baseExternal: m12BaseNet.externalRequests.length,
    candExternal: m12CandNet.externalRequests.length,
  };
}

// ---------- m12 api-json ----------
const m12BaseDir = path.join(ev, "base-art-m12-copilot-r2", "api-json");
const m12CandDir = path.join(ev, "art-m12-copilot", "api-json");
{
  const bf = fs.readdirSync(m12BaseDir).filter((f) => f.endsWith(".json")).sort();
  const cf = fs.readdirSync(m12CandDir).filter((f) => f.endsWith(".json")).sort();
  const results = [];
  const all = [...new Set([...bf, ...cf])].sort();
  for (const f of all) {
    if (!bf.includes(f) || !cf.includes(f)) {
      results.push({ file: f, identical: false, diff: `missing on ${!bf.includes(f) ? "base" : "candidate"}` });
      continue;
    }
    const a = norm(readJson(path.join(m12BaseDir, f)));
    const b = norm(readJson(path.join(m12CandDir, f)));
    const d = firstDiff(a, b);
    results.push({ file: f, identical: d === null, diff: d });
  }
  report.m12.apiJson = {
    baseFiles: bf.length,
    candFiles: cf.length,
    identical: results.filter((r) => r.identical).length,
    different: results.filter((r) => !r.identical),
    files: results,
  };
}

// ---------- m11 network.log ----------
function parseNetworkLog(file) {
  const lines = fs.readFileSync(file, "utf8").split(/\r?\n/).filter((l) => l.trim().length > 0);
  const entries = [];
  for (const line of lines) {
    const parts = line.split("\t");
    if (parts.length >= 4 && /^\d{4}-\d{2}-\d{2}T/.test(parts[0])) {
      const url = normString(parts[3]);
      entries.push({ method: parts[1], status: parts[2], url, rawUrl: parts[3] });
    } else {
      entries.push({ raw: normString(line) });
    }
  }
  return entries;
}
function multisetKey(e) {
  return e.raw ?? `${e.method} ${e.status} ${e.url}`;
}
{
  const b = parseNetworkLog(path.join(ev, "base-art-m11-demo", "network.log"));
  const c = parseNetworkLog(path.join(ev, "art-m11-demo", "network.log"));
  const count = (arr) => {
    const m = new Map();
    for (const e of arr) m.set(multisetKey(e), (m.get(multisetKey(e)) ?? 0) + 1);
    return m;
  };
  const mb = count(b);
  const mc = count(c);
  const keys = [...new Set([...mb.keys(), ...mc.keys()])].sort();
  const onlyBase = [];
  const onlyCand = [];
  for (const k of keys) {
    const nb = mb.get(k) ?? 0;
    const nc = mc.get(k) ?? 0;
    if (nb !== nc) {
      if (nb > nc) onlyBase.push({ key: k, base: nb, cand: nc });
      else onlyCand.push({ key: k, base: nb, cand: nc });
    }
  }
  const external = (arr) => arr.filter((e) => e.raw === undefined && !e.rawUrl.startsWith("http://127.0.0.1:5173/"));
  const nonApi = (arr) => arr.filter((e) => e.raw === undefined && !e.rawUrl.includes("/api/"));
  report.m11.networkLog = {
    baseCalls: b.length,
    candCalls: c.length,
    multisetIdentical: onlyBase.length === 0 && onlyCand.length === 0,
    onlyBase,
    onlyCand,
    baseStatusCounts: Object.fromEntries([...mb.entries()].filter(([k]) => k.split(" ")[1]).reduce((acc, [k]) => {
      const st = k.split(" ")[1];
      acc.set(st, (acc.get(st) ?? 0) + 1);
      return acc;
    }, new Map()).entries()),
    candStatusCounts: Object.fromEntries([...mc.entries()].filter(([k]) => k.split(" ")[1]).reduce((acc, [k]) => {
      const st = k.split(" ")[1];
      acc.set(st, (acc.get(st) ?? 0) + 1);
      return acc;
    }, new Map()).entries()),
    externalBase: external(b).map(multisetKey),
    externalCand: external(c).map(multisetKey),
    nonApiBase: nonApi(b).map(multisetKey),
    nonApiCand: nonApi(c).map(multisetKey),
    distinctBase: mb.size,
    distinctCand: mc.size,
  };
}

// ---------- m11 api-json ----------
const m11BaseDir = path.join(ev, "base-art-m11-demo", "api-json");
const m11CandDir = path.join(ev, "art-m11-demo", "api-json");
{
  const bf = fs.readdirSync(m11BaseDir).filter((f) => f.endsWith(".json")).sort();
  const cf = fs.readdirSync(m11CandDir).filter((f) => f.endsWith(".json")).sort();
  const all = [...new Set([...bf, ...cf])].sort();
  const results = [];
  for (const f of all) {
    const a = norm(readJson(path.join(m11BaseDir, f)));
    const b = norm(readJson(path.join(m11CandDir, f)));
    const d = firstDiff(a, b);
    const rec = { file: f, identical: d === null, diff: d };
    if (d !== null) {
      // check order-only difference by sorting arrays recursively where possible
      rec.baseSize = fs.statSync(path.join(m11BaseDir, f)).size;
      rec.candSize = fs.statSync(path.join(m11CandDir, f)).size;
    }
    results.push(rec);
  }
  report.m11.apiJson = {
    baseFiles: bf.length,
    candFiles: cf.length,
    identical: results.filter((r) => r.identical).length,
    different: results.filter((r) => !r.identical),
    files: results,
  };
}

fs.writeFileSync(path.join(ev, "compare-result.json"), JSON.stringify(report, null, 2));
console.log(JSON.stringify(report, null, 2));
