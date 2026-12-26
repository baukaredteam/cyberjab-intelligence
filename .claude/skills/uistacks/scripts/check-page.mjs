#!/usr/bin/env node
// Checks a running page the way a careful reviewer would, and saves pictures of it.
//
//   node check-page.mjs http://localhost:3000/billing [--out ui-check] [--widths 1440,390] [--modes light,dark]
//
// It opens the page at each width in Light and Dark and reports: errors, sideways scroll, cut or tiny text, low
// contrast, controls without a name, controls too small to tap, broken images, and focus you can't see.
// Exit code 0 = nothing found, 1 = findings, 2 = it could not run.
// Needs Playwright in the project (npm i -D playwright) and Chrome, or Playwright's own browser.
// Part of the UI Stacks skill (https://uistacks.dev/docs/skills). MIT.
import { mkdirSync } from "node:fs";
import { createRequire } from "node:module";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const args = process.argv.slice(2);
const option = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
};
const url = args.find((a, i) => !a.startsWith("--") && !args[i - 1]?.startsWith("--"));
if (!url || !/^https?:\/\//.test(url)) {
  console.error("Usage: node check-page.mjs <url> [--out ui-check] [--widths 1440,390] [--modes light,dark]");
  process.exit(2);
}
const out = resolve(option("out", "ui-check"));
const widths = option("widths", "1440,390").split(",").map(Number).filter((w) => w >= 200 && w <= 4000);
const modes = option("modes", "light,dark").split(",").filter((m) => m === "light" || m === "dark");

async function loadChromium() {
  // Playwright comes from the project the check runs in, not from this file's folder.
  const from = createRequire(pathToFileURL(join(process.cwd(), "package.json")));
  for (const name of ["playwright", "@playwright/test", "playwright-core"]) {
    try {
      const mod = await import(pathToFileURL(from.resolve(name)).href);
      const chromium = mod.chromium ?? mod.default?.chromium;
      if (chromium) return chromium;
    } catch {
      // Not installed under this name.
    }
  }
  console.error("Playwright isn't installed in this project. Ask first, then run:\n  npm i -D playwright");
  process.exit(2);
}

/** Runs in the page. Returns [kind, what] pairs. */
function inspect() {
  const found = [];
  const say = (e) => {
    const name = (e.getAttribute("aria-label") || e.innerText || e.getAttribute("placeholder") || "").trim().replace(/\s+/g, " ").slice(0, 40);
    const cls = typeof e.className === "string" ? e.className.trim().split(/\s+/).slice(0, 3).join(".") : "";
    return `${name ? `"${name}" ` : ""}<${e.tagName.toLowerCase()}${e.id ? `#${e.id}` : cls ? `.${cls}` : ""}>`;
  };
  const visible = (e) => {
    const r = e.getBoundingClientRect();
    return r.width > 1 && r.height > 1 && e.checkVisibility({ opacityProperty: true, visibilityProperty: true });
  };
  const all = [...document.body.querySelectorAll("*")].filter((e) => !e.closest("[aria-hidden=true],[inert],.sr-only,nextjs-portal") && visible(e));

  const root = document.scrollingElement;
  if (root.scrollWidth > innerWidth + 1) {
    const clipped = (e) => {
      for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) if (getComputedStyle(p).overflowX !== "visible") return true;
      return false;
    };
    const wide = all.filter((e) => e.getBoundingClientRect().right > innerWidth + 1 && !clipped(e));
    found.push(["The page scrolls sideways", wide.length ? say(wide[wide.length - 1]) : `${root.scrollWidth} px wide`]);
  }

  // Colours through a 1 px canvas, so oklch() and color-mix() measure the same as rgb().
  const pen = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d", { willReadFrequently: true });
  const rgba = (c) => {
    pen.clearRect(0, 0, 1, 1);
    pen.fillStyle = c;
    pen.fillRect(0, 0, 1, 1);
    const d = pen.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255];
  };
  const over = (top, under) => [0, 1, 2].map((i) => top[i] * top[3] + under[i] * (1 - top[3])).concat(1);
  const light = (c) => {
    const f = (v) => ((v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const behind = (e) => {
    const layers = [];
    for (let p = e; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.backgroundImage !== "none") return null; // a picture or gradient: can't be measured from styles
      const c = rgba(s.backgroundColor);
      if (c[3] > 0) layers.push(c);
      if (c[3] > 0.99) break;
    }
    return layers.reverse().reduce((under, top) => over(top, under), [255, 255, 255, 1]);
  };

  let characters = 0;
  for (const e of all) {
    const own = [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data.trim()).join(" ").trim();
    if (!own || e.closest("svg")) continue;
    characters += own.length;
    const s = getComputedStyle(e);
    const size = parseFloat(s.fontSize);
    const off = e.closest("[disabled],[aria-disabled=true]");
    if (size < 12) found.push(["Text smaller than 12 px", `${say(e)} ${size} px`]);
    const clips = s.overflowX !== "visible" || s.overflowY !== "visible";
    const clamped = s.webkitLineClamp !== "none" && e.scrollHeight > e.clientHeight + 2;
    if (clips && ((s.textOverflow === "ellipsis" && e.scrollWidth > e.clientWidth + 1) || clamped)) found.push(["Text is cut off", say(e)]);
    if (off) continue;
    const back = behind(e);
    const ink = rgba(s.color);
    if (!back || ink[3] < 0.05) continue;
    const [a, b] = [light(over(ink, back)), light(back)];
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const large = size >= 24 || (size >= 18.66 && Number(s.fontWeight) >= 700);
    if (ratio < (large ? 3 : 4.5)) found.push(["Low contrast", `${say(e)} ${ratio.toFixed(1)} to 1, needs ${large ? 3 : 4.5}`]);
  }
  if (characters < 40) found.push(["Almost nothing on the page", `${characters} characters of text`]);

  for (const e of document.querySelectorAll("button,a[href],input:not([type=hidden]),select,textarea,[role=button],[role=switch],[role=checkbox],[role=tab]")) {
    if (!visible(e) || e.closest("[aria-hidden=true],[inert],nextjs-portal")) continue;
    const byId = (e.getAttribute("aria-labelledby") || "").split(/\s+/).map((id) => id && document.getElementById(id)?.textContent).join("");
    const alt = [...e.querySelectorAll("img[alt],svg title")].map((x) => x.getAttribute("alt") || x.textContent).join("");
    const label = [...(e.labels ?? [])].map((l) => l.textContent).join("");
    const button = e.tagName === "INPUT" && /^(submit|button|reset)$/.test(e.type) ? e.value : "";
    if (!`${e.getAttribute("aria-label") || ""}${byId}${label}${alt}${button}${e.title || ""}${/INPUT|SELECT|TEXTAREA/.test(e.tagName) ? "" : e.textContent}`.trim()) found.push(["Control without a name", say(e)]);
    const r = e.getBoundingClientRect();
    const inText = e.tagName === "A" && getComputedStyle(e).display === "inline";
    if (!inText && !e.disabled && !(e.labels?.length) && (r.width < 24 || r.height < 24)) found.push(["Too small to tap (under 24 px)", `${say(e)} ${Math.round(r.width)} by ${Math.round(r.height)}`]);
  }
  for (const e of document.images) if (e.complete && !e.naturalWidth && visible(e)) found.push(["Broken image", e.getAttribute("src")?.slice(0, 80) ?? ""]);
  return found;
}

/** Presses Tab through the page and returns the stops where nothing on screen shows the focus. */
async function focusCheck(page) {
  const missing = [];
  const seen = new Set();
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press("Tab");
    const stop = await page.evaluate(() => {
      const e = document.activeElement;
      if (!e || e === document.body || e.closest("nextjs-portal")) return null;
      // The element, its nearest parents and its children: a ring is often drawn on a wrapper or on the inner part.
      const near = [e, e.parentElement, e.parentElement?.parentElement, ...[...e.querySelectorAll("*")].slice(0, 12)].filter(Boolean);
      const look = () =>
        near
          .flatMap((x) => [getComputedStyle(x), getComputedStyle(x, "::before"), getComputedStyle(x, "::after")])
          .map((s) => [s.outlineStyle === "none" ? "" : `${s.outlineWidth}${s.outlineColor}${s.outlineStyle}`, s.boxShadow, s.borderColor, s.backgroundColor, s.textDecorationLine, s.opacity].join())
          .join("|");
      window.__stops ??= new Map();
      const id = window.__stops.get(e) ?? window.__stops.size;
      window.__stops.set(e, id);
      const still = document.createElement("style");
      still.textContent = "*,*::before,*::after{transition:none!important}";
      document.head.append(still);
      const focused = look();
      e.blur();
      const rest = look();
      e.focus({ preventScroll: true, focusVisible: true });
      still.remove();
      const typing = /^(INPUT|TEXTAREA)$/.test(e.tagName) && !/^(checkbox|radio|range|button|submit)$/.test(e.type);
      return { id, shows: focused !== rest || typing, name: (e.getAttribute("aria-label") || e.innerText || e.tagName).trim().replace(/\s+/g, " ").slice(0, 40) };
    });
    if (!stop || seen.has(stop.id)) break;
    seen.add(stop.id);
    if (!stop.shows) missing.push(`"${stop.name}"`);
  }
  return missing;
}

const chromium = await loadChromium();
// Playwright's own browser, or the Chrome that is already on this computer.
const browser = await chromium
  .launch()
  .catch(() => chromium.launch({ channel: "chrome" }))
  .catch(() => {
    console.error("No browser to open the page with. Ask first, then run:\n  npx playwright install chromium");
    process.exit(2);
  });
mkdirSync(out, { recursive: true });
const findings = new Map(); // "kind\nwhat" -> the views it shows in
const add = (kind, what, view) => findings.set(`${kind}\n${what}`, (findings.get(`${kind}\n${what}`) ?? new Set()).add(view));

try {
  await Promise.all(
    widths.flatMap((width) =>
      modes.map(async (mode) => {
        const view = `${width} ${mode}`;
        const phone = width < 600;
        const context = await browser.newContext({ viewport: { width, height: phone ? 844 : 900 }, colorScheme: mode, reducedMotion: "reduce", hasTouch: phone, isMobile: phone });
        const page = await context.newPage();
        page.on("pageerror", (e) => add("Error", e.message.split("\n")[0].slice(0, 160), view));
        page.on("console", (m) => m.type() === "error" && add("Error in the console", m.text().split("\n")[0].slice(0, 160), view));
        const response = await page.goto(url, { waitUntil: "load", timeout: 60000 });
        if (response && response.status() >= 400) add("The page didn't load", `status ${response.status()}`, view);
        // UI Stacks and most Tailwind apps switch on a .dark class; apps that follow the system already have it right.
        await page.evaluate((dark) => document.documentElement.classList.toggle("dark", dark), mode === "dark");
        await page.waitForTimeout(1200);
        for (const [kind, what] of await page.evaluate(inspect)) add(kind, what, view);
        await page.screenshot({ path: join(out, `${width}-${mode}.png`), fullPage: true });
        if (!phone) for (const name of await focusCheck(page)) add("Focus you can't see", name, view);
        await context.close();
      }),
    ),
  );
} catch (error) {
  console.error(`Couldn't open ${url}: ${error.message.split("\n")[0]}`);
  await browser.close();
  process.exit(2);
}
await browser.close();

const groups = new Map();
for (const [key, views] of findings) {
  const [kind, what] = key.split("\n");
  groups.set(kind, [...(groups.get(kind) ?? []), `${what}  [${[...views].sort().join(", ")}]`]);
}
console.log(groups.size ? `Findings on ${url}` : `Nothing found on ${url} (${widths.join(" and ")} px, ${modes.join(" and ")})`);
for (const [kind, list] of groups) {
  console.log(`\n${kind} (${list.length})`);
  for (const line of list.slice(0, 8)) console.log(`  ${line}`);
  if (list.length > 8) console.log(`  and ${list.length - 8} more`);
}
console.log(`\nPictures: ${out}`);
process.exit(groups.size ? 1 : 0);
