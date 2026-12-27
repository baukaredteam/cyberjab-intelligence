import fs from "node:fs";
import path from "node:path";
const ev = process.argv[2];
const UUID = /[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/g;
const HEX32 = /\b[0-9a-fA-F]{32,}\b/g;
const ISO_TS = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})/g;
function normStr(s){return s.replace(ISO_TS,"<TS>").replace(UUID,"<UUID>").replace(HEX32,"<HEX>");}
function norm(v){ if (Array.isArray(v)) return v.map(norm); if (v&&typeof v==="object"){const o={}; for(const k of Object.keys(v).sort()) o[k]=norm(v[k]); return o;} if(typeof v==="string") return normStr(v); return v;}
const read=(p)=>JSON.parse(fs.readFileSync(path.join(ev,p),"utf8")).response.body;
const base=read("base-art-m11-demo/api-json/m11-08-own-timeline.json");
const r1=read("art-m11-demo/api-json/m11-08-own-timeline.json");
const r2=read("m11-08-own-timeline-run2.json");
function brief(b){ const arts=b.artifacts.map(a=>a.artifactType); const types=Object.fromEntries(Object.entries(b.events.reduce((m,e)=>{m[e.eventType]=(m[e.eventType]??0)+1; return m;},{})).sort()); const gates=b.gateResults.map(g=>`${g.gate}:${g.outcome}`).sort(); return {arts,types,gates,status:b.run.status,stage:b.run.currentStage,budget:b.run.budgetSpent}; }
console.log("base artifacts order:", brief(base).arts.join(","));
console.log("run1 artifacts order:", brief(r1).arts.join(","));
console.log("run2 artifacts order:", brief(r2).arts.join(","));
console.log("events/gates/run identical base-run1:", JSON.stringify({...brief(base),arts:null})===JSON.stringify({...brief(r1),arts:null}));
console.log("events/gates/run identical base-run2:", JSON.stringify({...brief(base),arts:null})===JSON.stringify({...brief(r2),arts:null}));
function sortedArts(b){ return b.artifacts.map(a=>JSON.stringify(norm(a))).sort(); }
const sb=sortedArts(base), s1=sortedArts(r1), s2=sortedArts(r2);
for (const [name,s] of [["run1",s1],["run2",s2]]) {
  const diffs=[]; for(let i=0;i<sb.length;i++) if(sb[i]!==s[i]) diffs.push(i);
  console.log(`sorted artifacts base vs ${name}: diffs at indices [${diffs.join(",")}] of ${sb.length}`);
  for (const i of diffs) {
    const a=JSON.parse(sb[i]), b=JSON.parse(s[i]);
    for (const k of Object.keys(a)) if (JSON.stringify(a[k])!==JSON.stringify(b[k])) console.log(`   artifact[${a.artifactType===b.artifactType?i:"?"}] field ${k}: ${JSON.stringify(a[k]).slice(0,140)} != ${JSON.stringify(b[k]).slice(0,140)}`);
  }
}
