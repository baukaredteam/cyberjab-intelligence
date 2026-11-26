# 0002 Customer Registry boundaries

Status: accepted for isolated M1 development. Delivery acceptance is pending.

Require a verified workforce session in team-server mode for every Customer Registry operation. Keep existing MANTIS workforce roles. A dedicated create permission allows creation of a new customer and, in the same transaction, an explicit grant to the creator. Record both actions in the audit trail. Administrators may manage grants and access the minimum customer metadata needed for that work. Reading customer content always requires an explicit grant. Administrators may assign grants to other workforce users. Reject direct self-assignment. Use the same 404 for inaccessible and missing customer content. Apply authorization in list queries before counting or pagination. Enforce revocation on the next request.

Use a separate SQLite store with a versioned schema, immutable customer UUIDs, one active grant per customer and workforce identity, revocation history, and append-only audit events. Validate workforce identities through the existing workforce store. Persist the profile, creator grant and audit records atomically. Audit identifiers, decisions and timestamps without raw customer content or secrets. Keep customer-private records out of legacy stores and browser persistence.

The first slice covers creation, list, reopen and audit, with a controlled way to provision test grants. It has no model calls, background jobs, customer search, cache, exports, files or live integrations. Keep browser state in memory and clear it on logout or identity change. Verify with two synthetic customers and independent staff assignments, an unassigned staff member and an administrator without a content grant. Prove persistence after restart, denial by ID, revocation, absence of customer data in legacy and browser stores, and no provider calls even when a provider is configured. Exercise the original login and workstation behavior.

Before adding inference, require an explicit default-deny customer-context policy across providers, retries, fallback, jobs and CLI adapters. Assess administration of upstream provider settings and the boundary of manual submission separately.

The deployment-policy candidate was independently verified at `cdbcf024d123f778a09dfd916b5c37a85e5b75a5`. See [PR 2](https://github.com/baukaredteam/cyberjab-intelligence/pull/2). This design permits implementation on synthetic data in an isolated branch. Integration and release require independent verification of the combined changes and explicit owner authorization.
