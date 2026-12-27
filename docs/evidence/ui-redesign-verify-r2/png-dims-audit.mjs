import fs from "node:fs";
import path from "node:path";
const wt = process.argv[2], extra = process.argv[3];
function dims(file){ const buf=fs.readFileSync(file); if(buf.length<24||buf.toString("ascii",1,4)!=="PNG") return null; return {w:buf.readUInt32BE(16),h:buf.readUInt32BE(20),bytes:buf.length}; }
const rows=[]; let bad=0;
function expFor(name){ if(/-360\.png$/.test(name)) return [360,800]; if(/-1440\.png$/.test(name)) return [1440,900]; return null; }
function check(rel,label){ const d=dims(path.join(wt,rel)); const exp=expFor(path.basename(rel)); const ok=d&&(!exp||(d.w===exp[0]&&d.h===exp[1])); if(!ok) bad++; rows.push({rel:label??rel,w:d?.w,h:d?.h,bytes:d?.bytes,exp:exp?exp.join("x"):"-",ok}); }
for (const dir of ["docs/evidence/ui-redesign/before","docs/evidence/ui-redesign/after","docs/evidence/ui-pass"]) { const full=path.join(wt,dir); for(const f of fs.readdirSync(full).filter(f=>f.endsWith(".png")).sort()){ if(dir.endsWith("ui-pass")&&!f.startsWith("after-")) continue; check(path.join(dir,f).replaceAll("\\","/")); } }
const shots=path.join(extra,"r2-art-independent","screenshots");
for(const f of fs.readdirSync(shots).filter(f=>f.endsWith(".png")).sort()){ const d=dims(path.join(shots,f)); const exp=expFor(f); const ok=d&&(!exp||(d.w===exp[0]&&d.h===exp[1])); if(!ok) bad++; rows.push({rel:`verify-r2-screenshots/${f}`,w:d?.w,h:d?.h,bytes:d?.bytes,exp:exp?exp.join("x"):"-",ok}); }
console.log(rows.map(r=>`${r.ok?"OK ":"BAD"} ${r.rel} ${r.w}x${r.h} exp=${r.exp} ${r.bytes}B`).join("\n"));
console.log(`TOTAL=${rows.length} BAD=${bad}`);
fs.writeFileSync(path.join(extra,"screenshot-dimensions.json"),JSON.stringify({total:rows.length,bad,rows},null,2));
