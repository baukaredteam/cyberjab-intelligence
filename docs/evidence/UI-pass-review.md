# UI-pass — review evidence (UX / regression)

> **R2 (current) verdict: PASS — P0 = 0, P1 = 0, P2 = 0, P3 = 9 advisory.** Candidate `origin/ui-pass` = `d27bc34ff3149e4c6a5f32e9d911aaf5b86d0043`. The R1 FAIL below is kept as archival; all 3 R1 P2 evidence findings are closed by the rework — see "R2 — re-review after rework" at the end.

- **Date (R1):** 2026-12-26
- **Verdict (R1, archival — superseded by R2):** **FAIL** — P0 = 0, P1 = 0, **P2 = 3 (evidence only)**, P3 = 5 (advisory). Product code/UX findings do not block; the blocking part is the misleading / incomplete screenshot evidence (must be re-shot). PASS after re-shoot.
- **Candidate:** `origin/ui-pass` = `dfafbe9b8404c20337f4a8cb679e67f2bf2a0859` (base `main` = `2c2edf5`)
- **Review branch:** `ui-pass-review` (from `origin/ui-pass`), worktree `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-ui-pass-review`
- **Spec/tickets:** `docs/UI-pass-spec.md`, `docs/UI-pass-grill.md`, `docs/UI-pass-tickets.md`, Engineer report `docs/evidence/UI-pass-implement.md`

## P0 / P1

None found in code or behavior contracts.

## P2 — blocking (evidence, not product behavior)

The default-closed states are asserted in the e2e code (see below), but the committed "after" screenshots do not show them; several files are mislabeled or show another state. `docs/evidence/UI-pass-implement.md:74-76` captions do not match the files.

### P2-1 — Run H1 "after" screenshots show details OPEN; "details-open" is not H1

- **Evidence:** `docs/evidence/UI-pass-implement.md:74` lists `after-run-h1-1440.png (1440×900)`, `after-run-h1-360.png (360×800)`, `after-run-h1-details-open-1440.png`.
- **Fact:**
  - `docs/evidence/ui-pass/after-run-h1-1440.png` — WAITING_HUMAN · H1, notice «Шаг выполнен: G4 PASS.», **«Детали выполнения · 6 этапов · 7 артефактов» is OPEN** (stages S0–S4/H1/H2, gates and artifact panel are visible). It does not evidence "детали закрыты по умолчанию" (spec §4.3 item 5, UI-pass-implement.md:27).
  - `docs/evidence/ui-pass/after-run-h1-details-open-1440.png` — actually **RUNNING · S1 · G0 PASS** with details open, not H1.
  - `docs/evidence/ui-pass/after-run-h1-360.png` — 360×5274 full-page (caption says 360×800), details are also open.
- **Repro:** open the three PNGs; dimensions via `System.Drawing.Image::FromFile` (1440×900, 1440×900, 360×5274). Cross-check with `apps/analyst-web/src/features/harness/HarnessTimeline.tsx:284-301` (`<details data-testid="harness-details">` has no `open`) and `runControls.test.tsx:166-192`.
- **Fix:** re-shoot from `dfafbe9`: Run H1 at 1440×900 and 360×800 **before touching `harness-details`** (closed, timeline not visible), plus one true H1 screenshot after opening details; update captions. Prefer a committed capture step so files cannot drift.

### P2-2 — Hunt review 360 "selected card" is the empty queue; no closed-origin screenshot; empty-360 is mid-loading

- **Evidence:** `docs/evidence/UI-pass-implement.md:75` lists `after-hunt-review-1440.png`, `after-hunt-review-360.png` as "Hunt review H1 (selected card, origin disclosure open)".
- **Fact:**
  - `docs/evidence/ui-pass/after-hunt-review-360.png` (360×1039) shows the **empty** queue: «0 в очереди», «Очередь пуста», «Выберите гипотезу из очереди» — no selected card, no decision buttons.
  - `docs/evidence/ui-pass/after-hunt-review-empty-360.png` was captured **while loading** («Загрузка очереди…» + right-pane empty state), so it is not the settled empty state either.
  - `docs/evidence/ui-pass/after-hunt-review-1440.png` shows `harness-origin-note` with the «Автор, ревьюер и digest» disclosure **OPEN** (caption admits open only for 1440, but applies it to both). No screenshot evidences the default closed origin disclosure.
  - e2e does assert closed-by-default (`apps/analyst-web/e2e/m11-demo.spec.ts:631-640`: `originDetails` has no `open`, `innerText` lacks analyst/reviewer/digest) — so this is an evidence defect, not a proven product defect.
- **Repro:** open the PNGs; `e2e/m11-demo.spec.ts:630-640`; `apps/analyst-web/src/pages/HuntReviewQueuePage.tsx:331-380`.
- **Fix:** re-shoot 1440 default (selected card, origin summary visible, disclosure closed, decision buttons visible), 1440 with disclosure open, 360 with a selected card, 360 empty after the loading state settles.

### P2-3 — Copilot 1440 "session+suggestion" clips the suggestion; 1440 shots show the answer expanded, not compact

- **Evidence:** `docs/evidence/UI-pass-implement.md:76` lists `after-copilot-report-session-1440.png`, `after-copilot-session-1440.png`, `after-copilot-session-360.png`.
- **Fact:**
  - `docs/evidence/ui-pass/after-copilot-session-1440.png` (1440×900) cuts off at y=900: the suggestion card starts around y≈833 and only the header chips are visible; «Применить»/«Отклонить» and «Детали предложения» are outside the frame. The caption "session+suggestion" is therefore not evidenced at 1440.
  - `after-copilot-report-session-1440.png` and `after-copilot-session-1440.png` show the first assistant answer **expanded** («Свернуть») — `apps/analyst-web/e2e/m12-copilot.spec.ts:556-563` clicks `copilot-message-toggle` before taking `m12-copilot-report-session`; the generator reply is collapsed, but the compact default of the first reply is not shown.
  - `after-copilot-session-360.png` is 360×2514 full-page (caption says 360×800) and does show the suggestion closed with Apply/Discard — good at 360, missing at 1440.
  - Related: `after-reports-empty-360.png` is 360×800 with chips clipped, while `apps/analyst-web/e2e/ui-pass.spec.ts:154-157` takes it with `fullPage: true` — this file is not reproduced by the committed test as-is.
- **Root cause note:** populated screenshots (`after-run-h1-*`, `after-hunt-review-*`, `after-copilot-*`) are not written by any committed spec — `git grep "after-run-h1" -- ':!docs/evidence/ui-pass/*.png'` finds only the evidence doc; `e2e/ui-pass.spec.ts` only writes sidebar/empty/organizations files. They were copied ad hoc into `docs/evidence/ui-pass/`, which is why captions drifted. Add a reproducible capture step (a screenshot step/spec or a documented artifact→docs mapping) rather than manual copies.
- **Repro:** open the PNGs; `e2e/m12-copilot.spec.ts:552-611`; `e2e/ui-pass.spec.ts:77-182`.
- **Fix:** re-shoot at 1440 with the default collapsed first reply (do not click the toggle first, or collapse it again) and the whole suggestion card (summary + status + Apply/Discard + closed «Детали предложения») in frame; re-capture after state if desired. Re-generate the three empty-360 files through the committed spec.

## P3 — advisory (non-blocking)

1. **Duplicate status badge on Hunt review (selected card + detail).** `apps/analyst-web/src/pages/HuntReviewQueuePage.tsx:299` renders `StatusBadge` per queue row and `apps/analyst-web/src/features/hunt-hypotheses/HuntReviewDetail.tsx:54` renders another for the same selected card — visible twice in `after-hunt-review-1440.png` («Предложена · PROPOSED» on both). Spec §3.2/§4.4 says one primary status per entity; suggest plain text on the selected queue row or badge only in the detail.
2. **H3 rejected branch repeats the English code.** `apps/analyst-web/src/features/harness/HarnessReportDraftPanel.tsx:106-111`: badge label is `"REJECTED · 0 доставок"` and the adjacent `status-code` prints `reportArtifact.status` ("REJECTED") again. Use a human label («Отклонён · 0 доставок») and keep a single code.
3. **Session statuses `budget_stopped` / `cancelled` fall back to raw codes.** `apps/analyst-web/src/components/status.ts:119-138` vs `AgentSessionOut.status = "completed" | "failed" | "budget_stopped" | "cancelled"` (`src/api/generated.ts`): Sessions shows raw `budget_stopped` as the badge label (neutral). Map them to human labels («Остановлена по бюджету», «Отменена»).
4. **`aria-controls` target moves between nodes.** `apps/analyst-web/src/features/copilot/CopilotThread.tsx:86-93`: `bodyId` is on the summary `div` when collapsed and on the full-text `div` when expanded; a stable wrapper id is more predictable for assistive tech. `compactCopilotSummary` truncation at line 56 can cut mid-sentence, but the expanded text is byte-for-byte the server text (no data loss).
5. **Copilot primary CTA below the fold depends on scroll position.** With the seeded 4-message thread at 1440×900 and the page at scroll top, Apply is below the fold (`after-copilot-session-1440.png`); no auto-scroll code exists and e2e only checks `toBeVisible()` (not in-viewport). Not a proven regression (real use after sending usually leaves the viewport near the composer), but re-shoot evidence with the suggestion in frame and consider scrolling the newest message into view.

## What I verified independently

- **Scope / invariants (commands, in `wt-ui-pass-review` @ `dfafbe9`):**
  - `git diff --name-only 2c2edf5..HEAD -- backend contracts scripts fixtures db package.json pnpm-lock.yaml apps/analyst-web/package.json apps/analyst-web/pnpm-lock.yaml` → empty.
  - `git diff --name-status 2c2edf5..HEAD` outside `apps/analyst-web/` → only `docs/UI-pass-*.md`, `docs/evidence/UI-pass-implement.md`, `docs/evidence/ui-pass/*.png`.
  - No new `fetch`/`postJson`/`request`/`useQuery`/API paths in the non-test TSX diff; `git diff --stat` for `**/package.json` / `pnpm-lock.yaml` → empty.
  - Inspected all changed TSX logic: presentation only; no status/transition/API/tenant logic edits.
- **Unit/type/lint (ran myself):**
  - `pnpm --dir apps/analyst-web test` → exit **0**, 29 files / **272 tests passed**.
  - `pnpm --dir apps/analyst-web build` → exit **0** (tsc + vite; existing chunk-size advisory only).
  - `pnpm --dir apps/analyst-web lint` → exit **0**.
- **Code review by ticket (manual + diff):**
  - UI-01: `src/App.tsx:32-95` — 4 `NAV_GROUPS` (Работа/Расследование/Клиенты/Агенты), 14 routes, no `/ops`, no `not in M1`, no `nav-badge`; `aria-labelledby` sections + `ul`; active item neutral raised + 3px accent stripe; mobile wrap + 44px targets (`styles.css` mobile media).
  - UI-05: `src/components/status.ts` full mapping matrix (run/hunt/copilot/gates/artifact/agent/session/hypothesis/review/feedback); `StatusBadge.tsx` human label in semantic pill + `.status-code` beside; legacy `.pill--*` remapped to semantic tones; tokens in `styles.css:1-45`; no purple for wait/unknown; `prefers-reduced-motion` block; global `:focus-visible`; contrast computed for tokens: text-primary 16.15:1, text-secondary 8.88:1, muted on base 5.91:1 / panel 5.53:1 / raised 5.04:1, white on accent 5.50:1, focus 6.31:1, neutral 8.35:1, info 7.98:1, wait 8.71:1, success 9.25:1, danger 7.37:1 (all ≥ 4.5:1).
  - UI-03: `TechnicalDetails.tsx` (native `<details>`, closed by default, `open` only when `defaultOpen`); `CopyValue.tsx` (clipboard API + textarea/execCommand fallback, `aria-label`, `role=status`/`aria-live`, 1.8 s reset, clears timer on unmount); applied to Hunt review origin summary + disclosure, hypothesis card/quote metadata, Reviews drawer, Reports sources summary + refs/digest disclosure, Organizations ID, profile/PIR/inventory digests, Agents/Agent Studio/Sessions, H2/H3 panels. Existing test IDs remain in DOM inside the disclosures.
  - UI-02: `HuntRunPage.tsx:373-419` single primary action per state via `labels.ts:133-186` (`runPrimaryAction`: WAITING_HUMAN H1/H2/H3 → review; RUNNING S0–S4/S7 → advance; S6 → outcome form submit `HarnessOutcomeForm.tsx:470-474` `.primary`; terminal → none; cancel disabled on terminal); `harness-start-run` is secondary when a run is selected, primary only when none selected; `HarnessRunSummary` title/stage/budget human lines and technical details; `HarnessRunDetails` closed `<details data-testid="harness-details">`; terminology in closed details with required phrases preserved; S0 pins and artifact id/digest in nested disclosures; events in nested closed disclosure.
  - UI-04: `CopilotThread.tsx` clean eyebrow, threshold >240 chars or >4 lines, summary derived from the assistant text (hypothesis sentence or first sentences), full server text unchanged in hidden node and shown on expand; author/version muted; tool calls in one details with digests nested; `CopilotSuggestionCard.tsx:389-457` two layers, `data-testid`/`data-target-kind`/`data-status` kept, human summary with «PowerShell» statement for HUNT_HYPOTHESIS, digest in details; composer placeholder + capability chips; send secondary while an applyable suggestion exists (`CopilotThread.tsx:192-199, 334`); session rows without digest/id.
  - UI-06: `states.tsx` `EmptyState` with optional `chips` rendered as non-interactive `<li>`, optional single action, `hint`/`title` limits proven in `states.test.tsx`; hit-list empty states updated.
  - Reviews: `/reviews` «Ревью анализа» (`ReviewsPage.tsx:61`), digest/ID in TechnicalDetails, primary «Утвердить» only after comment; `/hunt-reviews` «Ревью охоты» (`HuntReviewQueuePage.tsx:219`), short intro, tabs «Гипотезы · H1 / Итоги охоты · H2 / Отчёт · H3», origin summary + run link, author/reviewer/digest/self-review text in closed disclosure, Accept primary, «На доработку» plain, «Отклонить» danger; H2/H3 panels keep primary accept inside review tabs; H3 accept on Run page secondary (`primaryAction={false}`).
- **E2E diff review (no execution by me):** removed lines are only the nav link rename (`m1-runtime`), two «На рассмотрении»→«Предложена» (`m10-demo`, `m10-hunt-ui`), one heading rename (`m10-hunt-ui`); no `test.skip/only/fixme` added; no steps or SQL/audit assertions removed. Default-closed assertions exist: `m11-demo.spec.ts:581-585` (`harness-details` not open, timeline not visible, one visible `.primary`), `:607-613` (summary innerText lacks run UUID/digest, `harness-open-review.primary`, one `.primary`), `:631-640` (origin disclosure not open, origin innerText lacks analyst/reviewer/digest); `m11-runtime.probe.spec.ts:389-393, 413-420`; `m12-copilot.spec.ts:583-601` (suggestion details closed, generator reply collapsed hides idempotency/WAITING_HUMAN, expands to full text, Apply primary, send not primary); `m13-cti-loop.spec.ts:596-604, 1026-1032` (deliverable refs details closed, visible text lacks digest/revision/artifact id); `ui-pass.spec.ts` (sidebar 4/14/no ops, empty states + non-interactive chips, org details closed → keyboard Enter opens → copy exact UUID + «Скопировано», Sessions/Org main text lacks UUID/digest).
- **Screenshots inspected visually:** `after-run-h1-1440.png`, `after-run-h1-details-open-1440.png`, `after-run-h1-360.png`, `after-hunt-review-1440.png`, `after-hunt-review-360.png`, `after-hunt-review-empty-1440.png`, `after-hunt-review-empty-360.png`, `after-copilot-report-session-1440.png`, `after-copilot-session-1440.png`, `after-copilot-session-360.png`, `after-copilot-empty-1440.png`, `after-sidebar-1440.png`, `after-run-empty-1440.png`, `after-reports-empty-1440.png`, `after-sidebar-360.png`, `after-run-empty-360.png`, `after-reports-empty-360.png`, `after-organizations-id-open-1440.png`. Sidebar/empty/organization shots match their captions; the mismatches are in P2-1…P2-3.

## Taken from Engineer evidence without re-running

- Playwright results in `docs/evidence/UI-pass-implement.md:47-59` (m1-runtime, m11-demo, m11-runtime.probe, m12-copilot, m13-cti-loop, ui-pass, m10-hunt-ui, m10-demo) — not re-run by me; ports 8000/5173 were occupied by another test run during my checks and runtime smoke is Verifier's scope.
- `after-copilot-empty-1440`, `after-reports-empty-1440`, `after-run-empty-360`, `after-reports-empty-360`, `after-sidebar-360` inspected and consistent (except the clipped-chips note in P2-3); `before-*.png` were not re-verified against the base worktree.

## Not verified here

- Runtime e2e / DB / API smoke and 360/390/720/768/1024/1440 overflow runs (Verifier scope; Engineer claims green).
- Live keyboard traversal, screen-reader `aria-controls` behavior, and actual clipboard permissions in a real browser (unit tests only).
- Full `pnpm --dir apps/analyst-web test` under a fresh `pnpm install` (used the existing lockfile/`node_modules` via junction; install output reported lockfile policy OK).

## Required to flip verdict to PASS

1. Re-shoot and commit the Run H1 default (closed details) at 1440×900 and 360×800, a true H1 details-open shot, Hunt review default (closed origin disclosure) at 1440 + selected-card 360 + settled empty 360, Copilot 1440 with collapsed first reply and the full suggestion card in frame, and regenerate the empty-360 shots via the committed `ui-pass.spec.ts`.
2. Update `docs/evidence/UI-pass-implement.md:63-76` captions to match the files and document/replace the ad-hoc capture path so the screenshots are reproducible from the pushed HEAD.
3. P3 items are advisory and do not block.

---

# R2 — re-review after rework (evidence/tests only)

- **Date (R2):** 2026-12-26
- **Verdict (R2):** **PASS — P0 = 0, P1 = 0, P2 = 0**, P3 = 9 advisory (не блокируют).
- **Candidate:** `origin/ui-pass` = `d27bc34ff3149e4c6a5f32e9d911aaf5b86d0043` (ветка review: `ui-pass-review-r2` от него; `main` = `2c2edf5`).
- **Delta `dfafbe9..d27bc34`:** 24 files, +277/−73 — только `apps/analyst-web/e2e/**` и `docs/evidence/**`.
  - `git diff --name-only dfafbe9..d27bc34 -- apps/analyst-web/src backend contracts scripts fixtures db package.json pnpm-lock.yaml apps/analyst-web/package.json` → **пусто**: production-код не менялся, все выводы R1 по коду/UX в силе.
  - Коммиты: `71284ba` test(ui-pass): capture default-state evidence without writing tracked docs; `d27bc34` docs(ui-pass): refresh evidence manifest after rework.

## Закрытие R1 P2

| R1 | Статус | Что проверено по факту |
|---|---|---|
| P2-1 Run H1 скрины | **ЗАКРЫТО** | `after-run-h1-1440.png` (1440×900): чистый H1 default — `WAITING_HUMAN` + «Ждёт ревью», `H1 · Ревью гипотез`, один primary «Перейти к ревью», «Детали выполнения · 6 этапов · 7 артефактов» **закрыты**, «Термины и правила» закрыты, notice отсутствует, UUID/digest/idempotency в видимой сводке нет. `after-run-h1-details-open-1440.png` (1440×900): H1 с **открытыми** деталями (S0–S4 passed, H1 current, S6/H2/S7/H3 waiting), не S1. `after-run-h1-360.png` (360×800): H1 default closed, прокручено к сводке, один primary. E2E: `m11-demo.spec.ts:626-678` — `harness-details` closed (635, 655, 670), `harness-timeline` hidden, `harness-terminology` closed (637), `harness-run-notice` count 0 (638), summary innerText без run UUID / 32+ hex / `idempotency`, «Перейти к ревью» primary (643-644), один видимый `.primary`; на 360 `doc/body scrollWidth ≤ clientWidth+1` при видимом сайдбаре (658-664). |
| P2-2 Hunt review | **ЗАКРЫТО** | `after-hunt-review-1440.png` (1440×900): выбранная карточка, status «Предложена»/`PROPOSED`, origin disclosure **закрыт** — видны только «Источник: Run охоты · H1 · гипотеза · открыть run» и «Автор не может ревьюировать свою гипотезу.», UUID/digest/author/reviewer не видны; кнопки решения в кадре («Принять» primary, «На доработку», «Отклонить»). `after-hunt-review-origin-open-1440.png`: тот же экран с явно раскрытым disclosure (author/reviewer/artifact id/digest). `after-hunt-review-360.png` (360×800): выбранная карточка (detail) на 360, closed. `after-hunt-review-empty-360.png` (360×800): пустая очередь после загрузки, без «Загрузка…», чипы видны. E2E: `m11-demo.spec.ts:683-718` (closed-проверка 692-695, 360-метрики 697-703, open-шот 718), `:737-751` (empty 360 после `loading-state` count 0, bbox пустого блока внутри 800); `ui-pass.spec.ts:158-175` (loading-state отсутствует). |
| P2-3 Copilot | **ЗАКРЫТО** | `after-copilot-session-1440.png` (1440×900): компактный ответ по умолчанию (gist + «Показать полностью», `aria-expanded=false`), «Инструменты · 1» свёрнуты, композер с чипами. `after-copilot-answer-expanded-1440.png`: явно раскрытый полный текст («Свернуть», факторы, `Источник: PROFILE_EVALUATION`). `after-copilot-suggestion-1440.png`: оба ответа compact, карточка предложения **целиком**: «Гипотеза охоты H1», «Предложение»/`PROPOSED`, PowerShell-формулировка, primary «Применить», secondary «Отклонить», «Детали предложения» закрыты, «Отправить» не primary. `after-copilot-suggestion-360.png` (360×800): карточка по центру, Apply/Discard в кадре, без overflow. E2E: `m12-copilot.spec.ts:558-565` (compact-шот до клика 561, expanded после 565), 606-622 (оба ответа collapsed, bbox `copilot-suggestion`/`copilot-apply`/`copilot-discard` внутри 1440×900), 627-638 (bbox Apply/Discard внутри 360×800). Удалены устаревшие `after-copilot-report-session-1440.png` и `after-copilot-session-360.png`. |

## Манифест и размеры (сверено с `docs/evidence/UI-pass-implement.md:45-101`)

- Все 21 `after-*.png` — ровно **1440×900** или **360×800** (проверено `System.Drawing`), совпадают с колонкой Size в манифесте; `before-*.png` не менялись (1440×1140/960/1480/960).
- Каждый изменённый/новый файл осмотрен визуально и соответствует своей строке манифеста: `after-sidebar-1440/360`, `after-run-empty-1440/360`, `after-hunt-review-empty-1440/360`, `after-reports-empty-1440/360`, `after-copilot-empty-1440/360`, `after-organizations-id-open-1440`, `after-run-h1-1440`, `after-run-h1-details-open-1440`, `after-run-h1-360`, `after-hunt-review-1440`, `after-hunt-review-origin-open-1440`, `after-hunt-review-360`, `after-copilot-session-1440`, `after-copilot-answer-expanded-1440`, `after-copilot-suggestion-1440`, `after-copilot-suggestion-360`.
- Provenance (SHA-256): курированные файлы соответствуют артефактам `wt-ui-pass/test-results/`: 11 ui-pass-шотов — прогону `2026-12-26T09-45-13-477Z/ui-pass-shots/` (9 совпадений 1:1; `after-run-empty-1440.png` = `after-sidebar-1440.png` того же прогона — тот же кадр /run; `after-reports-empty-1440.png` — более ранний прогон с тем же состоянием); m11-файлы — прогону `09-42-24-621Z` (PASS, `commit=dfafbe9`, `working_tree_dirty=True` — прогон до коммита rework); m12-файлы — прогону `09-43-21-258Z`. Свежие прогоны на чистом `71284ba` (`09-45-50-685Z`: m11-demo summary **PASS**, `commit=71284ba`, `dirty=False`, 14 шагов, non-passed 0; `09-47-30-495Z`: m12) дают визуально те же состояния (свежие `ui-pass-run-h1-default-1440.png`, `ui-pass-hunt-review-default-1440.png`, `ui-pass-copilot-suggestion-1440.png` просмотрены; отличия — только данные прогона: время/название сессии, порядок карточек в очереди). Это P3-8 (pin run id), не P2.

## 360-скрины и `hideSidebarForMobileFold` (честность)

- `hideSidebarForMobileFold` (`e2e/ui-pass.spec.ts:43-49`, inline `style.display = "none"` для `.sidebar`) применяется только в 4 блоках пустых состояний (`ui-pass.spec.ts:125-128, 151-154, 172-175, 190-193`).
- **Overflow проверяется до скрытия**: `assertNoHorizontalOverflow` вызывается раньше `hideSidebarForMobileFold` (125→126, 151→152, 172→173, 190→191); то есть `doc/body scrollWidth ≤ clientWidth+1` проверен с видимым сайдбаром. После скрытия проверяется только bbox пустого блока в 360×800 (`assertLocatorInViewport`, 31-41).
- Реальный мобильный сайдбар на 360 виден в `after-sidebar-360.png` (топ /run: 4 группы, 14 ссылок, перенос без горизонтального overflow; `ui-pass.spec.ts:103-107` — viewport-шот после `assertNoHorizontalOverflow`). Populated-360 (`after-run-h1-360.png`, `after-hunt-review-360.png`, `after-copilot-suggestion-360.png`) сделаны в `m11-demo`/`m12-copilot` **без** скрытия сайдбара — это прокрутка внутрь контента; в `m11-demo:658-664, 697-703` overflow на 360 проверен при видимом сайдбаре.
- **Что доказывают 360-скрины:** empty-state карточка целиком помещается в 360×800 после скрытия навигации для кадра; populated-кадры — карточка/предложение помещаются по ширине без overflow; `after-sidebar-360.png` — сайдбар на 360. **Чего не доказывают:** что empty state виден выше фолда при развёрнутой stacked-навигации на 360 (обычный вертикальный скролл; сайдбар ~600px высотой).
- Раскрытие: Known risks `UI-pass-implement.md:140` прямо говорит, что в ui-pass empty-360 кадрах сайдбар скрывается; строка 69 (`after-run-empty-360`) пишет «navigation collapsed out of frame». Строки 71 (`after-hunt-review-empty-360`), 73 (`after-reports-empty-360`), 75 (`after-copilot-empty-360`) этого не повторяют, но их утверждения («after load, chips fully visible») верны. Реальный дефект layout/overflow не скрывается → **P3-6**, не P2.

## Тесты и чистый worktree

- Дифф e2e `dfafbe9..d27bc34`: удалены только строки импорта (заменены на `viewportScreenshot`), старые full-page вызовы скринов и старый inline `applyBox.x`-чек в m12 (заменён более сильной проверкой x/y/width/height для Apply и Discard); `test.skip/only/fixme` не добавлены; прежние проверки сохранены и усилены.
- `ui-pass.spec.ts:13`: `SHOTS = path.join(artifactsDir, "ui-pass-shots")`; `artifactsDir` = `test-results/<runId>` (`e2e/support/env.ts:17-19`), `test-results/` в `.gitignore:23`; ссылок на `docs/evidence` в e2e нет (кроме комментария). Запуск спеки не пишет в tracked-файлы.
- Мои проверки в `wt-ui-pass-review-r2` @ `d27bc34`: `pnpm --dir apps/analyst-web test` → exit 0 (29 files / 272 tests passed); `build` → exit 0 (412 ms); `lint` → exit 0; `git status --short` после — пусто.
- Артефакты Engineer (не перезапускал Playwright сам): `09-45-13-477Z` содержит `ui-pass-shots` (11 файлов) и `playwright/`-результат; `09-45-50-685Z` m11-demo `summary.json` = PASS, 14 шагов, 0 non-passed, console errors 0; `09-47-30-495Z` m12 содержит 4 `ui-pass-copilot-*.png`.

## Остаточные P3 (advisory, не блокируют)

1. Hunt review: дублирующий badge у выбранной гипотезы — `HuntReviewQueuePage.tsx:299` (строка очереди) и `HuntReviewDetail.tsx:54` (шапка детали); на `after-hunt-review-1440.png` видно «Предложена · PROPOSED» дважды.
2. `HarnessReportDraftPanel.tsx:106-111`: в rejected-ветке badge «REJECTED · 0 доставок» + рядом `status-code` `REJECTED` (дубль, англ. код).
3. `status.ts:119-138`: `sessionStatus` не маппит `budget_stopped`/`cancelled` из `AgentSessionOut.status` — сырой код как label (neutral).
4. `CopilotThread.tsx:86-93`: `aria-controls` указывает на summary-div в свёрнутом виде и на full-text-div в раскрытом (нестабильная цель для AT).
5. Copilot: нет auto-scroll к новому сообщению; при viewport вверху Apply ниже фолда. В R2 e2e карточка центрируется и bbox Apply/Discard проверяется внутри 1440×900 и 360×800 (`m12-copilot.spec.ts:613-638`) — evidence стал честным, поведение приложения не менялось.
6. Манифест: строки 71/73/75 (hunt-review-empty-360 / reports-empty-360 / copilot-empty-360) не повторяют «navigation collapsed out of frame» (есть в строке 69 и line 140) — добавить для единообразия.
7. `m11-demo.spec.ts` и `m12-copilot.spec.ts` получили UTF-8 BOM (`EF BB BF` в начале первой строки) в rework — безвредно (lint exit 0), убрать при следующем касании.
8. Манифест не фиксирует run id источника курированных кадров; m11/m12-кадры взяты из pre-commit dirty-прогонов (09:42/09:43), а не из финальных clean-прогонов 09:45/09:47 на `71284ba` (состояния идентичны). Указать run id/commit для каждой партии. `after-sidebar-1440.png` побайтно равен `after-run-empty-1440.png` — безвредный дубль.
9. `after-hunt-review-360.png` прокручен к телу detail: origin-сводка/disclosure и нижний край кнопок решения вне кадра 800px; подпись «default closed origin disclosure» опирается на e2e-ассерт (`m11-demo.spec.ts:692-712`), а не на пиксели. Дополнить подпись «scrolled to detail» или переснять с origin-сводкой. `after-hunt-review-origin-open-1440.png` обрезает кнопки решения снизу (disclosure их сдвигает) — подпись этого и не заявляет.

## Итог R2

**PASS, P0 = P1 = P2 = 0.** Все 3 R1 P2 закрыты пересъёмкой и усиленными e2e-проверками; production-код не изменён; evidence-документ и манифест соответствуют файлам; 360-скрины честны (overflow проверяется до скрытия сайдбара, скрытие раскрыто в манифесте).

**Не проверено мной:** повторный прогон Playwright/ui-pass.spec в этом ревью (проверены свежие артефакты Engineer и код тестов; runtime smoke — Verifier R2), живой скринридер, merge в `main`/deploy (вне scope).
