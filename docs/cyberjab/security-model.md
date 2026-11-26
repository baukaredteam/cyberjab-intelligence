# Workforce access and customer isolation

Status: design revised after initial QA review. Independent re-verification and implementation are pending.

## M0 security findings

1. **Workforce identity.** Upstream `backend/main.py` uses `_enforce_server_mode_auth` for team-server API sessions. In workstation mode `get_current_user` can return the synthetic local administrator. Every customer-scoped entry point must require team-server mode, a verified workforce session and an explicit current customer permission. A platform administrator manages grants and does not inherit customer read access. In workstation mode, both the MSSP navigation and the corresponding API are unavailable. Preserve upstream workstation behavior.
2. **Customer-private storage and discovery.** Keep MSSP private data in an additive store. Legacy global history, indexing, shared AI state and search paths receive no customer-private records. Search and list queries apply customer authorization before calculating results, counts or facets. Customer-private search and caching are outside the first M1 slice. Before adding caching, partition on customer, permission scope and revision, and test cache behavior after a grant changes.
3. **Model egress.** Disable outbound inference for any analysis with customer-private context by default. Accept only a synthetic fixture adapter in development and verification. A separate reviewed policy must authorize any additional adapter. Verify that a configured upstream provider, retry, fallback or asynchronous execution cannot send customer-private inputs.

Additional review items include grant revocation during queued work, file and export permissions, retention enforcement and audit integrity. Each scoped artifact must retain its authorization context through regeneration, preview and download.

## Independent review update

- A P0 deployment configuration finding remains open. In team-server mode a workforce session is insufficient authorization to change deployment policy. Reject invalid modes, reserve deployment configuration for authorized administrators and enforce the team-server boundary across restarts. Preserve supported workstation configuration. Require independent verification before M1.
- Keep customer-private material out of both server-side legacy stores and browser IOC history. The existing IOC history uses IndexedDB. Treat browser storage as a separate persistence boundary and verify that a user or customer switch exposes no private history or credentials.
- Enforce default-deny customer-context inference at the provider boundary, including retry, fallback and background execution. Keep synthetic fixtures as the only supported M0 verification adapter. These are design requirements. No upstream runtime controls were added in this PR.

## Data and trust

| Boundary | Objects | Enforcement |
| --- | --- | --- |
| Workforce | Staff identity, role, customer membership | Reuse upstream team-server identity subject to review. Derive permissions server-side from current grants |
| Shared | Cleared providers, evidence records and versions, claims, source and claim assessments | Ingest under a provider allowlist. Trace lineage and enforce sharing and retention limits |
| Customer-private | Customer profile and revisions, PIRs, inventory, relevance, work items, hypotheses, reviews, findings, files and reports | Require grants on every access. Carry the customer ID through storage, indexes, queues, audit and exports |
| User-private | Settings and provider keys | Reuse the upstream personal vault subject to review. Keep keys out of logs and model prompts |
| Restricted | Instance secrets, entitlement and egress configuration | Scope access to authorized administrators and service identities. Audit changes |

Relationship sketch: WorkforceUser → CustomerGrant → Customer. Customer owns InventoryRevision, PIRRevision and RelevanceAssessment. Hypothesis owns immutable HypothesisRevision records and refers to evidence and assessment IDs plus the authorized customer revisions. HypothesisReview and ValidationOutcome refer to the exact hypothesis revision. AuditEvent captures actor, action, decision, resource and customer as applicable. Database constraints enforce customer consistency for scoped references. Audit events avoid raw provider or sensitive contents.

## Hypothesis Studio trust boundary

A server-authorized coordinator resolves only the staff member's allowed customers. It schedules one independent analysis per customer, rechecks authorization when work starts and on result access, and assembles inputs from the minimum approved fields. Provider text and model responses are untrusted. No model tool use or operation execution in this workflow. Validate model schema, evidence references, context and version before persisting. Only an authorized human advances review. Third-party inference requires separately approved data classification, egress and retention rules. Global triage reveals only permitted customers.

## Security verification

Use synthetic customer A and B, two analysts, a lead with explicitly enumerated grants and an administrator. Exercise positive and negative cases through normal UI and API entry points. Include guessed and nested IDs, list counts, search, assignments, cache reuse, exports, files, audit, queued work after grant revocation, mixed batch isolation, prompt context and external-content injection. Inspect structured test doubles for cross-customer model payloads. Check malformed records, stale revisions, concurrent approvals, retention, upgrade and backup/restore. Record actual commands, outcomes, blockers and independent reviewer findings.
