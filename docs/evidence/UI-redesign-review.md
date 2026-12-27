> **R2 addendum:** этот файл содержит отчёт R1 (ниже, кандидат `b15199e`) и отчёт R2 по rework `b0bf511` (секция «independent review R2» в конце).

# UI-redesign — independent review (UX / visual / regression)

- **Date:** 2026-12-26
- **Reviewer:** Reviewer (two-axis gate + adversarial interrogation; `/poteto-mode`)
- **Candidate:** `origin/ui-redesign` = `b15199e1c5e82524bd32faf206179ffe317078ff` (base `ui-pass @ 72c513f12421b1b8f4923a829ffe9cf9a2f91dae`; `main` = `origin/main` = `2c2edf5ca00b99db6f2963102bcc1f576e0a8971`, not touched)
- **Review worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign-review` (branch `ui-redesign-review` from the candidate; evidence-only commit on top; production code not modified, nothing pushed to `ui-redesign`)
- **Specs read:** `docs/UI-redesign-spec.md`, `docs/evidence/UI-redesign.md`, `docs/UI-pass-spec.md`, `docs/evidence/UI-pass-implement.md`

## Verdict

**PASS — P0 = 0, P1 = 0, P2 = 5, P3 = 2.**

No blocking (P0/P1) factual defect found: direction Monocode transferred (light default, one accent, calm shell, dot+text statuses, one primary per view, disclosures), scope/invariants/API/tests/data-testid intact, unit/build/lint green, `ui-pass.spec.ts` and `m12-copilot.spec.ts` green in an isolated environment. P2 items below are real UX/visual/evidence defects on the hit-list and 360px; per protocol they are advisory, but **P2-1…P2-4 are worth fixing before showing the owner**, because they contradict parts of the hit-list/AA/360 evidence.

## What I ran myself (fresh, candidate HEAD)

| Check | Command / method | Exit | Result |
|---|---|---|---|
| Scope diff | `git diff --name-only 72c513f..b15199e` | — | only `apps/analyst-web/**` + `docs/**`; 0 files/lines outside |
| API/contract invariant | `git diff --stat 72c513f..HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/hooks.ts apps/analyst-web/src/api/client.ts backend scripts fixtures db package.json pnpm-lock.yaml apps/analyst-web/package.json` | — | empty (`INVARIANT_DIFF_EMPTY=yes`) |
| No new requests | `git diff 72c513f..HEAD -- apps/analyst-web/src` grep `^\+.*(fetch(\|useQuery\|useMutation\|/api/\|axios)` | — | 0 hits |
| test-id / data-* contract | `git grep -o 'data-testid=…'` base vs HEAD in `apps/analyst-web/src` | — | 454/454 base occurrences preserved, +2 new (`theme-toggle`, `reviews-page`); all `data-*` names preserved, +`data-theme` |
| Unit | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 30 passed (30)`, `Tests 279 passed (279)` |
| Build/typecheck | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` → built in 391ms; CSS 100.57 kB (gzip 14.67), JS 568.82 kB (gzip 157.49); only pre-existing chunk-size advisory |
| Lint | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` clean |
| Playwright `ui-pass.spec.ts` | isolated Postgres 127.0.0.1:5433, `M1_ARTIFACTS_DIR` outside repo | **0** | `1 passed (21.1s)` (step 13.1s) |
| Playwright `m12-copilot.spec.ts` | same isolated DB | **0** | `1 passed (19.8s)` (suggestion Apply primary, Send non-primary, 360, DOM hygiene) |
| Playwright `m11-demo.spec.ts` | attempt on isolated DB | invalid | **not counted**: `uvicorn` could not bind 127.0.0.1:8000 (Verifier's backend was already listening, log `[Errno 10048]`); the spec talked to that foreign backend (options list contained a Verifier report title). Needs a free 8000/5173 window or CI serialization. |
| Worktree hygiene after runs | `git status --short` | — | empty; tests write only to `M1_ARTIFACTS_DIR`, not to tracked docs |
| Live UI probe | own Playwright script (`probe.mjs`, `probe2.mjs`, `probe3.mjs`) against isolated backend+vite, screenshots in `docs/evidence/ui-redesign-review/` | — | 16 paths at 1440×900 and 360×800, light + dark samples |

Environment note: the shared `cyberjab_test` (5432) was being reset by Verifier's concurrent run during my first attempt (`relation "identity.users" does not exist` mid-test), so I created an **isolated disposable PostgreSQL 18 cluster on 127.0.0.1:5433**, applied `alembic upgrade 0048`, `seed.py`, `import_fixtures.py`, `recompute_relevance.py`, and ran everything there. The first `ui-pass.spec.ts` failure was that DB collision, not a product failure.

## What I verified against the hit-list (live UI)

- **Light default / dark toggle:** default `data-theme` absent, body `rgb(247,247,248)`; toggle in topbar switches to `rgb(16,17,20)`, persists via `cyberjab.theme`, returns to light (also asserted by `ui-pass.spec.ts`). Dark screenshots of `/intelligence`, `/copilot`, `/hunt-reviews`, `/run` captured; no dark spots, no hardcoded hex outside token blocks in all three CSS files.
- **One accent / no filled pills:** on all 16 paths at 1440 the count of visible filled status badges/pills is **0**; statuses render as dot + text. Home `/` → `/intelligence`: white card, title + one meta line (`● Соответствие`), 1-line summary, no filled pill, no UUID/digest in main. Drawer: no active accent primary in body; only muted disabled buttons.
- **Run `/run` selected `WAITING_HUMAN`:** visible primaries = **1** (`Перейти к ревью`, `rgb(109,40,217)`/white); `Запустить run` = `secondary`; `Отменить run` = ghost (`background`/`border-color` transparent, color `rgb(82,82,91)`); `harness-run-status` = `Ждёт ревью WAITING_HUMAN`, `harness-run-stage` = `H1 · Ревью гипотез`; `harness-terminology`, `harness-run-technical`, `harness-details`, `harness-events-details` all `open=false`; no UUID/digest in main.
- **Review queues `/hunt-reviews`:** flat rows + sheet, 1 primary `Принять` (accent when enabled, as in candidate's `after/review-1440.png`), ghosts `На доработку` / `Отклонить` (computed transparent bg/border); single `hunt-review-status` in sheet meta, queue rows carry no second badge; `hunt-review-note-details` closed by default; origin/author/reviewer/digest inside closed disclosure. `/reviews` uses the same sheet pattern in code; populated `/reviews` flow was not re-run by me (seed DB queue was empty for reviewer; first 403 as analyst is expected RBAC) — covered by `m1-runtime` per Engineer, left to Verifier.
- **Copilot:** compact header (`Copilot`, 30px), flat session list with accent-soft active row + accent bar, long answers clamp with «Показать полностью», tool calls closed, suggestion card meta line (kind · dot+text status · `T1059.001 · windows_sysmon`) + title + primary `Применить` + ghost `Отклонить` + closed «Детали предложения»; composer has borderless textarea, quiet agent select, `sr-only` counter/hint, `maxlength=4000`.
- **Typography/shell:** sidebar 236px, topbar 58px, airy `.page`, white cards with 14px radius and soft shadow, no gradients/orbs found in changed CSS.
- **Focus/reduced motion:** global `:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px }` and `prefers-reduced-motion` block present. I did not do a manual keyboard walkthrough of every route.
- **No horizontal overflow:** 14 nav routes + `/` + `/work` at 360×800 and 1440×900: `documentElement.scrollWidth == clientWidth` on all.

## Findings

### P2-1 — Window scroll drags the whole shell (topbar + sidebar) off screen; evidence `after/copilot-1440.png` shows a real state, not just a frame artifact

- **Files:** `apps/analyst-web/src/styles.css:2080-2091` (`.sr-only { position: absolute !important }`), `:2787-2799` (`.status-code` same), `:2135-2138` + base `:154-160` (`.shell { height:100vh; overflow:hidden }` without positioned descendants/ancestors), `:2359-2366` (`.page { overflow:auto }` is not a positioned containing block); `apps/analyst-web/src/features/copilot/CopilotComposer.tsx:126-131,148`.
- **Failure scenario:** absolutely positioned sr-only nodes (`.copilot-composer__count`, `.copilot-composer-hint`, hidden labels, `.status-code`) have no positioned ancestor, so they are not clipped by `.page` and extend `document.documentElement.scrollHeight` past the 900px viewport. The window itself becomes scrollable; a wheel/End scroll outside the inner container moves the `100vh` shell: topbar leaves the viewport, brand and active nav item are clipped, and below the shell there is empty canvas.
- **Measured (Chromium, 1440×900):**
  - `/copilot/<session with suggestion>`: `html.scrollHeight=1004` vs `900`; `window.scrollTo(0,600)` → `scrollY=104`, `.topbar.y=-104`, `.sidebar.y=-104` (screenshot `copilot-window-scrolled-1440.png` vs default `copilot-session-top-1440.png`). The candidate's `docs/evidence/ui-redesign/after/copilot-1440.png` and `copilot-360.png` (byte-identical to `ui-pass/after-copilot-suggestion-*.png`) are taken after `card.evaluate(scrollIntoView({block:"center"}))` (`e2e/m12-copilot.spec.ts:618,628`), which triggers exactly this 104px document scroll — that is why the frame has no topbar and a clipped sidebar. So: the frame is a scrolled state **and** the scroll is a real defect.
  - `/agents`: `html.scrollHeight=1282` → window scroll 382px (offenders: two `.status-code` `APPROVED` at bottom 1077/1282); `/agents-registry`: `html.scrollHeight=1610` → window scroll 600px. See `agents-window-scrolled-1440.png` (topbar gone, sidebar clipped, empty band at bottom).
- **Fix:** contain the sr-only absolute boxes inside the scroll container and stop document scrolling: add `position: relative` to `.page`, `.copilot-page`, `.harness-page`, `.library`, `.drawer` (nearest positioned ancestor inside the overflow container), and/or `.shell { overflow: clip }` plus `html, body { height: 100%; overflow: hidden }`. Regression check: on `/copilot/:id`, `/agents`, `/agents-registry` assert `document.documentElement.scrollHeight === innerHeight` and `window.scrollTo(0,500)` keeps `.topbar.y === 0`.

### P2-2 — At 360px the default layout is a 403px nav wall + 165px topbar; primary content starts at y=913…1253; 360 evidence hides the sidebar by injected CSS

- **Files:** `apps/analyst-web/src/styles.css:3888-4042` (≤720px: sidebar becomes wrapped full nav, topbar wraps, 44px nav items); `apps/analyst-web/e2e/ui-pass.spec.ts:43-49` (`hideSidebarForMobileFold` sets `sidebar.style.display = "none"`), called at `:164,185,210,231,249`; `docs/evidence/UI-redesign.md:50,53,57`.
- **Failure scenario / measured (360×800, fresh load, no test helper):** sidebar `y=0 h=403` (all 14 links, no menu/collapse control exists), topbar `y=403 h=165`, `h1` at `y=584`. First primary content: `/copilot` thread `y=913`, `/run` summary `y=1207`, `/hunt-reviews` sheet `y=1253`, `/intelligence` content `y=703`. On a phone the first screen is navigation + org/DEV switcher; on `/hunt-reviews` and `/run` you must scroll ~1.6 screens before the working area. No horizontal overflow (docW 360/360 on all routes) — the overflow criterion passes.
- **Evidence accuracy:** `after/home-360.png` shows no sidebar because `hideSidebarForMobileFold` removed it for the frame; the manifest line 50 wording «sidebar folded out of frame after reload» is inaccurate — layout does **not** fold it. `docs/evidence/ui-redesign/after/copilot-360.png` and `review-360.png` (and the identical `ui-pass/after-*-360.png`) are scrolled mid-page frames (no topbar/sidebar/header) taken after `scrollIntoView`; the manifest does not say this. They do not show the default 360 state (my default-state frames: `mobile-360-home-default-top.png`, `mobile-360-copilot-default-top.png`, `mobile-360-hunt-reviews-default-top.png`).
- **Fix:** at ≤720px collapse navigation behind a menu button / `<details>` (or a compact horizontal strip) so page `h1` and content stay in the first viewport; re-capture 360 evidence **without** injected CSS/`scrollIntoView` (default top frame), or explicitly caption frames as scrolled; correct manifest lines 50/53/57.

### P2-3 — Contrast: muted text below AA on active/hover rows; control borders far below the spec's own 3:1 boundary criterion

- **Files:** tokens `apps/analyst-web/src/styles.css:8-9,12,16,47,70-71,74,78,101`; active-row meta `:3617-3623,3638-3648` (`.hunt-list-item--active` background `--accent-soft` + `color: var(--muted)`), `apps/analyst-web/src/features/copilot/copilot.css:961-967,979-982`; form controls `styles.css:2655-2675` (`border: 1px solid var(--line)`); neutral dot `styles.css:37,2723-2734`.
- **Measured WCAG 2.x ratios (computed from tokens, 0–1 luminance):**
  - light `--muted #71717A` on `--accent-soft #F4F0FF` = **4.32:1** (12px meta of the selected hunt-review row / active Copilot session — normal text needs 4.5) — fails.
  - light `--muted` on `--hover-bg #F4F4F5` = **4.40:1** (row hover) — fails.
  - light `--muted` on `--bg #F7F7F8` = 4.51 (passes by 0.01); on panel `#FFFFFF` = 4.83; on side `#FAFAFA` = 4.63 — pass.
  - all status text, accent links/nav, white-on-primary, dark-theme text tokens pass (e.g. accent on accent-soft 6.35 light / 5.29 dark; white on `#6D28D9` 7.10; white on dark primary `#7C3AED` 5.70; dark muted on panel 6.26).
  - UI boundaries: `--line #E7E7EC` on `#FFFFFF` = **1.23:1** (light) / `#2A2D35` on `#181A1F` = **1.26:1** (dark); `--line-strong` 1.47 / 1.65; neutral status dot `#A1A1AA` on white = **2.56:1** (dot is supplementary to the text label, so not the sole carrier). Spec §3 requires «границ/иконок ≥3:1 в обеих темах»; inputs/selects/textareas use `1px var(--line)`, so the control boundary is almost invisible.
- **Fix:** use `--text-secondary` for meta inside active/hover rows (or darken `--muted` to ≥4.8 on `#F4F0FF`/`#F4F4F5`); add `--control-border` (≥3:1: e.g. light `#8A8A96`, dark `#6B7080`) for inputs/selects/textareas/theme-toggle; darken neutral dot to ≥3:1 or document that decorative borders/dots are exempt from the 3:1 rule.

### P2-4 — `/hunt-hypotheses` (nav «Гипотезы охоты»): raw UUID/queryDigest and SQL in the primary flow; status «Предложена» breaks mid-word

- **Files:** `apps/analyst-web/src/features/hunt-hypotheses/HuntHypothesisCardView.tsx:34-40` (status inside `.hunt-card__head` flex row), `:118` (`{aqlDraft.note ? <p className="muted">{aqlDraft.note}</p> : null}` → renders backend note `Static check: PASS against pinned approved inventory f1e9294e-e8d4-4f7f-9216-676863a93dae; queryDigest 49d9767e6890a37fc738061c…`), `:102-166` (raw AQL block/table in body); CSS `styles.css:2712-2721,2752-2764` (`.status { flex-wrap: wrap; min-width: 0 }`, `.status-badge { white-space: normal; overflow-wrap: anywhere }`), base `.hunt-card__head` flex `:1348-1354`. File is unchanged by this diff — residual from `ui-pass`, not a regression.
- **Failure scenario / measured (1440, default reviewer):** `/hunt-hypotheses` renders a full UUID and 64-hex digest in the card body and the status element is squeezed to 49×44 (`badge 49×34`, two lines: «Предло / жена») at the top-right; screenshot `hunt-hypotheses-1440.png`, crop `hunt-hypotheses-status-wrap-1440.png`. This contradicts the owner's brief (fewer UUID/digest/technical blocks) and `UI-redesign-spec.md` §5.5 (technical blocks in disclosure) on a primary nav route.
- **Fix:** render `aqlDraft.note` (and the raw query) inside `TechnicalDetails` / a «Технические детали» disclosure, keeping the existing test ids in the DOM; add `.hunt-card__head > .status, .hunt-review__head > .status { flex: 0 0 auto }` and `.status-badge { white-space: nowrap }` (and let the header wrap on narrow widths).

### P2-5 — Copilot composer is below the fold at 1440×900 on a session with a suggestion

- **Files:** `apps/analyst-web/src/features/copilot/copilot.css:990-996` (thread), `:1043-1046` (messages gap 18px, padding), `:1364-1372` (composer), `:939-941` (session list max-height).
- **Measured (1440×900, 4-message session + suggestion, scrolled to top):** `.copilot-composer` box `y=911…1031` (viewport height 900); `.page` `scrollHeight=1019`, `clientHeight=842`. The input is completely off-screen until the thread is scrolled; `after/copilot-session-1440.png`-style captures (`ui-pass/after-copilot-session-1440.png`) do not show the composer either.
- **Fix:** make the message list the scrollable region (e.g. bounded height with `overflow-y:auto`) and pin the composer to the bottom of the Copilot column with `position: sticky; bottom: 0` or a column flex layout, so the input is visible at 1440×900 without scrolling the thread.

### P3-1 — Theme toggle `aria-label` does not change in dark mode

- **File:** `apps/analyst-web/src/components/ThemeToggle.tsx:19-21`.
- **Observed (live):** light → `aria-label="Тёмная тема"`, `aria-pressed="false"`, title «Переключить на тёмную тему»; after click → `aria-label="Тёмная тема"` (unchanged), `aria-pressed="true"`, title «Переключить на светлую тему». Spec §2 asks for «Тёмная тема» / «Светлая тема».
- **Fix:** `aria-label={dark ? "Светлая тема" : "Тёмная тема"}` (and update the e2e expectation after toggle).

### P3-2 — CSS is a large cascade-override layer on top of the old dark stylesheet

- **Files:** `apps/analyst-web/src/styles.css` +2113 lines (override block starts `:2076`), `features/copilot/copilot.css` +726, `features/harness/harness.css` +747; old dark rules remain above the overrides (e.g. `styles.css:154-330`).
- **Effect:** build still fine (CSS 100.57 kB / 14.67 kB gzip), but future edits can be silently overridden by the later block; duplicated selectors/specificity make regressions likely. Not a runtime defect — schedule a consolidation pass (fold overrides into original rules, delete dead dark values).

## Evidence quality audit (`docs/evidence`)

Independently decoded every PNG (System.Drawing): dimensions + average luminance + sampled saturation.

- **`docs/evidence/ui-pass/after-*.png` — all 21 files modified in the candidate:** all are **light** (avg luminance 0.902–0.979, corner `250,250,250` or `247,247,248`), correct sizes: 1440×900 for the 12 desktop frames, 360×800 for the 9 mobile frames. None is dark/stale.
- **`docs/evidence/ui-redesign/after/*.png` — 12 files:** all 1440×900 or 360×800; 11 light (0.902–0.973), `home-dark-1440.png` intentionally dark (0.084, corner `19,20,24`). `copilot-1440/360`, `review-1440/360`, `run-1440/360` are byte-identical (SHA-256) to the corresponding `ui-pass/after-*` files, as the manifest says.
- **`docs/evidence/ui-redesign/before/*.png` — 4 files:** dark (0.095–0.116, corner `24,27,34`), 1440×900; `before-home.png` really shows the old filled `СООТВЕТСТВИЕ` pill/uppercase eyebrows.
- **`docs/evidence/UI-pass-implement.md`:** 2-line note correctly says `after-*.png` were refreshed on light while `before-*`/prose remain UI-pass history.
- **Screenshot semantics (answers to the brief's questions):**
  - `after/copilot-1440.png` (and `copilot-360.png`): **not only a scroll artifact for the frame** — see P2-1. The spec scrolls the card into view; `scrollIntoView` scrolls the document by 104px because sr-only absolute nodes inflate `html.scrollHeight` to 1004; a real user scrolling past the inner container gets the same shifted shell. The default top of the same session is `copilot-session-top-1440.png` (topbar/sidebar/header visible, composer still below the fold → P2-5).
  - `after/home-360.png`, `after/review-360.png`, `after/copilot-360.png` (and the `ui-pass` 360 empty-state frames): **sidebar hidden for the frame by JS** (`hideSidebarForMobileFold`, `e2e/ui-pass.spec.ts:43-49`), and the content frames are scrolled mid-page; the layout at 360 actually stacks the full 403px sidebar + 165px topbar before the page (`mobile-360-*-default-top.png`). So the frames misrepresent the default mobile state (P2-2).
- **Tests don't dirty tracked docs:** confirmed — after `ui-pass.spec.ts` and `m12-copilot.spec.ts`, `git status --short` is empty; `ui-pass.spec.ts` writes to `M1_ARTIFACTS_DIR/ui-pass-shots`, `M12_*` to `M1_ARTIFACTS_DIR`.
- **Test edits (`git diff 72c513f..HEAD -- apps/analyst-web/e2e`):** only disclosure opening before `hunt-review-note`/`review-rationale` (`m1-runtime`, `m10-demo`, `m10-hunt-ui`, `m11-demo`, `m11-runtime.probe`), 3-line Copilot threshold (already satisfied by `m12-copilot.spec.ts`, which is unchanged), new theme/home checks + changed empty-state chips in `ui-pass.spec.ts`, and denylist-safe wording/URL in `m10-demo.spec.ts`. No SQL/audit/network assertions removed; `m11-runtime.probe` adds checks that author/reviewer ids are absent while origin disclosure is closed and that both disclosures start closed. Logic (H1/H2/H3, Apply≠approve, 422, tenant/RBAC) untouched — diff in `src` is presentation-only (`StatusBadge` adds a dot span, `ReviewsPage` resets `selected`/`rationale` on identity reload, `HuntRunPage` button class, `Copilot*` markup/threshold constants, CSS).

## What I relied on from Engineer's evidence (not independently re-run)

- Full Playwright set beyond the two specs above (especially `m11-demo` H1→H2→H3, `m11-runtime.probe`, `m10-*`, `m13-cti-loop`, `m1-runtime` including the populated `/reviews` approval flow). My own `m11-demo`/`m1-runtime` attempts did not produce a valid isolated result (port 8000 occupied by Verifier; populated `/reviews` queue absent in seed data) — **Verifier's independent runtime pass remains the source of truth**.
- API/JSON network identity vs `72c513f` (`compare-network.mjs`, `api-compare.log` in the manifest folder) and denylist scan output — not re-executed by me (Invariant diff + code reading confirm no request/contract changes).
- Dark-theme visual review of every route — I sampled four routes + toggle/persistence and checked token contrast table; not every route in dark.

## Artifacts

- Committed review screenshots (`docs/evidence/ui-redesign-review/`): `mobile-360-home-default-top.png`, `mobile-360-copilot-default-top.png`, `mobile-360-hunt-reviews-default-top.png`, `copilot-session-top-1440.png`, `copilot-window-scrolled-1440.png`, `agents-window-scrolled-1440.png`, `hunt-hypotheses-1440.png`, `hunt-hypotheses-status-wrap-1440.png`, `run-selected-1440.png`, `hunt-review-selected-1440.png`.
- Raw probe outputs/logs/screenshots (not committed): `C:\Users\b.tole\AppData\Local\Temp\2\opencode\ui-redesign-review-artifacts\` (`live\probe-results.json`, `live\probe2-results.json`, `live\probe3-results.json`, `run-ui-pass2\`, `run-m12\`).

## Next steps

1. **Engineer:** fix P2-1…P2-4 (and P2-5/P3-1 if accepted) in `ui-redesign`; re-capture the affected 360/1440 evidence without injected CSS and with accurate captions.
2. **Reviewer:** re-check `copilot-window-scrolled`, `/hunt-hypotheses`, 360 default frames after the fix (fast, live).
3. **Verifier:** full runtime smoke on isolated DB/ports (avoid shared 8000/5173 with Reviewer), API/JSON vs `72c513f`, denylist.
4. **Owner:** before/after screenshots for 3 screens after P2 cleanup; merge to `main` only on separate written GO.

---

# UI-redesign — independent review R2 (rework)

- **Date:** 2026-12-26
- **Reviewer:** Reviewer (two-axis gate + adversarial interrogation; `/poteto-mode`)
- **Candidate:** `origin/ui-redesign` = `b0bf5112648089abb1c111dfcf06f7525d36bc2e` (rework after R1 on `b15199e`; base `ui-pass @ 72c513f`; `main` = `origin/main` = `2c2edf5`, not touched)
- **R1 report (previous section):** candidate `b15199e` → PASS, P0/P1 = 0, P2 = 5, P3 = 2, on `origin/ui-redesign-review` = `b00b80a`
- **Review worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign-review-r2` (branch `ui-redesign-review-r2` from the candidate; evidence-only commit on top; production code not modified, nothing pushed to `ui-redesign`)
- **Docs read:** `docs/evidence/UI-redesign.md` (REWORK manifest), `docs/UI-redesign-spec.md`, R1 report

## R2 Verdict

**PASS — P0 = 0, P1 = 0, P2 = 0, P3 = 4.**

**All R1 items are closed in code, live UI and tests:** P2-1 ✅, P2-2 ✅, P2-3 ✅, P2-4 ✅, P2-5 ✅, P3-1 ✅. New P3 notes only (advisory, none blocks merge): mobile-menu keyboard focus (P3-A), a few remaining low-contrast decorative/secondary borders (P3-B), 360 Copilot suggestion clipped at default bottom-pin + two manifest wording nits (P3-C), cascade-CSS layer still present as accepted P3-2 (P3-D).

## Closure table (R1 finding → R2 proof, checked myself)

### P2-1 — window scroll dragging the shell → **CLOSED**

- **Code:** `styles.css:2139-2160` (`html, body, #root { height:100% }`, `body { overflow:hidden; overscroll-behavior:none }`, `.shell { height:100dvh; overflow:hidden }`), `.sidebar { min-height:0; overflow-y:auto }` (`:2158-2167`), `.page { position:relative; flex:1 1 auto; min-height:0; overflow:auto }`, `.copilot-page/thread` flex bounds (`copilot.css:874-1100`), `.drawer` fixed/relative bounds.
- **Live (my probe, Chromium, isolated backend/vite):** all 16 paths (`/`, 14 nav routes, `/work`) at **1440×900**: `documentElement.scrollHeight === body.scrollHeight === innerHeight === 900`, `window.scrollTo(0,500)` → `scrollY = 0`, `.topbar.y = 0`, `.sidebar.y = 0`, sidebar visible on every route; no horizontal overflow. At **360×800** all 16 paths: `docSH = bodySH = 800`, `scrollY = 0`, topbar y = 0.
- **Target routes from R1:** `/copilot/<session with suggestion>`: html/body 900, only `ol.copilot-messages` scrolls (`clientH 461 / scrollH 640 / overflowY auto`), window locked, topbar y = 0. `/agents`, `/agents-registry`: html 900/900, window locked (previously 1282 / 1610 and 382 / 600px window scroll). `/intelligence`, `/run`, `/hunt-reviews`: locked.
- **Unit/e2e:** `contrast.test.ts` not relevant here; `ui-pass.spec.ts` gained `assertWindowLocked` across 9 desktop routes; `m12-copilot.spec.ts` `assertWindowLocked` at 1440 & 360. `m12-copilot.spec.ts` passed in my fresh run (below).

### P2-2 — 360px nav wall + injected-CSS evidence → **CLOSED**

- **Code:** `App.tsx:79` (`aside#mobile-nav`), `:131-166` (`mobile-nav-toggle` with `aria-label` «Открыть меню»/«Закрыть меню», `aria-expanded`, `aria-controls="mobile-nav"`), `:201-213` (Escape handler, cleaned up), `:215` (`shell--nav-open`), `:251-257` (backdrop closes); `Sidebar onNavigate` closes on link click. `styles.css:4037-4080` off-canvas at ≤720px (`position:fixed; width:min(300px,86vw); z-index:50`; closed = `display:none` → not tabbable/visible), backdrop `z-index:40`.
- **Live at 360×800, fresh load, no injected CSS / no `scrollIntoView`:** closed by default — sidebar `display:none`, topbar `h=109` (grid `[menu][org][theme]` + horizontal DEV row). `h1` top = **117px** on 15 routes and **119px** on `/copilot` (animations-free fresh load; manifest says 117–119). First content: home card `y=270..391`; `/copilot` thread `y=338..790`, composer `y=737..781` inside first screen; `/run` summary `y=192..377`, primary «Перейти к ревью» `y=385..421` (36px, accent `rgb(109,40,217)`), «Запуск» below the summary; `/hunt-reviews` sheet first (`hunt-review-detail y=274..598`, accept `y=554..598`, queue below). Overflow 0 on all 16 paths (`docW=clientW=360`).
- **Menu behaviour (live):** closed → `aria-expanded=false`, label «Открыть меню», `aria-controls=mobile-nav`; click → `expanded=true`, label «Закрыть меню», panel `fixed 300×800 at (0,0) z=50`, **4 groups / 14 links**, backdrop present; `Escape` → closed (`expanded=false`, sidebar hidden); backdrop click → closed; link «Отчёты» → URL `/reports`, menu closed. Screenshot `mobile-360-menu-open.png`.
- **Evidence:** `hideSidebarForMobileFold` and all `style.display` / `scrollIntoView` hacks removed from e2e (`git grep` → none; the only remaining `scrollIntoView` is `m12-copilot.spec.ts:657` at 1440 inside the locked message list). Manifest now states which 360 frame is menu-open (`after-sidebar-360.png`, real opened menu) and which are default-top. Checked in images: `after/home-360.png` (hamburger + h1 «Разведка» + search + first card), `after/copilot-360.png`, `after/review-360.png` (reviewer, sheet first, primary «Принять» accent), `after/run-360.png` (summary first + primary), `ui-pass/after-sidebar-360.png` (opened panel with backdrop).

### P2-3 — contrast → **CLOSED**

- **Code:** tokens `styles.css:8-49` (light) / `:70-105` (dark): light `--muted #67676F`, `--control-border #84848F`, status fg `#A44E05/#147636/#B91C1C/#4B5563/#52525B`, neutral dot `#7A7A85`; dark `--control-border #70758A`, neutral dot `#7A7A85`. `var(--control-border)` wired in `styles.css` (7×: mobile-nav-toggle, global controls, theme-toggle, `.secondary/.button-link`, `.field` inputs, drawer entry, drawer body buttons), `copilot.css` (3×: thread actions, composer, agent select), `harness.css` (3×: query actions, review actions, inputs/textarea).
- **My independent recalculation (WCAG 2.x, from the actual token blocks; 6 surfaces bg/side/panel/card/hover-bg/accent-soft):**
  - light `--muted` min **5.01** (accent-soft; hover 5.10, panel 5.61, bg 5.24); dark `--muted` min **5.65**;
  - light `--text`/`--text-secondary` min 15.82 / 6.90; dark 14.31 / 9.07;
  - light `--accent` min 6.35; dark 5.03; white on primary-bg 7.10 (light) / 5.70 (dark);
  - status fg light min 5.10 (success on accent-soft), wait 5.11; dark min 6.14 (info on hover); danger 5.78 / 7.80; info 6.75 / 6.14;
  - `--control-border` min **3.30** light (panel 3.70, bg 3.45) / **3.45** dark (panel 3.81, bg 4.14);
  - dots: neutral 3.79 (light), 3.71 (dark); info 4.32 / 4.67; wait/success/danger 5.10–9.51.
  - Decorative `--line` remains 1.23 / 1.26 (not used for primary control boundaries — see P3-B for the few leftovers).
- **Unit:** `src/components/contrast.test.ts` (7 tests within 286 total) parses the real `:root` / `:root[data-theme="dark"]` blocks and asserts every text token ≥4.5 on all 6 surfaces, white-on-primary ≥4.5, control-border ≥3 on all surfaces, all 5 dots ≥3 on all surfaces, pins the worst-case ratios (5.01/5.10/3.70/3.45/3.81/3.71/4.24/7.1/5.7) and requires ≥6 `var(--control-border)` usages. Meaningful, not tautological. 31 files / 286 tests passed in my run.
- **Live visual:** light (all routes) + dark (`/intelligence`, theme toggle): dark input border computed `rgb(112,117,138)` (`#70758A`), bg `rgb(16,17,20)`; `dark-1440-intelligence.png` reviewed — readable, calm.

### P2-4 — `/hunt-hypotheses` UUID/digest/SQL + squeezed status → **CLOSED**

- **Code:** `HuntHypothesisCardView.tsx:33-54` header = `<h2>` + one meta line (`technique · logSource · источник B · достоверность 2 · уверенность …`) + `StatusBadge` (no code); the whole AQL section (static-check, `hunt-aql-query`, backend note with inventory UUID + queryDigest, mapping table) moved into closed `TechnicalDetails` `hunt-card-aql-details` («Детали запроса: AQL, проверка и маппинг полей»), test ids stay in DOM. Status single-line CSS in `styles.css:2828-2834` (`overflow-wrap: normal; white-space: nowrap`) and card-head rules (`flex: 0 0 auto`).
- **Live (1440, 1 hypothesis in DB):** visible `hunt-hypothesis-card` innerText before opening: **no UUID, no 32+ hex, no `static-check`/`queryDigest`/`pinned approved inventory`, no `SELECT`**; card shows title + meta + «Предложена» + quotes («Проверено кодом», closed «Ревизия и digest цитаты») + closed AQL details + closed «Технические детали». `hunt-card-status` box **84×17px, one line** (was 49×44, two lines). Disclosure initially `open=false`; AQL query/static-check/mapping present in DOM; after opening summary: `open=true`, query visible, UUID/static-check/queryDigest appear inside the disclosure (screenshots `hypotheses-1440-closed.png` / `hypotheses-1440-open.png`).
- **Tests:** `m10-hunt-ui.spec.ts` diff adds before-open assertions (`status height < 30`, no UUID/32-hex/static-check/queryDigest/inventory in visible card text, disclosure closed) and opens it before the pre-existing AQL/quote/secret checks — no assertions removed.

### P2-5 — Copilot composer below the fold → **CLOSED**

- **Code:** `copilot.css:874-1100` (`.copilot-page` flex column `overflow:hidden`, `.copilot-layout` fills, `.copilot-sessions`/list scroll internally, `.copilot-thread` bounded, only `.copilot-messages` `overflow-y:auto; overscroll-behavior:contain`, `.copilot-composer { flex:0 0 auto }`), `CopilotThread.tsx:193-212` (pin-to-latest + `ResizeObserver`, cleaned up via `disconnect`), mobile rules `styles.css:4330-4583`.
- **Live at 1440×900 (4-message session with suggestion):** topbar `y=0..58`, sidebar visible `0..900`, thread header `y=172..237`, suggestion card `y=521..710` (fully visible), **composer `y=732..854` inside viewport**, Apply/Send row inside; only `.copilot-messages` scrolls (`461/640`, `scrollTop=179` = pinned to latest). Window locked (`scrollY=0`, doc 900/900).
- **Live at 360×800 (viewport resize only, no reload/scroll script):** topbar `y=0..109`, h1 `y=119`, thread header `y=338..462`, card `y=385..653`, **composer `y=673..790` inside 800**, Send `y=737..781`; only messages scroll (`177/770`, pinned); overflow 0; window locked. At 1440×700 the pin re-applies (`scrollTop=379`, composer bottom 654).
- **Fresh Playwright run (mine):** `m12-copilot.spec.ts` → **1 passed (20.1s)** on isolated DB `cyberjab_r2_copilot` (5433). In the PROPOSED state it asserts Apply/Discard fully inside 360×800 and 1440×900, composer inside viewport, window locked, topbar/sidebar/thread header visible, Apply primary / Send non-primary; after Apply it continues with the existing 360 no-overflow + composer/topbar checks. Caveat: my live screenshot `copilot-session-360.png` is the post-Apply state, so the PROPOSED Apply/Discard geometry proof is that passing spec (see P3-C for the clipped card top).

### P3-1 — ThemeToggle aria-label → **CLOSED**

- `ThemeToggle.tsx:19` now `aria-label={dark ? "Светлая тема" : "Тёмная тема"}`. Live: light `label="Тёмная тема" pressed=false title="Переключить на тёмную тему"` → click → dark `label="Светлая тема" pressed=true title="Переключить на светлую тему"` → reload → still `Светлая тема / pressed=true` → click → back. `ui-pass.spec.ts` asserts the same (including after reload).

## New P3 notes (advisory; do not block)

### P3-A — Mobile off-canvas menu: no keyboard focus move / trap

- **Files:** `apps/analyst-web/src/App.tsx:131-166,201-213,251-257`; `styles.css:4055-4080`.
- **Scenario (live, 360×800, keyboard only):** focus `mobile-nav-toggle`, press Enter → `aria-expanded=true`, panel visible, but `document.activeElement` stays on `mobile-nav-toggle`; `Tab` moves to `#org-selector` (topbar, behind the backdrop), not into the panel; `Shift+Tab` stays on the toggle. Links are reachable only by reverse-tabbing through the whole document. Escape, link click and backdrop click work. Touch/mouse path is fine.
- **Fix:** on open move focus to the first link (or close button) and trap `Tab`/`Shift+Tab` inside the panel; on close return focus to the toggle.

### P3-B — Remaining low-contrast borders on a secondary button and clickable cards

- **Files:** `styles.css:3053-3063` (`.copy-value__button { border:1px solid var(--line) }`, 1.23:1 light / 1.26:1 dark), `.intel-card` button border `:3465` (`--line`), disabled `.primary` (exempt, disabled).
- **Measured (live light, visible controls with border `rgb(231,231,236)`):** `/organizations` 1 (copy button), `/hunt-hypotheses` 4 (copy buttons inside opened disclosures), `/intelligence` 3 `.intel-card` button-cards; all primary/secondary/ghost buttons, inputs, selects, theme/menu toggles use `--control-border` (0 hits on `/agents`, `/hunt-reviews`, `/reports`, `/sessions`, `/feed`).
- **Fix (optional):** switch `.copy-value__button` (and optionally `.intel-card`) to `var(--control-border)`; text labels already identify these controls, so this is advisory.

### P3-C — 360 Copilot default pin clips the suggestion's meta **and first title line**; two manifest wording nits

- **Files:** `CopilotThread.tsx:201-212` (`pinToLatest` = `scrollTop = scrollHeight`), `docs/evidence/UI-redesign.md:155,37`, evidence `after/copilot-360.png`.
- **Observed:** at 360×800 the messages viewport starts at `y≈462`, the card top is `y=385` → 77px are scrolled out: the meta line (`Гипотеза охоты H1 ● …`) **and** the first line of the title are cut (the frame starts at «windows_sysmon: The loader executes…»). Apply/Discard and composer are visible and fully inside 800 (asserted by the passing `m12-copilot`), so the brief is met; manifest line 155 says only «the top meta line … may be scrolled», which understates it.
- **Second nit:** manifest line 37 says 360 topbar height 104px; my probe measured **109px** on every 360 route (org row + DEV row). Layout conclusion unaffected.
- **Fix (optional):** when the newest message carries a suggestion, pin to the suggestion card top instead of `scrollHeight`; correct the manifest wording to «meta line and first title line».

### P3-D — Cascade-override CSS layer (R1 P3-2) remains, accepted by Engineer

- `styles.css` now 4583 lines (override block still layered over base rules); no runtime defect found, all new boundaries use tokens. Accepted as advisory; consolidation can be scheduled separately.

## What I ran myself in R2 (fresh, candidate `b0bf511`)

| Check | Command / method | Exit | Result |
|---|---|---|---|
| Scope diff | `git diff --name-status 72c513f..HEAD` | — | only `apps/analyst-web/**` + `docs/**` (plus tracked `docs/UI-redesign-spec.md`) |
| Invariant diff | `git diff --stat 72c513f..HEAD -- contracts/analyst/openapi.json src/api/generated.ts src/api/hooks.ts src/api/client.ts backend scripts fixtures db package.json pnpm-lock.yaml apps/analyst-web/package.json` | — | `INVARIANT_DIFF_EMPTY=yes` (0 lines) |
| No new requests | diff grep `^\+.*(fetch(\|useQuery\|useMutation\|/api/\|axios)` in `src` | — | 0 hits |
| test-id / data-* | `git grep -o 'data-testid=…'` base vs HEAD | — | 454/454 base occurrences preserved; added `theme-toggle`, `reviews-page`, `mobile-nav-toggle`, `mobile-nav-backdrop`; all `data-*` preserved + `data-theme` |
| Unit | `pnpm --dir apps/analyst-web test` | **0** | 31 files / **286 tests** passed (incl. `contrast.test.ts`, 7 tests) |
| Build/typecheck | `pnpm --dir apps/analyst-web build` | **0** | built in 382ms; only pre-existing chunk-size advisory |
| Lint | `pnpm --dir apps/analyst-web lint` | **0** | clean |
| Playwright `m12-copilot.spec.ts` | isolated Postgres 127.0.0.1:5433 DB `cyberjab_r2_copilot`, ports 5173/8000 free at start | **0** | **1 passed (20.1s)**; log shows no port error |
| Playwright `ui-pass.spec.ts` (attempt) | DB `cyberjab_r2_ui` | invalid | Vite dev server was killed mid-run (`trace`: `ERR_CONNECTION_REFUSED` on `/src/App.tsx`, tail of `frontend.err.log`; an earlier attempt had the same). Steps before the kill (menu/locked-shell/theme) had passed; whole run **not counted**. A later attempt was not possible — Verifier held 5173/8000. |
| Playwright `m11-demo.spec.ts` (attempt) | DB `cyberjab_r2_m11` | invalid | `frontend.err.log`: `Error: Port 5173 is already in use` (Verifier); run talked to foreign servers, **not counted**. |
| Live probe (own, isolated) | backend 8010 + vite 5174 (temp config outside repo) + DB `cyberjab_r2_copilot`; `probe.mjs`, `probe4.mjs` | — | 16 paths × 1440/360, menu flow, hypotheses disclosure, Copilot session 1440/360/1440×700, Run selected, Hunt review, theme; results in `probe-results.json` / `probe4-results.json` |
| Evidence decode | System.Drawing over all `docs/evidence/**/after-*.png` + `before/*.png` | — | all 21 `ui-pass/after-*` light (lum 0.901–0.977) and correct sizes (12×1440×900, 9×360×800); 12 `ui-redesign/after/*` correct sizes, 11 light + `home-dark-1440` dark (0.084); 4 `before/*` dark 1440×900, **0 diff lines** vs `b15199e`; `ui-redesign/after/{copilot,review,run}-{1440,360}` SHA-256 equal to `ui-pass` counterparts |
| Tests → tracked docs | `git status --short` after my spec runs | — | empty; specs write only to `M1_ARTIFACTS_DIR` |

Environment caveat: Verifier was running its R2 suite concurrently on 5173/8000 during my session, which is why my `ui-pass`/`m11-demo` attempts were invalid. `m12-copilot`, unit/build/lint and all live probes are isolated and valid. Engineer reports `ui-pass` 1 passed (36.6s), `m11-demo` 2 passed, plus `m11-runtime.probe`, `m1-runtime`, `m10-hunt-ui`, `m10-demo`, `m13-cti-loop`, denylist 0 hits and API/JSON identity — I did not re-run those; Verifier R2 owns the full runtime gate.

## Evidence / tests audit (R2)

- **E2E diff `b15199e..HEAD` (516 lines) read in full:** only additions/strengthening — removal of `hideSidebarForMobileFold` (5 call sites) and `scrollIntoViewIfNeeded` at 360, replaced by `assertWindowLocked`, `assertNoHorizontalOverflow`, `assertLocatorInViewport` (without scrolling), `toBeInViewport({ratio:1})`, h1/card/composer/primary first-screen boxes, menu open/Escape/link behaviour, toggle aria-label, P2-4 visible-text checks. `m12-copilot`: old 360 Apply/Discard box checks replaced by `assertFullyInsideViewport` + `toBeInViewport` (stronger), plus composer/window checks; no SQL/audit/network assertion removed. `m11-demo`: adds locked-shell and first-screen assertions; only scripted action is resetting the inner pane to top after the two decisions for the post-decision empty-frame (manifest discloses it). `m10-hunt-ui`: adds before-open checks and opens `hunt-card-aql-details` before the existing AQL/secret checks.
- **Manifest (`docs/evidence/UI-redesign.md`) honesty:** before/after tables match decoded sizes and my live measurements (h1 117–119, sheet/run/composer first-screen, 4 groups/14 links, menu behaviour); known P3 section discloses the 360 suggestion top clip (understated, see P3-C), hidden codes, drawer primaries, order nondeterminism, cascade CSS. No injected-CSS frames remain. `after/copilot-1440.png` now shows topbar/sidebar/header/card/composer (same as `ui-pass/after-copilot-suggestion-1440.png`, byte-identical).
- **Logic untouched:** `src` diff since `b15199e` is App.tsx (nav state), ThemeToggle (aria), CopilotThread (scroll pin), HuntHypothesisCardView (disclosure/meta), IntelligencePage (h1), CSS, contrast test; since `72c513f` still presentation-only (no API/hook/contracts/backend changes).

## What remains unverified / relies on Engineer + Verifier

- My own green full Playwright set: only `m12-copilot.spec.ts` (plus unit/build/lint). `ui-pass.spec.ts` and `m11-demo.spec.ts` must be re-confirmed by Verifier R2 without port contention (Engineer's manifest reports both green; my live probe independently confirms their new assertions on the real UI).
- Full populated `/reviews` approval flow and H1→H2→H3 SQL/audit path after rework — Verifier R2.
- Denylist scan and API/JSON equality vs `72c513f` — taken from Engineer's manifest (not re-run; invariant diff is empty).
- Dark theme on every route (token contrast unit-pinned; I visually checked `/intelligence` dark + toggle/persistence).
- Merge to `main` — not performed; needs the owner's separate written GO after screenshots.

## R2 artifacts

- Committed screenshots (`docs/evidence/ui-redesign-review-r2/`): `mobile-360-home-default-top.png`, `mobile-360-menu-open.png`, `mobile-360-copilot-empty-default-top.png`, `mobile-360-run-empty-default-top.png`, `mobile-360-hunt-review-empty-default-top.png`, `copilot-session-1440.png`, `copilot-session-360.png`, `run-selected-1440.png`, `run-selected-360.png`, `hunt-review-1440.png`, `hunt-review-360.png`, `hypotheses-1440-closed.png`, `hypotheses-1440-open.png`, `dark-1440-intelligence.png`.
- Raw probe outputs/logs (not committed): `C:\Users\b.tole\AppData\Local\Temp\2\opencode\ui-redesign-review-r2-artifacts\` (`live\probe-results.json`, `live\probe4-results.json`, `run-m12b\`).
