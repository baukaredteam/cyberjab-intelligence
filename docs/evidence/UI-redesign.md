# UI-redesign — Monocode-inspired light pass (evidence manifest, REWORK)

- **Date:** 2026-12-26
- **Branch:** `ui-redesign` (base `ui-pass @ 72c513f`; spec `e73f577`), pushed to `origin/ui-redesign`
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign`
- **Scope:** presentation / IA only in `apps/analyst-web/src`, test/evidence updates in `apps/analyst-web/e2e` + `docs/evidence`. No changes in `backend/`, `contracts/`, `scripts/`, `fixtures/`, `db/`, migrations, seeds, `package.json`, `pnpm-lock.yaml`. No new npm dependencies, no external fonts/network calls, no new API requests.
- **Status:** REWORK closes Reviewer P2-1…P2-5 and P3-1 (`docs/evidence/ui-redesign-review` report on `origin/ui-redesign-review`). Unit/build/lint + 8 Playwright specs + denylist + API/JSON invariants are green below. Independent Reviewer/Verifier re-check of this rework, push to `main`/merge (requires separate written GO after screenshots), deploy/release are **not** done.

## Commits

| Stage | SHA | Subject |
|---|---|---|
| Theme / shell / status (round 1) | `c2ba52b` | feat(ui-redesign): light monochrome theme tokens, dark toggle and calm shell |
| Copilot (round 1) | `b2c043c` | feat(ui-redesign): compact Copilot thread, suggestion card and composer |
| Review queues / Run / Intelligence (round 1) | `8685923` | feat(ui-redesign): calm review queues, run summary and intelligence cards |
| Tests (round 1) | `bbd4dde` | test(ui-redesign): adapt e2e to light theme, disclosures and compact threshold |
| Evidence screenshots (round 1) | `0f1cbda` | docs(ui-redesign): refresh ui-pass screenshots on light theme and add before/after evidence |
| Shadow token fix (round 1) | `617156f` | fix(ui-redesign): use shadow token on intelligence cards |
| Manifest (round 1, reviewed) | `b15199e` | docs(ui-redesign): add light redesign evidence manifest and refresh light screenshots |
| **REWORK — code (P2-1…P2-5, P3-1)** | **`1fd62f0`** | fix(ui-redesign): lock shell, add mobile nav, AA contrast and compact hypothesis card |
| **REWORK — e2e** | **`1d7ab28`** | test(ui-redesign): cover locked shell, mobile nav, AA contrast and P2-4 disclosures |
| **REWORK — evidence + this manifest** | HEAD | docs(ui-redesign): refresh rework evidence and manifest (`git log -1 --format=%H`) |

## Rework fixes (review findings → implementation → proof)

### P2-1 — window scroll dragged the shell off screen → **fixed**
- `html, body, #root { height: 100% }`, `body { overflow: hidden; overscroll-behavior: none }`, `.shell { height: 100dvh; overflow: hidden }`.
- `.main` is a `min-height:0; overflow:hidden` flex column; `.page` is `position:relative; flex:1 1 auto; min-height:0; overflow:auto`; `.workspace` is a `position:relative; min-height:0; overflow:hidden` grid; `.library` is `position:relative; min-height:0; overflow:auto`; `.drawer` is `position:relative; min-height:0; overflow:hidden` (and fixed overlay ≤1000px); `.drawer__body` is `min-height:0; overflow:auto`.
- Absolute `.sr-only` / `.status-code` boxes now have positioned ancestors inside each scroll pane instead of inflating `html.scrollHeight`.
- **Regression checks (real Chromium):**
  - `ui-pass.spec.ts` step “Desktop shell never scrolls the window; only inner panes scroll (P2-1)”: on `/copilot`, `/intelligence`, `/run`, `/hunt-reviews`, `/agents`, `/agents-registry`, `/organizations`, `/sessions`, `/reports` asserts `documentElement.scrollHeight <= innerHeight`, `body.scrollHeight <= innerHeight`, `window.scrollTo(0,500) → scrollY === 0`, `.topbar` y stays 0, `.sidebar` visible starting at y ≥ 0.
  - `m12-copilot.spec.ts`: on `/copilot` with 4 messages + suggestion card at 1440×900 and 360×800, `assertWindowLocked` (same invariants, topbar y = 0) after load and after centering the suggestion; topbar/sidebar/thread header remain visible.
  - Final live probe: before the fix `html.scrollHeight` was 1004 on this Copilot session, 1282 on `/agents`, 1610 on `/agents-registry`; now `documentElement.scrollHeight === innerHeight` and `scrollY === 0` on all 14 routes + `/work` at 1440×900 and 360×800 (temporary tour, not committed).

### P2-2 — 360px default was a 403px nav wall + 165px topbar; 360 evidence used injected CSS → **fixed**
- **Mobile shell (≤720px):** sidebar is an off-canvas panel (`aside#mobile-nav`) opened by an accessible topbar button `data-testid="mobile-nav-toggle"` (`aria-label` “Открыть меню” / “Закрыть меню”, `aria-expanded`, `aria-controls="mobile-nav"`). Menu closes on link click, on backdrop click, and on `Escape`; it shows the same 4 groups / 14 links with 44px targets.
- **Compact topbar:** single grid row `[menu] [org select] [theme]` + a horizontally scrollable DEV identity row (controls `auth-switch-*` stay visible and clickable at 360; `scope label` hidden on phones). Topbar height 104px at 360 (with identity row), 58px on desktop.
- **Mobile content order / first screen:** page panes scroll internally; `/hunt-reviews` puts the selected sheet before the flat queue; `/run` puts the active run summary/primary action before the “Запуск”/“Run’ы клиента” panels; `/copilot` uses a compact horizontal sessions strip with the thread filling the viewport and composer pinned at the bottom; home has an `<h1>Разведка</h1>` above search/cards.
- **Measured at 360×800 after clean reload, no CSS/JS injection** (temporary 15-route tour, metrics in artifacts only): `h1` top is **117–119px** on every route incl. `/work`; `scrollY = 0`, `documentElement.scrollHeight <= innerHeight`, `scrollWidth <= clientWidth`, topbar y = 0 on all; first card on home starts at ~284px; run summary + primary “Перейти к ревью”, review sheet + primary “Принять”, Copilot composer are inside the first 800px.
- **Tests/evidence:** `hideSidebarForMobileFold` and all injected `style.display` hacks are **removed**. `ui-pass.spec.ts` checks menu closed/open/aria, 4 groups/14 links, `Escape`, link navigation closing the menu, default-top screenshots, no horizontal overflow, locked window, and first-screen checks (`h1` top ≤ 200; empty-state / start button / composer / first card inside viewport without scrolling). `m11-demo`/`m12-copilot` 360 frames use only viewport resize + inner scroll state, no `scrollIntoView` at 360 and no CSS injection. `after-sidebar-360.png` shows the real menu opened via the button; all other 360 frames are the default top state; `after-hunt-review-empty-360.png` (ui-pass) is a fresh reload; m11-demo’s `ui-pass-hunt-review-empty-360.png` is the post-decision top (inner pane reset to top, no reload) with the notice visible.

### P2-3 — contrast below AA → **fixed and unit-pinned**
- Tokens changed in `src/styles.css`:
  - light `--muted: #67676F` (was `#71717A`); `--control-border: #84848F` (new, decorative `--line` kept for surfaces only);
  - light status fg: wait `#A44E05`, success `#147636`, danger `#B91C1C`, info `#4B5563`, neutral `#52525B`;
  - light dots: neutral `#7A7A85`, info `#6B7280`, wait `#A44E05`, success `#147636`, danger `#B91C1C`;
  - dark `--control-border: #70758A`; dark `--backdrop: rgb(0 0 0 / 55%)` / light `--backdrop: rgb(24 24 27 / 38%)` (removed the last literal color outside token blocks).
- `var(--control-border)` is wired to inputs/selects/textareas (global + draw-era `.field` + harness + copilot composer/agent select), `.secondary`/`.button-link`, `.theme-toggle`, `.mobile-nav-toggle`, drawer header Copilot entry, drawer body secondary-styled buttons, `.copilot-thread__actions button`, `.harness-review-actions button`, `.harness-query-actions .button-link` (≥ 3:1 boundary).
- **Proof** (`src/components/contrast.test.ts`, parses the token blocks from `styles.css`, computes WCAG 2.x relative luminance; 4 tests × 2 themes + pinned ratios; all pass in Vitest 31/286):

| Pair (text/surface or control) | Light token | Light ratio | Dark token | Dark ratio | Min |
|---|---|---|---|---|---|
| muted on panel | `#67676F` / `#FFFFFF` | 5.61 | `#9A9AA6` / `#181A1F` | 6.26 | ≥4.5 |
| muted on bg | `#67676F` / `#F7F7F8` | 5.24 | `#9A9AA6` / `#101114` | 6.78 | ≥4.5 |
| muted on side | `#67676F` / `#FAFAFA` | 5.37 | `#9A9AA6` / `#131418` | 6.61 | ≥4.5 |
| muted on hover-bg (was 4.40) | `#67676F` / `#F4F4F5` | **5.10** | `#9A9AA6` / `#20232A` | 5.65 | ≥4.5 |
| muted on accent-soft (was 4.32) | `#67676F` / `#F4F0FF` | **5.01** | `#9A9AA6` / `#211A38` | 5.94 | ≥4.5 |
| text / text-secondary min over 6 surfaces | `#18181B` / `#52525B` | 15.82 / 6.90 | `#F4F4F5` / `#C4C4CC` | 14.31 / 9.07 | ≥4.5 |
| accent min over 6 surfaces | `#6D28D9` | 6.35 | `#9B7CFF` | 5.03 | ≥4.5 |
| status fg min over 6 surfaces | `#A44E05`, `#147636`, `#B91C1C`, `#4B5563`, `#52525B` | 5.11 (wait/success on accent-soft) | `#F0C27A`, `#7DD3A8`, `#FF9AA4`, `#A1A1AA`, `#C4C4CC` | 6.14 (info on hover) | ≥4.5 |
| white on primary CTA | `#FFFFFF` / `#6D28D9` | 7.10 | `#FFFFFF` / `#7C3AED` | 5.70 | ≥4.5 |
| control-border min over 6 surfaces (was `#E7E7EC` 1.23) | `#84848F` | **3.30** (panel 3.70, bg 3.45) | `#70758A` | **3.45** (panel 3.81, bg 4.14) | ≥3.0 |
| neutral dot min over 6 surfaces (was `#A1A1AA` 2.56) | `#7A7A85` | **3.79** (panel 4.24) | `#7A7A85` | **3.71** (panel 4.10) | ≥3.0 |

(6 surfaces = `--bg`, `--side`, `--panel`, `--card`, `--hover-bg`, `--accent-soft`; dots also asserted ≥3 on all of them; decorative `--line` is not used for interactive control boundaries.)

### P2-4 — `/hunt-hypotheses` card exposed UUID/queryDigest/SQL and squeezed status → **fixed**
- `HuntHypothesisCardView`: header = `<h2>` statement + one meta line (`technique · logSource · источник/достоверность/уверенность`) + dot/text `StatusBadge` forced single-line (`flex:0 0 auto; white-space:nowrap`, header wraps instead of squeezing; no code appended). Quotes stay visible with their already-closed revision/digest disclosure.
- Full AQL block, `static-check`, backend note (contains pinned inventory UUID + `queryDigest`), Sigma→QRadar mapping table and “query was not executed” note moved into closed `<details data-testid="hunt-card-aql-details">` summary **“Детали запроса: AQL, проверка и маппинг полей”**. Test IDs `hunt-card-aql`, `hunt-aql-static-check`, `hunt-aql-query`, `hunt-aql-mapping`, `hunt-aql-mapping-row`, `hunt-card-technical` remain in DOM.
- `m10-hunt-ui.spec.ts` now asserts before opening: `hunt-card-status` bounding height < 30px (single line), and visible `card.innerText()` contains no UUID, no 32+ hex, no `static-check`/`queryDigest`/`pinned approved inventory`; then opens the disclosure and keeps all previous AQL/quote/secret checks.

### P2-5 — Copilot composer was below the fold at 1440×900 → **fixed**
- `.copilot-page` is a flex column with `flex:1; min-height:0; overflow:hidden`; `.copilot-layout` fills remaining height; `.copilot-sessions` and its list scroll internally; `.copilot-thread` is a bounded flex column where **only** `.copilot-messages` scrolls (`flex:1; min-height:0; overflow-y:auto; overscroll-behavior:contain`) and `.copilot-composer` is `flex:0 0 auto` pinned at the bottom (also on phones).
- New messages pin the list to the latest item, and a `ResizeObserver` re-pins on viewport changes (chat-like default top; no scripted scrollbars).
- `m12-copilot.spec.ts`: at 1440×900 with suggestion present, asserts composer + suggestion card + Apply/Discard fully inside viewport while the window stays locked and topbar/sidebar/thread header are visible (card is centered only inside `.copilot-messages`); at 360×800 after only `setViewportSize` (no reload, no scripted scroll) composer, Apply and Discard are fully inside 360×800; final `/copilot/:id` 360 step also asserts composer inside viewport and locked window.

### P3-1 — ThemeToggle `aria-label` did not reflect state → **fixed**
- `aria-label={dark ? "Светлая тема" : "Тёмная тема"}`, `aria-pressed={dark}`, `title` matches the target theme; `ui-pass.spec.ts` asserts “Тёмная тема” → click → “Светлая тема” + pressed=true, after reload “Светлая тема” + pressed=true, click → “Тёмная тема” + pressed=false.

### P3-2 (noted, not refactored) — cascade-override CSS layer remains large (accepted as advisory; no runtime defect; all new rules use tokens).

## Before / after screenshots (all 1440×900 or 360×800; no injected CSS; no scripted scrolling in 360 frames)

**Before** = clean `git archive 72c513f` in a temp folder (dark SOC console), unchanged from round 1. **After** = final green run artifacts under `C:\Users\b.tole\AppData\Local\Temp\2\opencode\ui-redesign-final\*` (`M1_ARTIFACTS_DIR` outside tracked docs; tests never write tracked docs).

| File | Size (px / bytes) | State / source |
|---|---|---|
| `before/before-home.png` | 1440×900 / 44008 | Base 72c513f dark `/intelligence` (filled `СООТВЕТСТВИЕ` pill, uppercase eyebrows) |
| `before/before-copilot.png` | 1440×900 / 73145 | Base dark `/copilot` session with suggestion |
| `before/before-review.png` | 1440×900 / 106682 | Base dark `/hunt-reviews` with selected card |
| `before/before-run.png` | 1440×900 / 73222 | Base dark `/run` H1 WAITING_HUMAN |
| `after/home-1440.png` | 1440×900 / 58874 | Light `/` → `/intelligence`: h1 «Разведка», 1-line search, white report card (dot + text outcome), quiet «Требует контекста» (`ui-pass`) |
| `after/home-360.png` | 360×800 / 26321 | Default top after reload, **menu closed** (real mobile shell): menu button + org select + theme + DEV row; h1 at 117px, search, first card all in first screen; no overflow (`ui-pass`) |
| `after/home-dark-1440.png` | 1440×900 / 60035 | Dark theme after toggle + reload (persisted `cyberjab.theme`), same page (`ui-pass`) |
| `after/copilot-1440.png` | 1440×900 / 100802 | `/copilot/:id` with suggestion: topbar, sidebar, thread header, **suggestion card and pinned composer** all visible; only the message list is scrolled internally (`m12-copilot`) |
| `after/copilot-360.png` | 360×800 / 43293 | Default top after viewport resize only (no reload/scrollIntoView): compact mobile shell, sessions strip, thread with suggestion Apply/Discard visible and composer pinned at bottom (`m12-copilot`) |
| `after/copilot-answer-expanded-1440.png` | 1440×900 / 89234 | Answer expanded via «Показать полностью» (full text, toggle «Свернуть») (`m12-copilot`) |
| `after/copilot-empty-1440.png` | 1440×900 / 69229 | Empty Copilot: 3 chips, no visible «Что умеет»/counter, composer pinned at the bottom (`ui-pass`) |
| `after/review-1440.png` | 1440×900 / 105273 | `/hunt-reviews` selected hypothesis: flat queue, sheet with one meta line (`hunt-review-status`), primary «Принять», ghosts, closed «Комментарий и привязка» / «Источник, автор и digest» (`m11-demo`) |
| `after/review-360.png` | 360×800 / 51888 | Default top: mobile topbar, sheet-first layout; h1 at 117px, sheet title, meta, primary «Принять» visible in first screen; queue below (`m11-demo`) |
| `after/review-origin-open-1440.png` | 1440×900 / 126254 | Origin disclosure opened (author/reviewer/artifact/digest inside) (`m11-demo`) |
| `after/run-1440.png` | 1440×900 / 85943 | `/run` H1 WAITING_HUMAN: title + one meta line, one primary «Перейти к ревью», ghost cancel/Copilot, closed details (`m11-demo`) |
| `after/run-360.png` | 360×800 / 42018 | Default top: summary-first mobile layout; h1 at 117px, summary title/meta + primary «Перейти к ревью» + ghosts all in first screen; «Запуск» below (`m11-demo`) |

**Refreshed `docs/evidence/ui-pass/after-*.png` — all 21 files** from the same final run (12 × 1440×900, 9 × 360×800; sizes verified from PNG headers):

- sidebar 1440/360 (`after-sidebar-1440.png` desktop sidebar visible; `after-sidebar-360.png` real opened off-canvas menu after pressing `mobile-nav-toggle`, no injection);
- run empty 1440/360 (default top, locked window; 360 shows first-screen empty states + start button), run H1 default 1440/360 (default top summary + primary), run H1 details-open 1440;
- copilot empty 1440/360 (default top, composer visible in 360), copilot session compact 1440 (composer pinned), copilot answer expanded 1440, copilot suggestion 1440/360 (default top at 360);
- hunt review empty 1440/360 (fresh reload default top), hunt review selected 1440/360 (default top, sheet first), hunt review origin-open 1440;
- organizations ID open 1440; reports empty 1440/360 (default top).

`docs/evidence/ui-pass/UI-pass-implement.md` carries the note that `after-*.png` are refreshed on light theme while `before-*.png` and prose remain UI-pass history.

## Verification (fresh runs in this worktree, final code = `1fd62f0` / `1d7ab28`)

DB: disposable PostgreSQL `cyberjab_test`; `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` ran before **each** Playwright spec → prepare exit **0** every time. Artifacts: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\ui-redesign-final\` (not tracked).

| Check | Command | Exit | Result |
|---|---|---|---|
| Unit tests | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 31 passed (31)`, `Tests 286 passed (286)` (incl. new `contrast.test.ts`: 7 tests) |
| Build / typecheck | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` → `✓ built in 382ms` (only pre-existing chunk-size advisory) |
| Lint | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` clean |
| Denylist | `DENYLIST_FILE=<main repo .denylist-terms> node scripts/denylist-scan.mjs --require-all apps/analyst-web/src apps/analyst-web/e2e` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 128 text file(s)` (`total_hits: 0`, `missing_targets: []`) |
| Playwright `ui-pass.spec.ts` | `pnpm --dir apps/analyst-web exec playwright test e2e/ui-pass.spec.ts` | **0** | `1 passed (36.6s)` — mobile menu, locked shell on 9 routes, light/dark toggle+aria, home cards, empty states, default-top 360 frames |
| Playwright `m12-copilot.spec.ts` | `... e2e/m12-copilot.spec.ts` | **0** | `1 passed (20.1s)` — pinned composer/suggestion at 1440 & 360, locked window, Apply primary/send non-primary, DOM hygiene, network |
| Playwright `m11-demo.spec.ts` | `... e2e/m11-demo.spec.ts` | **0** | `2 passed (37.3s)` — full H1→H2→H3 flow + OpenAPI byte-stable test; default-top 360 checks |
| Playwright `m11-runtime.probe.spec.ts` | `... e2e/m11-runtime.probe.spec.ts` | **0** | `2 passed (24.5s)` |
| Playwright `m1-runtime.spec.ts` | `... e2e/m1-runtime.spec.ts` | **0** | `1 passed (26.3s)` |
| Playwright `m10-hunt-ui.spec.ts` | `... e2e/m10-hunt-ui.spec.ts` | **0** | `5 passed (27.1s)` — includes P2-4 visible-text/status checks + details open |
| Playwright `m10-demo.spec.ts` | `... e2e/m10-demo.spec.ts` | **0** | `3 passed (22.8s)` |
| Playwright `m13-cti-loop.spec.ts` | `... e2e/m13-cti-loop.spec.ts` | **0** | `2 passed (19.5s)` |

**Contract invariant:** `git diff 72c513f..HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/hooks.ts apps/analyst-web/src/api/client.ts backend scripts fixtures db package.json pnpm-lock.yaml apps/analyst-web/package.json` → empty (0 lines). All existing `data-testid`/`data-*` preserved; added: `theme-toggle`, `reviews-page`, `mobile-nav-toggle`, `mobile-nav-backdrop` (`mobile-nav` id), `hunt-card-aql-details`.

**API / JSON vs base `72c513f`** (same method as Verifier R2; `compare-network.mjs` + `api-compare.log` in this folder; compared `ui-redesign-final/m11-demo`, `ui-redesign-final/m12-copilot` against base `before-m11`, `before-m12`):

| Artifact | Base vs final |
|---|---|
| `m12-ui/network.json` | **identical**: 5 copilot paths, `externalRequests: []`, `apiRequestCount: 31` (same as base) |
| `m12` `api-json/*` | **17/17 identical** after normalizing UUIDs/timestamps/hex digests and volatile headers (`date`, `x-request-id`, `content-length`) |
| `m11-demo` `network.log` | **134 vs 134 calls**, normalized multiset diffs: **none**; call order differs only by concurrent-query ordering |
| `m11` `api-json/*` | **4/5 identical**; `m11-08-own-timeline.json` differs only in the order of the two synthetic hypotheses (`T1059.001` ACCEPTED, `T1053.005` REJECTED in both; counts/status sets identical) |

**Live layout probe (temporary spec, deleted; artifacts only):** 14 nav routes + `/work` at 1440×900 and 360×800: window locked (`scrollY=0`, `docH<=innerH`, topbar y=0), no horizontal overflow, `h1` top 117–119px on all 15 routes at 360; screenshots reviewed for all routes.

## Known P3 / notes

- **P3 — hidden machine codes:** `.status-code` stays in the DOM (sr-only) so `harness-run-status` / `harness-run-stage` keep codes and labels without visual noise.
- **P3 — sr-only composer capabilities:** `copilot-composer-hint` and `copilot-input-count` remain in DOM for a11y/tests but hidden; visible counter/«Что умеет» removed.
- **P3 — compact threshold:** Copilot collapse at >200 chars or >3 lines; full server text unchanged on expand.
- **P3 — drawer primaries:** `.primary` inside `.drawer__body` is styled as secondary so the drawer footer CTA is the single accent primary per view.
- **P3 — hypothesis order nondeterminism:** only `m11-08-own-timeline.json` ordering (decisions/status/counts identical); not a product change.
- **P3 — CSS cascade layer (P3-2):** the redesign still appends override blocks over old base rules; large but token-driven and covered by tests; consolidation may be scheduled separately.
- **P3 — 360 Copilot suggestion:** with the pinned composer + sessions strip, the message list is ~240px tall, so the top meta line of the suggestion card may be scrolled just above the list viewport at default bottom-pinned position; the suggestion title, Apply/Discard and composer are visible and fully inside 360×800 (asserted).
- **P3 — mobile typography:** page subtitles are hidden at ≤720px to keep h1/content in the first screen; heading and content remain.
- **P3 — dark theme:** token contrast is unit-pinned; dark visual review is still screenshot-based (home + samples), not every route in dark.
- **P3 — test counts:** `m10-hunt-ui`/`m12`/`m11` checks were adapted only for new disclosures, mobile layout and viewport assertions; no SQL/audit/network/functional assertion removed.

## Not run / unverified

- Independent **Reviewer** re-review and **Verifier** re-run of this rework (`1fd62f0`, `1d7ab28`, HEAD) are pending.
- **Merge/push to `main`** — not performed; requires the owner's separate written GO after screenshots.
- Deploy/release, live QRadar/Threadlinqs/LLM/Vault/PII paths — not exercised (out of scope).
- Full all-spec Playwright suite in one process / remaining specs (`m2-customer-knowledge`, `m6-r4-commit-before-response`, `m7-feed-onboarding-agents`, `m9-06-ui`) — not run in this pass.
- Automated pixel-diff/axe audit — contrast is computed at token level (unit) plus spot checks; no browser axe run.
- Dark theme on every route was not visually reviewed route-by-route (tokens are shared; one dark screenshot + assertions).
