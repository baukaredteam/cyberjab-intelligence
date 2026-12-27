# UI-pass — implementation evidence (UI-01…UI-06) + evidence REWORK

> **2026-12-26 · ui-redesign:** все файлы `after-*.png` в `docs/evidence/ui-pass/` перезаписаны свежими viewport-кадрами **светлой темы** из ветки `ui-redesign` (от `ui-pass @ 72c513f`); см. `docs/evidence/UI-redesign.md`. Файлы `before-*.png` и текстовые описания ниже относятся к исходному проходу UI-pass (тёмная тема 72c513f) и сохранены как история.

- **Date:** 2026-12-26
- **Branch:** `ui-pass` → pushed to `origin/ui-pass`
- **Base:** `main @ 2c2edf5` (M13 loop closure); UI-pass docs commits `4b3d65d`, `deeaf75`
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-pass`
- **Scope:** presentation / IA only in `apps/analyst-web` + `docs/evidence/ui-pass`; **no changes** in `backend/`, `contracts/`, `scripts/`, `fixtures/`, migrations or seeds. No new npm dependencies, no new API calls.
- **Rework:** evidence/tests only after Reviewer FAIL P2=3 (evidence accuracy, tracked-doc writes, missing H1-default assertion). **Production code is unchanged since `dfafbe9`**; the rework commit is `71284ba` plus this documentation commit.
- **Status:** implementation complete; Reviewer found no UX/code defects (P0/P1/P2=0 for code, P2 evidence issues addressed here); Verifier READY P0–P2=0. Reviewer/Verifier re-check of this evidence rework is pending; merge to `main` not performed.

## Commits

| Ticket | SHA | Subject |
|---|---|---|
| UI-01 | `8e1e293` | feat(ui-01): group sidebar navigation and hide ops |
| UI-05 | `5f06f8e` | feat(ui-05): semantic tokens and single status badges |
| UI-03 | `7378bf1` | feat(ui-03): hide identifiers behind technical details with copy |
| UI-02 | `d7843ee` | feat(ui-02): run summary with one primary action and collapsed details |
| UI-04 | `b5b2d40` | feat(ui-04): compact copilot answers and two-layer suggestion cards |
| UI-06 | `c51302f` | feat(ui-06): compact empty states with hint chips |
| Tests + first screenshots | `e4b3108` | test(ui-pass): add UI-pass checks and 1440/360 evidence screenshots |
| Evidence doc (initial) | `dddc06d`, `dfafbe9` | docs(ui-pass): record implementation evidence … / refresh empty-state screenshots |
| **Evidence REWORK (tests + curated screenshots)** | **`71284ba`** | **test(ui-pass): capture default-state evidence without writing tracked docs** |
| Evidence doc manifest (this file) | follow-up commit after `71284ba` | docs(ui-pass): refresh evidence manifest and rework results |

## What was implemented (production, unchanged in rework)

- **UI-01** — `NAV_GROUPS` in `src/App.tsx`: 4 groups (Работа / Расследование / Клиенты / Агенты), 14 `NavLink` routes, `/ops` and `not in M1` removed from DOM; `<section aria-labelledby>` + `<ul>` groups; active item uses neutral raised background + 3px accent stripe; no badges; mobile wrap with 44px targets.
- **UI-05** — semantic tokens in `src/styles.css` (`--surface-*`, `--border-*`, `--text-*`, `--accent: #6b4fe0` for contrast, `--status-*`, `--focus-ring`); `src/components/status.ts` pure mappings and `StatusBadge.tsx` (human label in semantic pill, machine code beside it as `.status-code`); one primary status badge per entity; purple reserved for CTA/active/focus; gradients/orbs removed from Copilot/review panels; legacy `.pill--*` mapped to semantic tones; `prefers-reduced-motion` and global `:focus-visible` added.
- **UI-03** — `TechnicalDetails.tsx` (native `<details>`, closed by default, keyboard accessible) and `CopyValue.tsx` (Clipboard API + textarea/execCommand fallback, `aria-label="Скопировать …"`, `role="status"` «Скопировано»/«Не удалось скопировать» ~1.8 s, no console throws). Applied to Hunt review origin (visible summary + run link; author/reviewer/artifact id/digest/self-review text in disclosure), Hunt hypothesis card/quote metadata, Reviews drawer, Reports (visible «Источники: отчёт · матч» + disclosure with full refs and digest copy), Organizations header id, Profile/PIR/Inventory digests, Agents/Agent Studio/Sessions ids/digests, H2/H3 panels.
- **UI-02** — Run summary: report title heading (`harness-run-title`), one `StatusBadge` (`harness-run-status` = human status + code), stage line `H1 · Ревью гипотез` (`harness-run-stage`), human budget line, IDs/trigger/idempotency key in closed «Технические детали». Primary CTA helpers `runPrimaryAction` / `advanceLabel` / `nextStepText` in `src/features/harness/labels.ts`: WAITING_HUMAN H1/H2/H3 → «Перейти к ревью»; RUNNING S0–S4/S7 → advance; S6 → outcome form submit only; terminal → no primary. Yellow human banner removed; one «Что дальше» line. `harness-terminology` in closed `<details>`; `HarnessRunDetails` wraps `harness-timeline` in closed `<details data-testid="harness-details">`; vertical stage rail with H-gates separated; gates as semantic badges; artifact id/digest in nested disclosure; events in nested closed disclosure; S0 pins technical IDs in disclosure. H3 accept is secondary on Run page (primary is «Перейти к ревью») and primary in H3 review tab.
- **UI-04** — Copilot header without M12/0 LLM pills; eyebrow «Диалог»; one neutral context chip + short retention; assistant replies >240 chars or >4 lines show gist (hypothesis sentence when present, otherwise first sentences) + «Показать полностью» (`aria-expanded`, `copilot-message-toggle`) revealing unchanged server text; short/user messages unchanged; author/version muted; tool calls single `<details>` «Инструменты · N» with digest copy in nested disclosure; suggestion card two layers (type, status, summary with «PowerShell», Apply primary / Discard secondary, result line; fields/AQL/table/static-check/digest inside «Детали предложения»); composer placeholder «Спросите Copilot…», compact capability chips, send secondary while an applyable suggestion is present; session rows without digest/id, «Новый диалог» secondary.
- **UI-06** — `EmptyState` supports `chips` (non-interactive `<li>`, wrap) and at most one optional action; compact ≤560px. Short copy + chips on Copilot, Run, Hunt review H1/H2/H3, Analysis review, Reports, Hypotheses, Feed, Hunt hypotheses, Agents, Agent Studio, Sessions, Onboarding.

## Rework changes (tests/evidence only, `71284ba`)

1. **`e2e/ui-pass.spec.ts`** no longer writes tracked files: screenshots go to `test-results/<runId>/ui-pass-shots/` (via `artifactsDir`, outside tracked `docs/`). Curated screenshots in `docs/evidence/ui-pass/` are copied explicitly and committed separately. After the final `ui-pass.spec.ts` run `git status --short` is empty.
2. **`e2e/support/evidence.ts`**: added `viewportScreenshot(page, name)` (writes to artifacts with `fullPage: false`); existing `screenshot()` unchanged for specs that need full-page traces. Curated evidence uses viewport screenshots so every file has exact 1440×900 / 360×800 dimensions.
3. **`e2e/m11-demo.spec.ts`**:
   - new step «H1 default after clean reload: details closed, no identifiers, one primary CTA»: reload `/run?run=…` at H1; asserts status `WAITING_HUMAN` + «Ждёт ревью», stage H1, `harness-details` closed, `harness-timeline` not visible, `harness-terminology` closed, no `harness-run-notice`, visible summary `innerText` has no run UUID / 32+ hex / `idempotency`, `harness-open-review` text «Перейти к ревью» with `primary`, exactly one visible `.primary` in `hunt-run-page`; captures 1440 default; at 360×800 reloads fresh, asserts one visible primary and no horizontal overflow, captures default-closed viewport; then reloads at 1440 and opens `harness-details` on H1 for the open-details frame.
   - H1 queue step captures selected card default (origin disclosure closed, visible text checked no analyst/reviewer id, no 32+ hex) at 1440×900 and 360×800; separately captures origin disclosure open at 1440×900; after both decisions captures 360×800 empty state only after queue settled (no `loading-state`).
4. **`e2e/m12-copilot.spec.ts`**: captures compact default answer (before clicking «Показать полностью») and expanded answer separately; before the suggestion frame both assistant replies are collapsed (`aria-expanded=false`), the suggestion card is scrolled to center and `copilot-suggestion`, `copilot-apply`, `copilot-discard` bounding boxes are asserted inside 1440×900; at 360×800 the card is centered and Apply/Discard are asserted inside 360×800 with no horizontal overflow. Screenshots are viewport-only via `viewportScreenshot`.
5. **`docs/evidence/ui-pass/`** curated set replaced: stale/misleading files removed (`after-copilot-report-session-1440.png`, `after-copilot-session-360.png`), all remaining files match their captions below (default closed vs explicitly open variants).

## Curated screenshots manifest (`docs/evidence/ui-pass/`)

Every "after" file is a viewport screenshot (no full-page stretch). All curated files are copied from passing spec artifacts:

- **ui-pass** = `test-results/<run>/ui-pass-shots/` from `e2e/ui-pass.spec.ts` (seeded baseline, fresh disposable DB)
- **m11-demo** = `test-results/<run>/screenshots/` from `e2e/m11-demo.spec.ts`
- **m12-copilot** = `test-results/<run>/screenshots/` from `e2e/m12-copilot.spec.ts`

### Before (reference tour from `ui-tour/screenshots`)

| File | Size | State |
|---|---|---|
| `before-run-1440.png` | 1440×1140 | Before UI-pass: Run page with old header/banner/timeline (reference tour) |
| `before-hunt-reviews-1440.png` | 1440×960 | Before UI-pass: old Hunt review queue (reference tour) |
| `before-copilot-1440.png` | 1440×1480 | Before UI-pass: old Copilot header/pills/composer wall (reference tour) |
| `before-reports-1440.png` | 1440×960 | Before UI-pass: old Reports cards with raw refs (reference tour) |

### After — sidebar, empty states, organizations

| File | Size | State / caption | Source |
|---|---|---|---|
| `after-sidebar-1440.png` | 1440×900 | Sidebar 4 groups / 14 links, active «Run охоты», no `/ops` or badges | ui-pass |
| `after-sidebar-360.png` | 360×800 | Sidebar at 360 viewport top; groups wrap with no horizontal overflow | ui-pass |
| `after-run-empty-1440.png` | 1440×900 | Run page before any run: «Запусков пока нет» + hint + chips «выберите отчёт / запустите run / ревью H1» | ui-pass |
| `after-run-empty-360.png` | 360×800 | Run empty state on 360×800 after load; navigation collapsed out of frame so title, hint and all 3 chips are fully visible | ui-pass |
| `after-hunt-review-empty-1440.png` | 1440×900 | Hunt review empty queue «Очередь пуста» + chips, no loading indicator | ui-pass |
| `after-hunt-review-empty-360.png` | 360×800 | Hunt review empty queue on 360×800 after reload/load settled (no «Загрузка…»), chips «проверка цитат / ревью H1» fully visible | ui-pass |
| `after-reports-empty-1440.png` | 1440×900 | Reports empty «Отчётов пока нет» + hint + chips «гипотеза / уведомление / HUNT_REPORT» | ui-pass |
| `after-reports-empty-360.png` | 360×800 | Reports empty on 360×800 after reload; title, hint and all 3 chips fully visible | ui-pass |
| `after-copilot-empty-1440.png` | 1440×900 | Copilot empty dialog «Начните диалог» + chips + compact composer capabilities chips | ui-pass |
| `after-copilot-empty-360.png` | 360×800 | Copilot empty on 360×800; empty state title/hint/all 4 chips fully visible | ui-pass |
| `after-organizations-id-open-1440.png` | 1440×900 | Organizations header with «ID организации» disclosure opened via keyboard; compact ID + copy button «Скопировано» | ui-pass |

### After — Run H1 (default closed vs explicit open)

| File | Size | State / caption | Source |
|---|---|---|---|
| `after-run-h1-1440.png` | 1440×900 | **H1 default after clean reload**: title report, «Ждёт ревью» + `WAITING_HUMAN`, `H1 · Ревью гипотез`, one primary «Перейти к ревью», cancel/Copilot secondary, `harness-details` and terms **closed**, no notice, no UUID/digest in visible summary | m11-demo |
| `after-run-h1-details-open-1440.png` | 1440×900 | **H1 with `harness-details` explicitly opened**: vertical stage rail S0–S4 passed, H1 current, H2/H3 waiting; same H1 summary and single primary CTA | m11-demo |
| `after-run-h1-360.png` | 360×800 | H1 default **closed** at 360×800 after clean reload, scrolled to run summary (no horizontal overflow, one primary «Перейти к ревью») | m11-demo |

### After — Hunt review H1

| File | Size | State / caption | Source |
|---|---|---|---|
| `after-hunt-review-1440.png` | 1440×900 | Selected hypothesis card, reviewer identity, status «Предложена»/`PROPOSED`, **origin disclosure closed** showing only «Источник: Run охоты · H1 · гипотеза · открыть run» and «Автор не может ревьюировать свою гипотезу.»; no UUID/digest/author/reviewer visible | m11-demo |
| `after-hunt-review-origin-open-1440.png` | 1440×900 | Same selected card with origin disclosure **explicitly opened** (author/reviewer/artifact id/digest visible behind disclosure) | m11-demo |
| `after-hunt-review-360.png` | 360×800 | Selected hypothesis card detail at 360×800, default closed origin disclosure, no horizontal overflow | m11-demo |

### After — Copilot session / suggestion (default compact vs explicit expanded)

| File | Size | State / caption | Source |
|---|---|---|---|
| `after-copilot-session-1440.png` | 1440×900 | Session after first question: **compact default** assistant answer (gist + «Показать полностью», `aria-expanded=false`), tools collapsed, composer with capability chips | m12-copilot |
| `after-copilot-answer-expanded-1440.png` | 1440×900 | Same reply **explicitly expanded** via «Показать полностью»: full source text incl. factors/source, toggle reads «Свернуть» | m12-copilot |
| `after-copilot-suggestion-1440.png` | 1440×900 | Session with generator suggestion: **both assistant replies compact** («Показать полностью»), suggestion card fully in frame incl. «Гипотеза охоты H1», «Предложение»/`PROPOSED`, PowerShell statement, primary «Применить», secondary «Отклонить», closed «Детали предложения»; send button non-primary | m12-copilot |
| `after-copilot-suggestion-360.png` | 360×800 | Same suggestion at 360×800 centered: Apply/Discard inside viewport, no horizontal overflow, generator reply compact | m12-copilot |

## Test contract preserved / adapted

- All listed `data-testid` / `data-*` attributes remain in DOM (`harness-run-summary[data-run-id]`, `harness-run-status`, `harness-run-stage`, `harness-timeline`, `harness-terminology`, `harness-stage-item`, `harness-gate-item`, `harness-artifact-item`, `harness-event-item`, `harness-origin-note`, `harness-origin-run-link`, `harness-origin-author`, `harness-origin-reviewer`, `hunt-review-*`, `copilot-*`, `deliverable-*`, etc.).
- E2E adaptations only where visibility/text changed:
  - `m1-runtime.spec.ts`: nav link «На ревью» → «Ревью анализа».
  - `m11-demo.spec.ts` / `m11-runtime.probe.spec.ts`: open `harness-details` before checking visible `harness-stage-item`; H1 default check (reload, closed details, no UUID/digest/idempotency, one primary); origin disclosure opened before visibility check with pre-open `innerText` absence; 1440 viewport for screenshots; no step/SQL/audit removed.
  - `m12-copilot.spec.ts`: compact toggle checks (first reply expands to «Источник:»; generator reply collapsed hides `idempotency`/`WAITING_HUMAN`, expands to full text); suggestion details closed/Apply primary/send non-primary; card and buttons bounding-box checks at 1440×900 and 360×800; all original checks kept.
  - `m13-cti-loop.spec.ts`: Reports refs checked after opening `deliverable-refs-details`; visible sources summary and pre-open absence of digest/revision id; exact ref-line assertions kept.
  - `m10-hunt-ui.spec.ts` / `m10-demo.spec.ts`: status label «На рассмотрении» → «Предложена»; `/hunt-reviews` heading «Очередь на ревью» → «Ревью охоты».
- `e2e/ui-pass.spec.ts`: 4 nav groups/14 links/no `/ops`/no `not in M1`/no `.nav-badge` at 1440/360; chips non-interactive; empty states for Run/Copilot/Hunt review/Reports with 2–4 chips and full visibility (bounding boxes inside 360×800, after load, no loading); Organizations/Sessions `innerText` has no UUID/full digest before disclosure; organization ID details opens with keyboard Enter, copy button copies exact full UUID to clipboard and announces «Скопировано»; zero page/console errors; screenshots go to test artifacts only.
- Unit tests: `src/components/status.test.tsx`, `src/components/disclosure.test.tsx`, `src/features/harness/runControls.test.tsx`, `src/components/states.test.tsx`, plus new Copilot compact/summary/details/session tests in `CopilotViews.test.tsx`.

## Final verification (fresh runs after rework commit `71284ba`, current HEAD)

All commands run from the worktree root. Disposable DB rebuilt before each Playwright spec with `EXPECTED_HEAD=0048 node scripts/m3-e2e-prepare.mjs` (exit 0 every time).

| Check | Command | Exit | Result |
|---|---|---|---|
| Vitest | `pnpm --dir apps/analyst-web test` | **0** | 29 files, **272 tests passed** (`272 passed (272)`) |
| Build/typecheck | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build` → `✓ built in 419ms` (only existing chunk-size advisory) |
| Lint | `pnpm --dir apps/analyst-web lint` | **0** | eslint clean, 0 errors |
| Playwright ui-pass | `pnpm --dir apps/analyst-web exec playwright test e2e/ui-pass.spec.ts` | **0** | `1 passed (17.1s)`; after run `git status --short` is empty |
| Playwright m11-demo | `... e2e/m11-demo.spec.ts` | **0** | `2 passed (35.8s)` (incl. new H1-default step) |
| Playwright m11-runtime.probe | `... e2e/m11-runtime.probe.spec.ts` | **0** | `2 passed (23.3s)` |
| Playwright m12-copilot | `... e2e/m12-copilot.spec.ts` | **0** | `1 passed (18.7s)` |
| Playwright m1-runtime | `... e2e/m1-runtime.spec.ts` | **0** | `1 passed (24.9s)` |
| Playwright m13-cti-loop | `... e2e/m13-cti-loop.spec.ts` | **0** | `2 passed (19.4s)` |

Not run in this rework pass: m10-hunt-ui/m10-demo (untouched since their last green run; production code unchanged), backend pytest/SQL probes (no backend/contract changes), full all-spec Playwright run in one process, Reviewer/Verifier re-review.

## Known risks / advisory (no P0/P1 known)

- **P3 — compact threshold:** Copilot collapse threshold is 240 chars (spec said ~280) so the single-line generator reply (~260 chars including the 64-char idempotency key) collapses; its gist is the hypothesis sentence. Short messages stay uncollapsed.
- **P3 — legacy hex in untouched CSS:** pre-existing hex values remain in CSS blocks outside this pass; every changed/added block uses tokens; static test pins semantic tokens/reduced-motion/focus rules.
- **P3 — pluralization:** Run details summary uses fixed wording «N этапов · M артефактов» per spec; counts are data-derived (touched/current stages and artifact count).
- **P3 — H3 panel on Run:** `HarnessReportDraftPanel` receives `primaryAction={false}` on the Run page so «Перейти к ревью» stays the single primary; in the H3 review tab accept remains primary. Presentation-only prop; decision logic unchanged.
- **P3 — disclosures stay in DOM:** hidden technical values remain in DOM inside native `<details>` (required for test IDs/`toContainText`); they are not visible until opened (`innerText` checks in Playwright prove it).
- **P3 — 360 empty-state frames:** on 360 the sidebar stacks above the sheet; for the empty-state 360×800 evidence frames the screenshot scrolls to (and in `ui-pass.spec.ts` hides) the sidebar so the compact empty state and chips fit inside the 360×800 viewport. `after-sidebar-360.png` documents the sidebar itself at the viewport top.
- **Unverified here:** live Reviewer UX/regression re-check of reworked evidence, Verifier re-run, merge to `main` (requires separate written GO), deploy/release (not performed).
