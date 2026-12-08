# M3-02 T3 — Final Runtime Verification & Release Gate

- Ticket: M3-02 (T3 — release gate and evidence; M3-02-C)
- Base commit: `3abc7ff0937072c8b2a292dea068b7f6bfa5bdb4` (`main`, `origin/main`)
- Release candidate: `49e4de1b7a5cce1c94df0c62908f58e32a9c2a81` (`m3-02`)
- Lineage: `3abc7ff` → `8cff26a` (T1 0026) → `baca07a`/`c415afc` (T2 reject + fixture author) → `49e4de1` (T2 rework)
- Date: 2026-12-08, America/Los_Angeles (UTC-08:00)
- Environment: Windows Server 2022, PostgreSQL 18.4 native, Node `v22.23.1`, pnpm `12.26.0`, uv `0.11.26`, Python `3.11.9`, Chromium (Chrome channel)
- Database: disposable `cyberjab_test`; roles `cyberjab_migrator` (owner) and `cyberjab_app` (runtime); rebuilt from reset → `downgrade base` → `upgrade 0026` → seed → fixtures → relevance
- Working tree at verification time: **clean** at `49e4de1`; `main` = `3abc7ff` not moved. No push/merge/deploy.
- **Recommendation: GO for the M3-02 release gate.** P0 = 0; P1 = 0; P2 = 0 merge blockers; P2-9 remains an explicit owner waiver; P3 follow-ups listed. Final GO is the owner's signature.

## 1. Gate and static checks

| # | Command | Exit | Result |
|---|---|---|---|
| 1 | `.\scripts\test.ps1 -DbTests -E2E` (Windows PowerShell 5.1, no redirection) | 0 | **300 pytest**, **43 vitest**, **2 Playwright**; DB rebuilt before pytest and again before Playwright; `alembic current = 0026 (head)` |
| 2 | `uv run --directory backend ruff check .` | 0 | All checks passed |
| 3 | `uv run --directory backend mypy app` | 0 | 80 source files, no issues |
| 4 | `uv run --directory backend lint-imports` | 0 | 2 contracts kept, 0 broken |
| 5 | SQL probes 0018–0026 (CI role split) | 0 × 9 | `0018=0 … 0026=0`; 0026 `ALL 0026 SELF-APPROVAL CHECKS PASSED` |
| 6 | `m3-e2e-prepare.mjs` (`EXPECTED_HEAD=0026`) | 0 | full `downgrade base` → `upgrade 0026` → seed/fixtures → relevance |

## 2. Full round-trip and red/green

`node scripts/m3-e2e-prepare.mjs` with `EXPECTED_HEAD=0026` (exit 0) performs, on the disposable DB:

1. reset application data (keep `alembic_version`);
2. `alembic downgrade base` — `0026 → 0025 → … → 0001` with `app.allow_security_regression=true`, `app.allow_pending_job_drop=true`, `app.allow_budget_history_drop=true`;
3. `alembic upgrade 0026` — `0001 → … → 0025 → 0026`;
4. seed, fixture import (3 profile revisions with author-audit), relevance recompute;
5. `alembic current` = `0026 (head)`.

Separately:

| Step | Exit | Result |
|---|---|---|
| `alembic downgrade 0026` **without** waiver | 1 | `0026 downgrade reopens self-approval; set app.allow_security_regression=true…`; version 0026, policy guard intact |
| `alembic downgrade 0026` with waiver | 0 | 0025; policy is the 0020 text |
| `0026_self_approval_probe.sql` on 0025 | **3** | red: self `APPROVED`/`REJECTED` allowed (00000) |
| `alembic upgrade head` | 0 | 0026; policy guard restored |
| `0026_self_approval_probe.sql` on 0026 | **0** | green: self `APPROVED`/`REJECTED` → 42501; legitimate reviewer `APPROVED` and `REJECTED` → `INSERT 0 1` |

**Data fingerprint** (approvals + profile revisions + audit ids/rows): `d2503d9327a3f2e08b57763a4f613743` at 0026, 0025 and 0026 again — **unchanged** (migration touches only `pg_policy`; no immutable row was updated/deleted).
**pg_policies fingerprint** (`revision_approvals` policy set): `b18a67dadd06949e1043feb65bfa1a12` at 0026; `2912e42086ab3bc569e6dab5e7eaf869` at 0025; `b18a67dadd06949e1043feb65bfa1a12` after re-upgrade — changes only for the guarded insert policy, round-trips exactly.

## 3. API negatives and REJECTED audit

Independent live probe on `49e4de1` (analyst app, `X-Dev-User` reviewer):

| Check | Result |
|---|---|
| 20 parallel reject of one current revision | **1 × 200 + 19 × 409**, 0 × 500 |
| Winner | `decision=REJECTED`, `approval.active=false` |
| DB approval | `approver_id=reviewer`, `correlation_id=t2-par-0` |
| Audit | `REVISION_REJECT`, actor=reviewer, `correlation_id=t2-par-0`, payload `entity_type/revision_no/content_digest` |
| Second decision (approve and reject) | 409 `CONFLICT` both directions |
| Self-reject (author=reviewer) | **403**, 0 approval, 0 `REVISION_REJECT` |
| Authorless revision | **403** (`The revision has no recorded author`), **not 500**, 0 approval |
| Stale revision | 409 `CONFLICT` |
| CUSTOMER_STEWARD / ANALYST reject | 403 `FORBIDDEN` |
| Wrong customer | 404 `NOT_FOUND` |
| Invalid body (missing revision_id) | 422 `VALIDATION` |

`_decide()` (shared by approve/reject): customer scope → REVIEWER → advisory lock → CAS → `author is None → 403` / `author == self → 403` → existing decision 409 → append-only `RevisionApproval(decision)` → audit `REVISION_APPROVE`/`REVISION_REJECT` with correlation → `active = decision == "APPROVED"`. Audit-failure rollback is covered by `test_customer_reject.py::test_reject_audit_failure_rolls_back` (500, no approval).

## 4. Counters and audit snapshots

| Metric | Clean T2 baseline | After reject probe |
|---|---|---|
| `intelligence.reports` | 2 | 2 |
| `customers.profile_revisions` | 3 (fixture) | 5 (fixture + self/authorless probe rows) |
| `customers.revision_approvals` | 0 | 1 (`REJECTED`, reviewer) |
| `governance.audit_events` | 3 (fixture author) | 6 |
| `REVISION_REJECT` audits | 0 | 1, correlation `t2-par-0` |
| `operations.ingestion_jobs` | 0 | 0 |

After the final clean prepare the database returns to the T2 baseline: reports=2, profile_revs=3 (each with one `PROFILE_IMPORT_COMMIT` author audit, actor=`fixture-importer`), approvals=0, audit=3, jobs=0.

## 5. Contracts and absence-of-leak

- `git diff 3abc7ff -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` shows **exactly one** new path: `/api/analyst/v1/customers/{customer_id}/revisions/{entity_type}:reject`; nothing removed.
- `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code` → 0; `generated.ts` in sync.
- `git diff 3abc7ff -- contracts/operator/openapi.json backend/app/main.py backend/app/operator_main.py` → 0; operator surface unchanged.
- No `mock-intake`, `/api/operator`, `adapter_calls`, `used_units`, `limit_units` or `OPERATOR_INGESTION_RETRY` in `contracts/analyst` or `apps/analyst-web` source/dist.
- Denylist `--require-all` over analyst + operator + backend/contracts/apps/scripts/db/docs: **0 hits / 5 terms / 242 files**.

## 6. P2/P3, defaults and waivers

From design-note §9/§10 (T3 P2 = 1, P3 = 1; plus T2-fix P3 follow-ups):

| ID | Severity | Item | Default / waiver |
|---|---|---|---|
| P2-6 | P2 | Seeded/legacy revisions without author-audit → fail closed | Closed by T2 importer + dev backfill; default = fail closed, never auto-approve. Inherited incident recorded below |
| P2-7 | P2 | Author in another tenant | 0020 customer/entity check + API scope: author in B → not approvable from A; author in A → OK. Covered by 0020/0026 probes and reject API scope tests |
| P2-8 | P2 | Forged `approver_id` via SQL | `approver_id = app.current_user_id()`; no GUC or mismatch → 42501 (probe 4a/4b) |
| P2-9 | **P2** | GUC `app.user_id` is self-asserted; no DB-level authenticated-principal proof | **Explicit owner waiver** (§10.2): keep the M3-01 GUC threat model; a separate operator/reviewer DB role/DSN is outside M3-02. This is the T3 P2-1 waiver |
| P2-10 | P2 | Second decision on the same revision (APPROVED↔REJECTED) | UNIQUE + existing check + `IntegrityError → 409`; covered by live probe and `test_second_decision_is_409_both_directions` |
| P2-11 | P2 | Downgrade 0026 without waiver reopens self-approval | Guard before DDL; probe on 0025 exit 3; re-upgrade restores 0026 |
| P3-12 | P3 | AUTHOR_ACTIONS drift vs SQL policy | Closed by T2 per-entity drift test (`test_sql_policy_actions_match_author_actions_per_entity`) |
| P3-13 | P3 | `ix_audit_events_revision_action` lacks `id DESC` tie-break | Follow-up (EXPLAIN; not a correctness blocker for one author action) |
| P3-14 | P3 | `REJECTED` does not yet block downstream review/analysis workflow transitions | Follow-up; current state is `RevisionApproval.decision`, no workflow predicate |
| P3-15 | P3 | `M3-02-T2-evidence/fixture-audit.log` is UTF-16LE with BOM (Git binary), not UTF-8 | Follow-up: resave as UTF-8; `report.md` and `backfill.log` are valid UTF-8 |
| P3-16 | P3 | Default backfill refusal prints a Python traceback (`ValueError`) rather than a short CLI message | Follow-up UX; no INSERT occurs |
| P3-17 | P3 | `--allow-non-fixture` emits no explicit warning beyond its output | Follow-up: emit a warning when explicitly widening scope |

**Inherited self-approval incident (recorded, not silently accepted):** T1 found 3 fixture-imported profile revisions with no author-audit (`import_fixtures.py` passed `actor_id=None`), so they fail closed under 0026. T2 fixed the importer to pass the non-human `fixture-importer@cyberjab.local` and added a dev-DB backfill (2 audit rows, `occurred_at = revision.created_at`, correlation `backfill-m3-02-fixture-author`, INSERT-only). Fresh DB now has 3/3 profile revisions with author-audit; dev DB has 2 backfilled rows / 0 approvals; no immutable revision was mutated. The incident is an owner-visible data-quality item, not a silent risk.

## 7. Verdict

**GO recommendation for M3-02** on `49e4de1`: 300 pytest / 43 vitest / 2 Playwright, all static checks, SQL probes 0018–0026, full downgrade/upgrade round-trip, red/green self-approval, API negatives, contract sync, denylist and fingerprints are green. No merge blockers. P2-9 remains an explicit owner waiver; P3 follow-ups are listed above. The final GO is the owner's signature; merge/push/deploy were not performed.

## 8. Not verified

- Remote GitHub Actions (YAML and the same local commands were validated locally).
- `pip-audit` / `pnpm audit`.
- Production deploy/preflight and real data.
- Firefox/WebKit and mobile layouts.
- Load beyond the 20-writer probes.

## Evidence artifacts

- Full gate and round-trip logs; red/green probe logs (`red-0025.log`, `green-0026.log`); reject live probe JSON; denylist report (0 hits / 5 terms / 242 files); fingerprints above.
