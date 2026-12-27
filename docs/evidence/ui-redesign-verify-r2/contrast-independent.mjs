import fs from "node:fs";
const css = fs.readFileSync(process.argv[2], "utf8");
function block(sel){ const s=css.indexOf(sel+" {"); const e=css.indexOf("}",s); const b=css.slice(s,e); const t={}; for(const m of b.matchAll(/(--[a-z0-9-]+):\s*([^;]+);/gi)) t[m[1]]=m[2].trim(); return t; }
const light=block(":root"), dark=block(':root[data-theme="dark"]');
function lum(hex){ const v=hex.replace("#",""); const c=[0,2,4].map(i=>parseInt(v.slice(i,i+2),16)/255).map(x=>x<=0.03928?x/12.92:Math.pow((x+0.055)/1.055,2.4)); return 0.2126*c[0]+0.7152*c[1]+0.0722*c[2]; }
function ratio(a,b){ const x=lum(a),y=lum(b); return (Math.max(x,y)+0.05)/(Math.min(x,y)+0.05); }
const surfaces=["--bg","--side","--panel","--card","--hover-bg","--accent-soft"];
const out={light:{},dark:{}};
for (const [name,t] of [["light",light],["dark",dark]]) {
  out[name].tokens={muted:t["--muted"],controlBorder:t["--control-border"],neutralDot:t["--status-neutral-dot"],bg:t["--bg"],panel:t["--panel"],hover:t["--hover-bg"],accentSoft:t["--accent-soft"],primaryBg:t["--primary-bg"],onAccent:t["--on-accent"]};
  out[name].mutedOn={}; for(const s of surfaces) out[name].mutedOn[s]=+ratio(t["--muted"],t[s]).toFixed(2);
  out[name].controlBorderOn={}; for(const s of surfaces) out[name].controlBorderOn[s]=+ratio(t["--control-border"],t[s]).toFixed(2);
  out[name].neutralDotOn={}; for(const s of surfaces) out[name].neutralDotOn[s]=+ratio(t["--status-neutral-dot"],t[s]).toFixed(2);
  out[name].primaryCta=+ratio(t["--on-accent"],t["--primary-bg"]).toFixed(2);
  out[name].accentMin=Math.min(...surfaces.map(s=>ratio(t["--accent"],t[s]))).toFixed(2);
  out[name].textMin=Math.min(...surfaces.map(s=>ratio(t["--text"],t[s]))).toFixed(2);
  const statusFg=["--status-wait-fg","--status-success-fg","--status-danger-fg","--status-info-fg","--status-neutral-fg"];
  out[name].statusFgMin=Math.min(...statusFg.flatMap(f=>surfaces.map(s=>ratio(t[f],t[s])))).toFixed(2);
  out[name].checks={mutedMinGE4_5:Math.min(...Object.values(out[name].mutedOn))>=4.5,controlBorderMinGE3:Math.min(...Object.values(out[name].controlBorderOn))>=3,neutralDotMinGE3:Math.min(...Object.values(out[name].neutralDotOn))>=3,primaryCtaGE4_5:out[name].primaryCta>=4.5,accentMinGE4_5:Number(out[name].accentMin)>=4.5,textMinGE4_5:Number(out[name].textMin)>=4.5,statusFgMinGE4_5:Number(out[name].statusFgMin)>=4.5};
}
fs.writeFileSync(process.argv[3], JSON.stringify(out,null,2));
console.log(JSON.stringify(out,null,2));
