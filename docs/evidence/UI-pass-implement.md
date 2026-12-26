# UI-pass — implementation evidence (UI-01…UI-06)

- **Date:** 2026-12-26
- **Branch:** `ui-pass` → pushed to `origin/ui-pass`
- **Base:** `main @ 2c2edf5` (M13 loop closure); UI-pass docs commits `4b3d65d`, `deeaf75` on top
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-pass`
- **Scope:** presentation / IA only in `apps/analyst-web` + `docs/evidence/ui-pass`; **no changes** in `backend/`, `contracts/`, `scripts/`, `fixtures/`, migrations or seeds (`git diff --name-only 2c2edf5..HEAD -- backend contracts scripts fixtures` is empty). No new npm dependencies, no new API calls.
- **Status:** implementation complete; vitest/build/lint and all required Playwright specs green. Evidence commit with this file follows `e4b3108`; Reviewer (UX/regression) and Verifier (runtime smoke) are still pending, merge to `main` not performed.

## Commits (atomic, in required order)

| Ticket | SHA | Subject |
|---|---|---|
| UI-01 | `8e1e293` | feat(ui-01): group sidebar navigation and hide ops |
| UI-05 | `5f06f8e` | feat(ui-05): semantic tokens and single status badges |
| UI-03 | `7378bf1` | feat(ui-03): hide identifiers behind technical details with copy |
| UI-02 | `d7843ee` | feat(ui-02): run summary with one primary action and collapsed details |
| UI-04 | `b5b2d40` | feat(ui-04): compact copilot answers and two-layer suggestion cards |
| UI-06 | `c51302f` | feat(ui-06): compact empty states with hint chips |
| Tests + screenshots | `e4b3108` | test(ui-pass): add UI-pass checks and 1440/360 evidence screenshots |

## What was implemented

- **UI-01** — `NAV_GROUPS` in `src/App.tsx`: 4 groups (Работа / Расследование / Клиенты / Агенты), 14 `NavLink` routes, `/ops` and `not in M1` removed from DOM; `<section aria-labelledby>` + `<ul>` groups; active item uses neutral raised background + 3px accent stripe; no badges; mobile wrap with 44px targets.
- **UI-05** — semantic tokens in `src/styles.css` (`--surface-*`, `--border-*`, `--text-*`, `--accent: #6b4fe0` for contrast, `--status-*`, `--focus-ring`); `src/components/status.ts` pure mappings (Run/Hunt/Copilot suggestion/Gates/Artifact/Agent/Session/Hypothesis/Review queue/Feedback) and `StatusBadge.tsx` (human label in semantic pill, machine code beside it as `.status-code`); one primary status badge per entity; purple reserved for CTA/active/focus; gradients/orbs removed from Copilot/review panels; legacy `.pill--*` mapped to semantic tones (no purple “unknown”); `prefers-reduced-motion` and global `:focus-visible` added.
- **UI-03** — new `TechnicalDetails.tsx` (native `<details>`, closed by default, keyboard accessible) and `CopyValue.tsx` (Clipboard API + textarea/execCommand fallback, `aria-label="Скопировать …"`, `role="status"` “Скопировано”/“Не удалось скопировать” for ~1.8 s, no console throws). Applied to Hunt review origin (visible summary + run link; author/reviewer/artifact id/digest/self-review text in disclosure), Hunt hypothesis card/quote metadata, Reviews drawer, Reports (visible «Источники: отчёт · матч» + disclosure with full refs and digest copy), Organizations header id, Profile/PIR/Inventory digests, Agents/Agent Studio/Sessions ids/digests, H2/H3 panels (author, reviewer, artifact refs, memory candidate source refs).
- **UI-02** — Run summary: report title heading (`harness-run-title`), one `StatusBadge` (`harness-run-status` = human status + code), stage line `H1 · Ревью гипотез` (`harness-run-stage`), human budget line, IDs/trigger/idempotency key in closed «Технические детали». Primary CTA helpers `runPrimaryAction` / `advanceLabel` / `nextStepText` in `src/features/harness/labels.ts`: WAITING_HUMAN H1/H2/H3 → «Перейти к ревью»; RUNNING S0–S4/S7 → advance with human verb; S6 → outcome form submit only; terminal → no primary. Old yellow human banner removed; one "Что дальше" line. `harness-terminology` moved into closed `<details>`; `HarnessRunDetails` wraps `harness-timeline` in closed `<details data-testid="harness-details">` with summary «Детали выполнения · N этапов · M артефактов»; stages rendered as compact vertical rail with H-gates separated; gates as semantic badges; artifact id/digest in nested disclosure; events in nested closed disclosure; S0 pins technical IDs in disclosure. H3 accept button is secondary on Run page (primary remains «Перейти к ревью»), primary in H3 review tab.
- **UI-04** — Copilot header without M12/0 LLM pills; eyebrow «Диалог»; one neutral context chip + short retention (`180 дней · до ДД.ММ.ГГГГ`); assistant long replies (>240 chars or >4 lines) show a gist (hypothesis sentence when present, otherwise first sentences up to ~220 chars) and «Показать полностью» (`aria-expanded`, `copilot-message-toggle`) revealing unchanged server text (full text kept in DOM hidden); short/user messages unchanged. Author/version muted. Tool calls single `<details>` «Инструменты · N», digests in nested disclosure with copy; suggestion card two layers (human type, status, summary with «PowerShell» for HUNT_HYPOTHESIS, Apply primary / Discard secondary, result line; fields/AQL/table/static-check/digest inside «Детали предложения»); composer placeholder «Спросите Copilot…», compact capability chips, send button secondary while an applyable suggestion is present; session rows without digest/id, «Новый диалог» secondary, active row neutral with accent stripe.
- **UI-06** — `EmptyState` now supports `chips` (non-interactive `<li>`, wrap) and at most one optional action; compact ≤560px. Short copy + chips applied to Copilot (empty/session/session list), Run (empty list / no selection), Hunt review H1/H2/H3, Analysis review, Reports, Hypotheses, Feed, Hunt hypotheses, Agents, Agent Studio, Sessions, Onboarding; intro walls shortened. Reports empty copy changed and `ReportsPage.test.tsx` updated accordingly.

## Test contract preserved / adapted

- All listed `data-testid` / `data-*` attributes remain in DOM (`harness-run-summary[data-run-id]`, `harness-run-status`, `harness-run-stage`, `harness-timeline`, `harness-terminology`, `harness-stage-item`, `harness-gate-item`, `harness-artifact-item`, `harness-event-item`, `harness-origin-note`, `harness-origin-run-link`, `harness-origin-author`, `harness-origin-reviewer`, `hunt-review-*`, `copilot-*`, `deliverable-*`, etc.).
- E2E adaptations only where visibility/text changed:
  - `m1-runtime.spec.ts`: nav link «На ревью» → «Ревью анализа».
  - `m11-demo.spec.ts` / `m11-runtime.probe.spec.ts`: open `harness-details` before checking visible `harness-stage-item`; added pre-open assertions (details closed, timeline not visible, no UUID/digest in summary `innerText`, «Ждёт ревью» + `WAITING_HUMAN`, one visible `.primary`); origin disclosure opened before visibility check with pre-open `innerText` UUID/digest absence; 1440 viewport for screenshots; no step/SQL/audit removed.
  - `m12-copilot.spec.ts`: added compact-answer toggle checks (first reply expands to «Источник:»; generator reply collapsed hides `idempotency`, expands to full text with `WAITING_HUMAN`), suggestion details closed and Apply primary while send is not primary, 1440 screenshot; all original checks kept.
  - `m13-cti-loop.spec.ts`: Reports refs checked after opening `deliverable-refs-details`; added visible sources summary and pre-open absence of digest/revision id; exact ref-line assertions kept.
  - `m10-hunt-ui.spec.ts` / `m10-demo.spec.ts`: status label «На рассмотрении» → «Предложена»; `/hunt-reviews` heading «Очередь на ревью» → «Ревью охоты».
- New `e2e/ui-pass.spec.ts`: 4 nav groups/14 links/no `/ops`/no `not in M1`/no `.nav-badge` at 1440 & 360; chips are not buttons; empty states for Run/Copilot/Hunt review/Reports with 2–4 chips; Organizations/Sessions `innerText` has no UUID/full digest before disclosure; organization ID details opens with keyboard Enter, copy button copies exact full UUID to clipboard and announces «Скопировано»; zero page/console errors.
- New unit tests: `src/components/status.test.tsx` (mapping matrix, badge discipline, tokens/reduced-motion/focus static checks), `src/components/disclosure.test.tsx` (TechnicalDetails closed/default; CopyValue clipboard success, fallback, rejection fallback, error paths), `src/features/harness/runControls.test.tsx` (primary action matrix, advance verbs, summary/stage/budget, closed details + DOM retention), `src/components/states.test.tsx` (title/hint/chips/non-interactive/action/hint ≤120), plus new Copilot compact/summary/details/session tests in `CopilotViews.test.tsx`.

## Final verification (fresh runs, current HEAD before evidence commit)

All commands run from the worktree root. Disposable DB re-prepared before each Playwright spec with `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` (exit 0 every time).

| Check | Command | Exit | Result |
|---|---|---|---|
| Vitest | `pnpm --dir apps/analyst-web test` | **0** | 29 files, **272 tests passed** (`272 passed (272)`) |
| Build/typecheck | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` → `✓ built in 1.48s` (only existing chunk-size advisory) |
| Lint | `pnpm --dir apps/analyst-web lint` | **0** | eslint clean, 0 errors |
| Playwright m1-runtime | `pnpm --dir apps/analyst-web exec playwright test e2e/m1-runtime.spec.ts` | **0** | `1 passed (24.4s)` |
| Playwright m11-demo | `... e2e/m11-demo.spec.ts` | **0** | `2 passed (38.7s)` (M11-08 Run/H1/H2/H3/outcome/report + OpenAPI/additive gate) |
| Playwright m11-runtime.probe | `... e2e/m11-runtime.probe.spec.ts` | **0** | `2 passed (22.8s)` (hygiene/gates/360 + deferred H3) |
| Playwright m12-copilot | `... e2e/m12-copilot.spec.ts` | **0** | `1 passed (18.1s)` |
| Playwright m13-cti-loop | `... e2e/m13-cti-loop.spec.ts` | **0** | `2 passed (18.9s)` |
| Playwright ui-pass (new) | `... e2e/ui-pass.spec.ts` | **0** | `1 passed (15.7s)` |
| Playwright m10-hunt-ui (adapted) | `... e2e/m10-hunt-ui.spec.ts` | **0** | `5 passed (25.8s)` |
| Playwright m10-demo (adapted) | `... e2e/m10-demo.spec.ts` | **0** | `3 passed (22.2s)` |

Not run in this pass: backend pytest/SQL probes (no backend/contract changes), full all-spec Playwright run in a single process, Reviewer/Verifier reviews.

## Screenshots (`docs/evidence/ui-pass/`)

Before (from `ui-tour/screenshots`, 1440): `before-copilot-1440.png`, `before-hunt-reviews-1440.png`, `before-run-1440.png`, `before-reports-1440.png`.

After:
- Sidebar: `after-sidebar-1440.png`, `after-sidebar-360.png`
- Run empty: `after-run-empty-1440.png`, `after-run-empty-360.png`
- Reports empty: `after-reports-empty-1440.png`, `after-reports-empty-360.png`
- Hunt review empty: `after-hunt-review-empty-1440.png`, `after-hunt-review-empty-360.png`
- Copilot empty: `after-copilot-empty-1440.png`
- Organizations ID disclosure open: `after-organizations-id-open-1440.png`
- Run H1: `after-run-h1-1440.png` (1440×900), `after-run-h1-360.png` (360×800), `after-run-h1-details-open-1440.png`
- Hunt review H1 (selected card, origin disclosure open): `after-hunt-review-1440.png`, `after-hunt-review-360.png`
- Copilot report session / session+suggestion: `after-copilot-report-session-1440.png`, `after-copilot-session-1440.png`, `after-copilot-session-360.png`

## Known risks / advisory (no P0/P1 known)

- **P3 — compact threshold:** Copilot collapse threshold is 240 chars (spec said ~280) so the single-line generator reply (~260 chars including the 64-char idempotency key) collapses and its gist is the hypothesis sentence; short messages stay uncollapsed.
- **P3 — legacy hex in untouched CSS:** pre-existing hex values remain in CSS blocks outside this pass; every changed/added block uses tokens, and the static test pins the semantic tokens/reduced-motion/focus rules. No purple is used for unknown/wait in status tokens.
- **P3 — pluralization:** Run details summary uses the fixed wording «N этапов · M артефактов» per spec; counts are data-derived (touched/current stages and artifact count).
- **P3 — H3 panel on Run:** `HarnessReportDraftPanel` receive `primaryAction={false}` on the Run page so «Перейти к ревью» stays the single primary; in the H3 review tab the accept button remains primary. Presentation-only prop; no decision logic changed.
- **P3 — modal-less disclosures:** hidden technical values remain in DOM inside native `<details>` (required for test IDs/`toContainText`); they are not visible in the primary flow until opened (`innerText` checks in new Playwright steps prove it).
- **P3 — UI-pass spec uses baseline seed only:** populated Run H1 / Hunt review / Copilot screenshots come from the passing `m11-demo` and `m12-copilot` runs (their own seeded data), while `ui-pass.spec.ts` covers static/empty/copy/organization/sessions states on the seeded baseline.
- **Unverified here:** live Reviewer UX/regression review, Verifier smoke, merge to `main` (requires separate written GO), deploy/release (not performed).
