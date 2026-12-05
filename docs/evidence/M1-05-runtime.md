# M1-05 Runtime Evidence

- Date: 2026-12-05
- Environment: Windows Server 2022, PostgreSQL 18.4, native dev run (`scripts/dev-start.ps1`).

## Delivered

- Analyst shell per the approved reference: permanent left navigation with all seven reference items (three marked `not in M1` and disabled), scope selector, DEV identity switcher (only in development builds), dark graphite theme with muted purple accent.
- React Router routes: `/` → `/intelligence`, `/intelligence`, `/intelligence/:reportId`, `/organizations`, `/reviews`, `/reports`, unknown → not found.
- Intelligence split view: main feed, needs-context section, independent-scroll detail drawer with Overview / Analysis / Evidence / History tabs, Escape closes the drawer.
- Prepared-card rendering: relevance factors with evidence fields, hypothesis brief, limitations, recommended route, bottom primary action (disabled until M1-06).
- Empty / loading / error states with accessible roles; TanStack Query data layer over the frozen typed contract; keyboard-operable controls.
- `/reviews` and `/reports` show honest empty states until M1-06.

## Verified

| Check | Result |
|---|---|
| `eslint` | PASS |
| `vitest` (nav items, disabled badges, identity switcher, org selector) | 2 passed |
| `tsc --noEmit && vite build` | PASS (exit 0) |
| Live stack: backend `/health`, `/ready` (runtime role verified), frontend 200 | PASS |
| Live `/api/analyst/v1/me` as limited | Only Organization A |
| Live feed as limited for Organization A | R1 with outcome MATCH |
| Backend `ruff` / `mypy` / `pytest` after the 503 change | PASS (see M1-04 evidence count + new suite run) |

## Known limitations

- Hypothesis editor, review queue and product drafts are M1-06; their buttons and pages say so instead of pretending to work.
- Playwright E2E proof is M1-07; this evidence is lint/build/live-smoke only.
