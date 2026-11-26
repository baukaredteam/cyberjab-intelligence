# Workforce access and customer isolation

Status: proposed controls, pending independent review and implementation.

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
