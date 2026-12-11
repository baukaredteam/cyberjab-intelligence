# M8 runtime evidence — cloud hypothesis channel and integration

- Contract base: `1677274f42b883cb8273d5043ce500cf57cf6680` (`origin/m8-integration`)
- Local integration branch before E6: `9055d178353205d02036fdf8aaaab847e7ddff48`
  (E1–E5 merged locally; not pushed)
- Migration head: **0042**
- `main`: `69ac34a2dfce9a3ce6e8ee929985265ea734227f` (untouched)

## 1. E6 join

Registered the already-built M8-A/C routers and the new read-only cloud router
on the shared analyst router:

| Path | Verb | Source |
|---|---|---|
| `/customers/{customer_id}/egress/sources/{source_id}` | GET | `egress_routes.py` |
| `/customers/{customer_id}/egress/sources/{source_id}/preview` | POST | `egress_routes.py` |
| `/customers/{customer_id}/egress/audit` | GET | `egress_routes.py` |
| `/customers/{customer_id}/feed-items/{item_id}/report-link` | GET | `report_link_routes.py` |
| `/customers/{customer_id}/feed-report-link-events` | GET | `report_link_routes.py` |
| `/customers/{customer_id}/cloud/model` | GET | `cloud_routes.py` |
| `/customers/{customer_id}/cloud/audit` | GET | `cloud_routes.py` |
| `/customers/{customer_id}/cloud/hypotheses/{proposal_id}` | GET | `cloud_routes.py` |
| `/customers/{customer_id}/cloud/hypotheses/{proposal_id}/context` | GET | `cloud_routes.py` |

The cloud projection is neutral: provider alias, neutral `modelRef`, and the two
server-side flags. Endpoint, key reference and organization literals are not in
any DTO (G-2). The UI shows the same neutral status read-only on the hypotheses
page; the existing `HypothesisDraftOut` panel is unchanged by name.

## 2. OpenAPI diff against `1677274` (structural)

```
paths added: 9
paths removed: 0
operations removed: 0, changed: 0
schemas added: 12 (CloudModelAuditOut, CloudModelProviderConfigOut,
  EgressAuditOut, EgressPolicyOut, EgressQueryArguments, EgressQueryWire,
  FeedReportLinkEventOut, FeedReportLinkOut, HypothesisProposalOut,
  QueryPreviewIn, QueryPreviewOut, ReportContextRef)
schemas removed: 0, changed: 0
```

`python export_openapi.py` exit 0; `contracts/operator/openapi.json`,
`main.py` and `operator_main.py` diff 0.

## 3. Gates (local, this worktree)

`powershell -File scripts/test.ps1 -DbTests -E2E` exit **0**:

| Step | Result |
|---|---|
| SQL probes 0027–0042 | all `ALL … CHECKS PASSED` lines, exit 0 |
| backend pytest | **889 passed**, 1 warning, 0 failed/0 error |
| frontend vitest | 13 files, **64 tests passed** |
| Playwright | **6 passed** (1.1m) |

Other gates:

| Gate | Result | Exit |
|---|---|---|
| `ruff check .` | All checks passed | 0 |
| `mypy app` | no issues, 156 files | 0 |
| `lint-imports` | 2 kept, 0 broken | 0 |
| denylist (`analyst+operator+dist+test-results`) | 0 hits / 5 terms / 140 files | 0 |
| `git diff --exit-code -- backend/alembic/versions` | no migration diff | 0 |
| `git diff --exit-code -- backend/app/main.py operator_main.py contracts/operator/openapi.json` | 0 | 0 |
| `git ls-remote origin refs/heads/main` | `69ac34a` | 0 |

`generated.ts` is regenerated from the snapshot; `pnpm generate:api` is
byte-stable after the commit.

## 4. Follow-up closures carried into E6

- **P2-1 audit durability:** `SqlCloudAuditSink.append` commits the append-only
  event on its own engine-bound session, so a route rollback cannot erase a
  `KILLED`/`FAILED`/`OK` row. Covered by
  `test_cloud_audit_survives_the_request_rollback` (real DB, rollback, then read
  with actor and `KILLED` payload).
- **P2 analysis cleanup:** the M8-B test cleanup deletes the full
  `analysis` tree (validation outcomes → observations → evidence →
  hypothesis revisions → hypotheses → steps → analyses) before the parent
  revision/report rows, under the existing temporary guard pattern. Covered by
  `test_reset_work_deletes_analysis_children_before_the_parent` (real DB).
- **P3 ReportContextRef:** `StoredProposal` now carries `content_digest`
  (`report.content_digest`) and `link_digest` (feed/LINKED digest); the payload
  persists both and the read-only context route returns them unmixed.

## 5. E1–E5 status

| Ticket | Status |
|---|---|
| E1 head-pins/waivers | merged locally; full suite 0 failed/0 error |
| E2 `feed:m8b-%` cleanup | merged locally; FK-safe (match + analysis children) |
| E3 point feed read | merged locally; one tenant-scoped row, one parse |
| E4 cloud audit/hardening | merged locally; SQL sink, KILLED, backoff, recursive refuse, host allowlist |
| E5 revision signature | merged locally; signature over the read revision digest |

## 6. M7 AC-04 / AC-13

M7 evidence marked both PARTIAL because `intel.feed_items.report_id` was never
written and `FeedItemRef` had no consumer. M8 closes both:

- **AC-04 (digest link):** M8-C resolves the feed item to an immutable report
  revision keyed by digest; `FeedItemOut.reportId` / `FeedReportLinkOut` expose
  it read-only. Verified by the M8-C suite and SQL probes 0041/0042.
- **AC-13 (agent feed consumption):** the M8-D bridge consumes
  `intel.authorized_feed_items`, reads the tenant-scoped revision, and produces
  one `PROPOSED` hypothesis under the human gate. Verified by the M8-D suite
  (60 tests) and the M8-B live adapter suite (33 tests).

M7 documents were not edited; this file is the PASS reference.

## 7. Not verified

- No GitHub CI run was executed from this environment, so there is no CI run URL
  in this file. All results above are local exit codes from this worktree.
- No live provider or Threadlinqs call was made; every cloud/egress path used a
  stub and the socket guard.
