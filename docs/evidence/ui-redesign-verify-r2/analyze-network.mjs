import fs from "node:fs";
const base = fs.readFileSync(process.argv[2], "utf8").split(/\r?\n/).filter(Boolean);
const cand = fs.readFileSync(process.argv[3], "utf8").split(/\r?\n/).filter(Boolean);
function summarize(lines) {
  const rows = lines.map((l) => l.split("\t")).map((p) => ({ t: p[0], method: p[1], status: p[2], url: p[3] })).filter((r) => r.url);
  const byKey = new Map();
  for (const r of rows) {
    const k = `${r.method} ${r.status} ${r.url.replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g, "<UUID>")}`;
    byKey.set(k, (byKey.get(k) ?? 0) + 1);
  }
  return { rows, byKey };
}
const b = summarize(base), c = summarize(cand);
console.log("base total", b.rows.length, "cand total", c.rows.length);
console.log("counts by pattern (base vs cand):");
for (const k of [...new Set([...b.byKey.keys(), ...c.byKey.keys()])].sort()) {
  const nb = b.byKey.get(k) ?? 0, nc = c.byKey.get(k) ?? 0;
  console.log(`${nb === nc ? "  " : "**"} ${nb} vs ${nc}  ${k}`);
}
// show sequence of timeline requests with row index to see where they concentrate
const timeline = (s) => s.rows.map((r, i) => ({ i, ...r })).filter((r) => r.url.includes("/timeline"));
console.log("\nbase timeline indices:", timeline(b).map((r) => r.i).join(","));
console.log("cand timeline indices:", timeline(c).map((r) => r.i).join(","));
