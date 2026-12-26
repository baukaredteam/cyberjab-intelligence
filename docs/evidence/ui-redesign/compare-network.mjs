import fs from "node:fs";
import path from "node:path";

const root = process.argv[2];
const d = root;
const uuid = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;
const hex32 = /[0-9a-f]{32,}/gi;
const ts = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?/g;
const rfc = /\w{3}, \d{2} \w{3} \d{4} \d{2}:\d{2}:\d{2} GMT/g;
function normText(s) {
  return s.replace(rfc, "{ts}").replace(uuid, "{uuid}").replace(hex32, "{hex}").replace(ts, "{ts}");
}
function normValue(v) {
  if (typeof v === "string") return normText(v);
  if (Array.isArray(v)) return v.map(normValue);
  if (v && typeof v === "object") {
    const out = {};
    for (const k of Object.keys(v).sort()) {
      if (k === "date" || k === "x-request-id" || k === "content-length") continue;
      out[k] = normValue(v[k]);
    }
    return out;
  }
  return v;
}

const m12Base = JSON.parse(fs.readFileSync(path.join(d, "before-m12/m12-ui/network.json"), "utf8"));
const m12Cand = JSON.parse(fs.readFileSync(path.join(d, "final-m12-copilot/m12-ui/network.json"), "utf8"));
const normPaths = (arr) => arr.map((p) => normText(p)).sort();
const m12Equal = JSON.stringify({ ...m12Base, copilotPaths: normPaths(m12Base.copilotPaths) }) === JSON.stringify({ ...m12Cand, copilotPaths: normPaths(m12Cand.copilotPaths) });
console.log("== m12 network.json ==");
console.log("base:", JSON.stringify({ ...m12Base, copilotPaths: normPaths(m12Base.copilotPaths) }));
console.log("cand:", JSON.stringify({ ...m12Cand, copilotPaths: normPaths(m12Cand.copilotPaths) }));
console.log("m12 network equal:", m12Equal);

function parseNet(file) {
  const lines = fs.readFileSync(file, "utf8").split(/\r?\n/).filter(Boolean);
  const calls = [];
  for (const line of lines) {
    const parts = line.split("\t");
    if (parts.length < 4) continue;
    const [, method, status, url] = parts;
    let u;
    try { u = new URL(url); } catch { continue; }
    calls.push(`${method} ${status} ${normText(u.pathname + u.search)}`);
  }
  return calls;
}
const m11Base = parseNet(path.join(d, "before-m11/network.log"));
const m11Cand = parseNet(path.join(d, "final-m11-demo/network.log"));
console.log("\n== m11-demo network.log ==");
console.log("base calls:", m11Base.length, "cand calls:", m11Cand.length);
console.log("sequence equal:", JSON.stringify(m11Base) === JSON.stringify(m11Cand));
const count = (arr) => { const m = new Map(); for (const x of arr) m.set(x, (m.get(x) ?? 0) + 1); return m; };
const cb = count(m11Base), cc = count(m11Cand);
const keys = [...new Set([...cb.keys(), ...cc.keys()])].sort();
const diffs = keys.filter((k) => (cb.get(k) ?? 0) !== (cc.get(k) ?? 0)).map((k) => `${k}: base=${cb.get(k) ?? 0} cand=${cc.get(k) ?? 0}`);
console.log("multiset diffs:", diffs.length ? diffs : "none");
const extBase = m11Base.filter((l) => !l.includes("127.0.0.1:5173/api/"));
const extCand = m11Cand.filter((l) => !l.includes("127.0.0.1:5173/api/"));
console.log("non-/api requests: base=", extBase.length, "cand=", extCand.length);

function compareDir(label, dirA, dirB) {
  const fa = fs.readdirSync(dirA).sort();
  const fb = fs.readdirSync(dirB).sort();
  console.log(`\n== api-json ${label} ==`);
  console.log("files base:", fa.length, "cand:", fb.length, "onlyBase:", fa.filter((f) => !fb.includes(f)), "onlyCand:", fb.filter((f) => !fa.includes(f)));
  let same = 0;
  for (const f of fa.filter((f) => fb.includes(f))) {
    const rawA = fs.readFileSync(path.join(dirA, f), "utf8");
    const rawB = fs.readFileSync(path.join(dirB, f), "utf8");
    let a, b;
    try { a = JSON.stringify(normValue(JSON.parse(rawA))); } catch { a = normText(rawA); }
    try { b = JSON.stringify(normValue(JSON.parse(rawB))); } catch { b = normText(rawB); }
    if (a === b) same += 1;
    console.log(`${a === b ? "SAME" : "DIFF"} ${f} (base ${rawA.length}B / cand ${rawB.length}B)`);
    if (a !== b) {
      console.log("  base:", a.slice(0, 300));
      console.log("  cand:", b.slice(0, 300));
    }
  }
  console.log(`=> ${same}/${fa.length} identical`);
}
compareDir("m12", path.join(d, "before-m12/api-json"), path.join(d, "final-m12-copilot/api-json"));
compareDir("m11", path.join(d, "before-m11/api-json"), path.join(d, "final-m11-demo/api-json"));
