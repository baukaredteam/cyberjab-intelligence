# UI-redesign — Monocode-inspired light pass (evidence manifest)

- **Date:** 2026-12-26
- **Branch:** `ui-redesign` (base `ui-pass @ 72c513f`; spec commit `e73f577`), pushed to `origin/ui-redesign`
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-redesign`
- **Scope:** presentation / IA only in `apps/analyst-web/src` + test/evidence updates in `apps/analyst-web/e2e`, `docs/evidence`. No changes in `backend/`, `contracts/`, `scripts/`, `fixtures/`, `db/`, migrations or seeds. No new npm dependencies, no external fonts/network calls, no new API calls.
- **Status:** implementation complete, unit/build/lint + 8 Playwright specs green, denylist 0 hits, API/JSON invariants checked. Independent Reviewer/Verifier pass and merge to `main` are **not** done (merge waits for the owner's separate written GO after screenshots).

## Commits

| Stage | SHA | Subject |
|---|---|---|
| Theme / shell / status | `c2ba52b` | feat(ui-redesign): light monochrome theme tokens, dark toggle and calm shell |
| Copilot | `b2c043c` | feat(ui-redesign): compact Copilot thread, suggestion card and composer |
| Review queues / Run / Intelligence | `8685923` | feat(ui-redesign): calm review queues, run summary and intelligence cards |
| Tests | `bbd4dde` | test(ui-redesign): adapt e2e to light theme, disclosures and compact threshold |
| Evidence screenshots | `0f1cbda` | docs(ui-redesign): refresh ui-pass screenshots on light theme and add before/after evidence |
| Shadow token fix (report cards) | `617156f` | fix(ui-redesign): use shadow token on intelligence cards |
| This manifest (+ compare tool/log) + final light screenshots | HEAD | docs(ui-redesign): add light redesign evidence manifest (`git log -1 --format=%H`) |

## What was implemented

- **Light default + dark toggle:** semantic tokens in `src/styles.css` (`--bg #F7F7F8`, `--side #FAFAFA`, `--panel/--card #FFFFFF`, `--line #E7E7EC`, `--line-strong #D4D4DC`, `--text #18181B`, `--text-secondary #52525B`, `--muted #71717A`, one accent `--accent #6D28D9`, `--accent-soft #F4F0FF`, `--accent-border #D9CDF7`, `--focus-ring #6D28D9`, `--shadow-card`, status fg/dot tokens, `--primary-bg`, `--on-accent`, `--user-bg/fg`, `--code-bg/fg`); `:root[data-theme="dark"]` overrides for the optional dark palette (`--bg #101114`, `--accent #9B7CFF`, primary fill `#7C3AED` for AA white text). `src/theme.ts` (pure `parseTheme` / `readStoredTheme` / `storeTheme` / `applyTheme`, localStorage key `cyberjab.theme`, SSR-safe), `ThemeToggle` in the topbar (`data-testid="theme-toggle"`, `aria-label="Тёмная тема"`, `aria-pressed`), early apply in `main.tsx`. No gradients/orbs, no external fonts/network.
- **Status discipline:** `StatusBadge` = 6px semantic dot + 12px transparent text (no pill/border/fill); `.status-code` stays in the DOM (sr-only) so `WAITING_HUMAN`, `PROPOSED`, etc. remain available to semantics/tests without visual noise. Legacy `.pill` / `.badge` / `.secondary-chip` restyled as dot+text; `data-testid`, `data-tone`, status mapping matrix unchanged. Destructive actions are ghost/neutral text; danger color only on hover/error. One accent primary per view (CSS + markup); drawer body `.primary` buttons are restyled secondary so the drawer footer CTA remains the single accent primary.
- **Shell:** 236px sidebar (`--side`, thin border, 4 groups, 11px quiet labels), 34px accent brand mark, flat nav items with `--accent-soft` + 3px accent bar for the active route; 58px topbar with compact org select, quiet DEV identity chips, theme toggle; wraps at 360 without overflow.
- **Copilot (`/copilot`, `/copilot/:id`):** compact header, quiet sessions column (flat rows, accent-soft active row + bar, quiet text filters, secondary "Новый диалог"), open assistant text on canvas, compact neutral user bubble, muted author/time. Long answers collapse at **>200 chars or >3 lines** (3-line clamp summary + `Показать полностью`, `aria-expanded`, full server text unchanged on expand; short/user messages never collapse). Tool calls remain one closed `<details data-testid="copilot-tool-calls">`; suggestion card is a white 16px card: meta line (kind + dot/text status + `T1059.001 · windows_sysmon`), title, primary «Применить», ghost «Отклонить», fields/AQL/table/static-check/digest inside closed «Детали предложения». Composer = rounded white box, borderless textarea, quiet ghost agent select, compact send; `Что умеет: …` and counter removed from the visible row (counter + capability list kept `sr-only` in DOM, `maxlength=4000`, `title` counter); send is secondary while an applyable suggestion is on screen, primary otherwise. Empty state: 3 chips (`relevance`, `поля`, `AQL`).
- **Review queues (`/hunt-reviews`, `/reviews`):** quiet tabs, flat queue rows with separators (active = accent-soft + 3px accent bar), row = 2–3-line statement + one meta line (`T1059.001 · windows_sysmon · уверенность Низкая · harness H1`), no filled badges and no duplicate status. Sheet = title + one meta line (with `hunt-review-status` dot/text) + primary «Принять» + ghost «На доработку» + ghost/danger-text «Отклонить»; «Открыть карточку» is a quiet accent link. Note/customer/asset fields live in closed `<details data-testid="hunt-review-note-details">` «Комментарий и привязка» (test IDs preserved). `harness-origin-note` is a closed disclosure «Источник, автор и digest» (run link, artifact id/digest, author/reviewer, self-review/403 text inside). `/reviews`: same flat queue + sheet, rationale + digest in closed disclosures (`review-comment-details`, `review-technical-details`), primary «Утвердить», ghosts «Нужны изменения» / «Отклонить».
- **Run (`/run`):** report-title `<h2>` + one meta line (`H1 · Ревью гипотез · ● Ждёт ревью · Этапов: 5 из 20 · Инструментов: 15 из 60`); `harness-run-status` keeps human label + hidden code, `harness-run-stage` keeps `H1 · Ревью гипотез`. Primary «Перейти к ревью» in WAITING_HUMAN; ghost «Отменить run» (no red border), ghost «Спросить Copilot»; «Запустить run» is secondary when a run is selected and primary only when no run is selected. Closed «Детали выполнения» and «Технические детали» keep all stages/gates/artifacts/events/IDs; inside — quiet vertical stepper, plain gate rows, artifact rows, no filled pills. «Термины и правила» stays a quiet disclosure in the page head.
- **Home `/` → `/intelligence` and other routes:** airy white report cards (title + one meta line with dot/text outcome + 1-line summary, no filled `СООТВЕТСТВИЕ` pill); drawer uses white sheet, quiet factor rows (dot/state text), quiet limitations, styled form controls and a single footer primary; `Требует контекста` is a quiet `<details>` text row. Global overrides restyle `.page`, cards/panels, tables, forms, notes, errors, empty states, and the 14 routes in light theme (only token definitions contain hex/rgb values; CSS override blocks use variables). All routes and `/work` still mount; `App.test` route matrix unchanged.
- **Tests adapted only for visibility/text/threshold/theme:** e2e that fill `hunt-review-note` / `review-rationale` now open the required disclosure first (`m1-runtime`, `m10-demo`, `m10-hunt-ui`, `m11-demo`, `m11-runtime.probe`); `ui-pass.spec.ts` checks 3 Copilot empty-state chips, light default/dark toggle/persist + home card styles; `m12-copilot.spec.ts` unchanged in assertions (passes with the 200-char threshold). No SQL/audit/network/functional assertions removed.

## Before / after screenshots

All screenshots are viewport captures (no full-page stretch), 1440×900 or 360×800, verified from PNG headers.

**Before** = clean `git archive 72c513f` in `C:\Users\b.tole\AppData\Local\Temp\2\opencode\base-72c513f` (dark SOC console, base `ui-pass`), captured with the base `m12-copilot`/`m11-demo` specs and a tiny temporary home-capture spec on a freshly prepared DB (`EXPECTED_HEAD=0048`). The `ui-tour/screenshots` referenced in the brief are not present in this branch.

| File | Size | State |
|---|---|---|
| `before/before-home.png` | 1440×900 | Base 72c513f dark `/intelligence` home (filled `СООТВЕТСТВИЕ` pill, uppercase nav/eyebrows) |
| `before/before-copilot.png` | 1440×900 | Base dark `/copilot` session with suggestion card (pill badges, dark composer row) |
| `before/before-review.png` | 1440×900 | Base dark `/hunt-reviews` with selected hypothesis card |
| `before/before-run.png` | 1440×900 | Base dark `/run` at H1 WAITING_HUMAN (extra reference) |

**After** = light theme from the final green runs in this worktree (`EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` before each spec; artifacts under `C:\Users\b.tole\AppData\Local\Temp\2\opencode\ui-redesign-artifacts\final-*`).

| File | Size | State / source |
|---|---|---|
| `after/home-1440.png` | 1440×900 | Light `/` → `/intelligence`: white report card, dot+text outcome, 1-line summary, quiet «Требует контекста» (`final-ui-pass`) |
| `after/home-360.png` | 360×800 | Same home at 360 (sidebar folded out of frame after reload + no-overflow check) |
| `after/home-dark-1440.png` | 1440×900 | Optional dark theme after toggle + reload, persisted via `cyberjab.theme` |
| `after/copilot-1440.png` | 1440×900 | `/copilot` session with long answers collapsed, generator suggestion card (primary «Применить», ghost «Отклонить»), compact composer (`final-m12-copilot`) |
| `after/copilot-360.png` | 360×800 | Same suggestion at 360, Apply/Discard inside viewport, no horizontal overflow |
| `after/copilot-answer-expanded-1440.png` | 1440×900 | Assistant answer expanded via «Показать полностью» (full text, toggle «Свернуть») |
| `after/copilot-empty-1440.png` | 1440×900 | Copilot empty state with 3 chips + compact composer (no visible «Что умеет», no counter) |
| `after/review-1440.png` | 1440×900 | `/hunt-reviews` selected hypothesis: flat queue, meta line, primary «Принять», ghosts, closed «Комментарий и привязка» and «Источник, автор и digest» (`final-m11-demo`) |
| `after/review-360.png` | 360×800 | Same hunt review sheet at 360, no horizontal overflow |
| `after/review-origin-open-1440.png` | 1440×900 | Origin disclosure opened (author/reviewer/artifact/digest inside) |
| `after/run-1440.png` | 1440×900 | `/run` H1 WAITING_HUMAN: report title + one meta line, one primary «Перейти к ревью», ghost cancel/Copilot, closed details |
| `after/run-360.png` | 360×800 | Same Run summary at 360, single visible primary |

**Refreshed `docs/evidence/ui-pass/after-*.png` (all 21 files, light theme):** sidebar 1440/360; run empty 1440/360; run H1 default 1440/360 + details-open 1440; copilot empty 1440/360; copilot session compact 1440; copilot answer expanded 1440; copilot suggestion 1440/360; hunt review empty 1440/360; hunt review selected 1440/360; hunt review origin-open 1440; organizations ID open 1440; reports empty 1440/360. Sources: `final-ui-pass`, `final-m12-copilot`, `final-m11-demo`. `docs/evidence/UI-pass-implement.md` carries a note that these images were refreshed on light theme while `before-*.png` and prose remain UI-pass history.

## Verification (fresh runs in this worktree)

DB: disposable PostgreSQL `cyberjab_test`, `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` before **each** Playwright spec (prepare exit 0 every time). Artifacts: `C:\Users\b.tole\AppData\Local\Temp\2\opencode\ui-redesign-artifacts\final-*` (outside tracked docs; tests never write tracked docs).

| Check | Command | Exit | Result |
|---|---|---|---|
| Unit tests | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 30 passed (30)`, `Tests 279 passed (279)` |
| Build / typecheck | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` → `✓ built in 417ms` final run (only existing chunk-size advisory) |
| Lint | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` → 0 errors / 0 warnings |
| Playwright `ui-pass.spec.ts` | `pnpm --dir apps/analyst-web exec playwright test e2e/ui-pass.spec.ts` | **0** | `1 passed (21.0s)` (incl. new light-default/dark-toggle/persist and home light-card checks; final re-run after `617156f`) |
| Playwright `m12-copilot.spec.ts` | `... e2e/m12-copilot.spec.ts` | **0** | `1 passed` (suggestion markup/Apply primary/send non-primary/360/network artifacts) |
| Playwright `m11-demo.spec.ts` | `... e2e/m11-demo.spec.ts` | **0** | `2 passed (37.8s)` (full H1/H2/H3 run + OpenAPI byte-stable test) |
| Playwright `m11-runtime.probe.spec.ts` | `... e2e/m11-runtime.probe.spec.ts` | **0** | `2 passed (24.8s)` |
| Playwright `m1-runtime.spec.ts` | `... e2e/m1-runtime.spec.ts` | **0** | `1 passed (26.6s)` |
| Playwright `m10-hunt-ui.spec.ts` | `... e2e/m10-hunt-ui.spec.ts` | **0** | `5 passed (26.6s)` |
| Playwright `m10-demo.spec.ts` | `... e2e/m10-demo.spec.ts` (re-run after neutral synthetic host/comment edit) | **0** | `3 passed (23.5s)` |
| Playwright `m13-cti-loop.spec.ts` | `... e2e/m13-cti-loop.spec.ts` | **0** | `2 passed (20.7s)` |
| Denylist | `DENYLIST_FILE=<main repo .denylist-terms> node scripts/denylist-scan.mjs --require-all apps/analyst-web/src apps/analyst-web/e2e` | **0** | `DENYLIST PASS: 0 hits; 5 term(s) across 127 text file(s)` (`terms_loaded: 5`, `total_hits: 0`, `missing_targets: []`) |
| API contract invariant | `git diff 72c513f..HEAD -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts apps/analyst-web/src/api/hooks.ts apps/analyst-web/src/api/client.ts` | — | empty (0 lines); `backend/`, `contracts/`, `scripts/`, `fixtures/`, `db/`, `package.json`, `pnpm-lock.yaml` untouched |

**Denylist note:** base `72c513f` already had 2 hits of a denylisted term (term index 0) in `apps/analyst-web/e2e/m10-demo.spec.ts` — a prose comment and a synthetic `.example` MCP URL. Both were replaced with neutral wording (`external MCP token`, `https://intel.synthetic.example/...`); no assertion/SQL/audit check was changed. The scanner output never printed terms; terms are loaded only through `DENYLIST_FILE`.

**API / JSON vs base `72c513f`** (method adapted from Verifier R2 `compare-network.mjs`; script + log in this folder: `compare-network.mjs`, `api-compare.log`):

| Artifact | Base vs final |
|---|---|
| `m12-ui/network.json` | **identical** after UUID normalization (`copilotPaths` 5 paths, `externalRequests: []`, `apiRequestCount: 31`) |
| `m12-copilot/api-json/*` | **17/17 identical** after normalizing UUIDs, timestamps, 32+ hex digests and volatile headers (`date`, `x-request-id`, `content-length`) |
| `m11-demo/network.log` | **134 vs 134 calls**, normalized multiset diffs: **none**; non-`/api` requests identical; call order differs only nondeterministically (timestamps/async polling) |
| `m11-demo/api-json/*` | **4/5 identical** normalized; `m11-08-own-timeline.json` differs only in the order of the two synthetic hypotheses (artifact indices 4/6 and section order): decisions are identical — `T1059.001` ACCEPTED, `T1053.005` REJECTED (`HUMAN_ACCEPTED`/`HUMAN_REJECTED`), same counts/IDs set; ordering comes from queue/generation order, not presentation |

**Route coverage:** a temporary (deleted, uncommitted) Playwright tour loaded all 14 nav routes + `/work` in light theme at 1440×900 and 360×800: all mounted, no `data-theme="dark"`, no horizontal overflow; screenshots visually reviewed for Organizations, Agent Studio, Feed, Hypotheses, Reports, Onboarding. Console 403/404 messages seen only for routes whose seeded baseline lacks optional data (expected API responses, not layout/script defects). `/reviews` empty/denied flows were exercised by `m1-runtime`; `/reviews` approval flow passed `m1-runtime` with the new comment disclosure.

## Known P3 / notes

- **P3 — hidden machine codes:** `.status-code` is kept in the DOM but visually hidden (sr-only) so cards stay calm; `harness-run-status` still contains the human status and code, `harness-run-stage` still contains `H1 · Ревью гипотез`, and all `data-testid`/`data-*` are preserved.
- **P3 — sr-only composer capabilities:** `copilot-composer-hint` and `copilot-input-count` remain in the DOM for a11y/tests (`li` list, `n / 4000`, `maxlength=4000`) but are visually hidden; `Что умеет:` text and visible counter were removed from the composer row.
- **P3 — compact threshold:** Copilot collapse threshold is 200 chars / >3 lines (was 240 / >4; spec ~200). Generator reply and the explain-relevance reply still collapse; full text is unchanged on expand.
- **P3 — drawer primaries:** `IntelligencePage` keeps `.primary` class names in the DOM for its body CTAs, but CSS in `.drawer__body` renders them as secondary so only the drawer footer CTA is accent-filled per view.
- **P3 — hypothesis order nondeterminism:** one m11 API artifact (`m11-08-own-timeline.json`) differs from base only by the generation/queue order of two synthetic hypotheses; decisions/status/counts are identical (details above).
- **P3 — base denylist hits:** the two pre-existing hits in base `m10-demo.spec.ts` were neutralized (comment + synthetic URL); no test behavior changed.
- **P3 — dark theme contrast:** token choices target AA (muted `#71717A` on `#FFFFFF` ≈ 4.8:1; accent `#6D28D9` on white ≈ 7.1:1; white on primary `#6D28D9` ≈ 7.1:1; dark primary fill `#7C3AED` with white ≈ 5.7:1); dark-mode appearance was checked by screenshot only, not by an automated contrast audit.
- **P3 — `ui-pass.spec.ts` home step** assumes the m3 prepared baseline has at least one intel card (it does: `macOS credential stealer campaign`); it is a seeded-DB test, not a production assumption.
- **P3 — historical UI-pass captions:** `docs/evidence/UI-pass-implement.md` still describes the original dark UI-pass screenshots; the refreshed `after-*.png` are light, as noted at the top of that file.

## Not run / unverified

- Independent **Reviewer** UX/regression review and **Verifier** runtime smoke of this branch are pending.
- **Merge to `main` / push there** — not performed; requires the owner's separate written GO after reviewing screenshots.
- Deploy/release, live QRadar/Threadlinqs/LLM/Vault/PII paths — not exercised (out of scope).
- Full all-spec Playwright suite in one process / remaining specs (`m2-customer-knowledge`, `m6-r4-commit-before-response`, `m7-feed-onboarding-agents`, `m9-06-ui`) — not run in this pass; only the 8 specs listed above were run fresh.
- 360px pixel review of the non-primary routes — overflow was checked by the temporary tour, but only the three key screens + empty states have curated 360 frames.
- Dark theme was exercised by the toggle/persistence step and one screenshot; not every route was visually reviewed in dark.
