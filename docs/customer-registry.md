# Customer Registry — isolated CTI-14 slice

Implements the boundaries accepted in [ADR 0002 at 916e20b](https://github.com/baukaredteam/cyberjab-intelligence/blob/916e20b/docs/adr/0002-customer-registry-boundaries.md).
This is synthetic-only, single-worker development. Delivery acceptance and the
combined application verification with [deployment-policy PR 2](https://github.com/baukaredteam/cyberjab-intelligence/pull/2)
remain required. Do not treat a draft PR as integration or release approval.

## User flow

Use the existing MANTIS workforce login in team-server mode. Customer Registry
appears in the sidebar after its server-authorized context resolves. An assigned
staff member can create, list and open customer profiles. The form accepts a
name and description. Profiles have server-generated immutable UUIDs and a
single immutable first revision. Editing is intentionally absent in this slice.

Creation requires a dedicated permission, not an admin role. Creation commits
the profile, explicit creator grant, and two audit records together. Creation
permissions default to absent. An administrator can provision another active
workforce user's create permission and grants, but cannot directly assign them
to itself. This is the controlled fixture-provisioning boundary; no SQL endpoint
or new workforce role is introduced. Users & Team remains the upstream identity
management interface; existing `GET /api/auth/users` provides workforce IDs for
the Registry permission form/API.

Administrators without a content grant see only UUID/creation metadata needed
to administer grants and their history, not profile names/descriptions. Another
authorized administrator can assign a grant to an administrator. Missing and
inaccessible content return the same 404. Lists filter grants before count and
pagination. Revocation takes effect on the next request. A valid workforce
session alone never supplies a customer grant.

## HTTP boundary

All operations below require verified workforce identity in team-server mode.
Workstation returns 403 and the Registry navigation stays hidden. Upstream
workstation and login behavior are retained. A shared `workforce_auth` module
contains the existing session resolver without changing its algorithm.

| Endpoint | Permission |
| --- | --- |
| GET `/api/mssp/registry/context` | Active workforce session; own create capability/admin metadata capability |
| POST `/api/mssp/customers` | Explicit create permission; name/description only |
| GET `/api/mssp/customers?limit=50&offset=0` | Current grants only; bounded pagination |
| GET `/api/mssp/customers/{uuid}` | Current content grant, including for administrators |
| PUT `/api/mssp/admin/create-permissions/{user_id}` | Admin; strict boolean `enabled`; enabling direct self-assignment rejected |
| GET `/api/mssp/admin/customers` | Admin; IDs/timestamps and grant history only |
| PUT `/api/mssp/admin/customers/{uuid}/grants/{user_id}` | Admin; active workforce target; direct self-assignment rejected |
| DELETE `/api/mssp/admin/customers/{uuid}/grants/{user_id}` | Admin; revoke active grant, retain history |
| GET `/api/mssp/admin/audit?limit=100&offset=0` | Admin; bounded identifier-only security audit |

Registry responses use `Cache-Control: no-store`, including handled errors.
Invalid input is 422, missing/invalid session 401, permission refusal 403,
inaccessible/missing content 404, storage/schema/audit unavailability 503.
Successful private reads are not returned when their audit cannot be committed.
Authentication-level refusals are observed in the existing application logging
boundary; customer service allow/deny events persist in its private audit.

## Persistence and boundaries

The separate store is `backend/customer_private/registry.db`, outside legacy
`backend/data`. The directory is ignored by Git. Operators must preserve this
directory with the existing workforce DB when restarting the same installation.
No credentials are copied into the Registry. The active workforce store is
consulted for actors and grant targets; SQLite does not claim a cross-database
foreign key to workforce users.

Schema version 1 uses WAL, foreign keys, busy timeout and transactional schema
initialization. Unknown schema versions fail closed. There is one active grant
per customer/identity, with revocation history. Customer content revision 1 is
immutable. Audit is append-only through database update/delete guards and
contains identifiers, actions, decisions, target identities and timestamps;
it has no profile text, tokens or provider secrets. There is no deletion/export
contract, production retention policy or rollback that silently drops records.

The new service/router have no AI/provider, legacy history or background-job
dependencies. Existing upstream AI features are not rewritten or disabled.
Before any future customer-context inference, enforce the separate default-deny
policy from ADR 0002; manual submission/upstream provider administration remains
a separate review boundary.

The browser uses only DOM/in-memory state. Customer selection is not a global
server singleton. Logout/identity change/page exit clear private view state;
late responses from the previous identity/view are discarded. Profile text is
rendered as text, not HTML. No profile data goes into localStorage, IndexedDB,
service worker caches or IOC history. Existing upstream session-token storage
is unchanged.

## Verification

Install the existing Python requirements into an isolated environment. Run from
the repository root:

```
python backend/test_customer_registry.py -v
python backend/test_customer_registry_http.py -v
```

The HTTP test copies only needed Python sources to disposable storage. It
executes unchanged upstream auth route functions compiled from `main.py`, the
real workforce DB/session verifier, and the production Registry router. It does
not import all of `main.py` or claim a full startup smoke test. External sockets
and DNS are rejected; loopback IPC needed by the Windows event loop is allowed.
It verifies a fresh process reopening the same profile/grants/audit. A synthetic
upstream-compatible AI settings DB is configured but unchanged and no AI module
is imported. Private profile content never reaches legacy DB fixtures.

To exercise compatibility with PR 2 without merging it, export that PR's pinned
`deployment_config.py` and `deployment_routes.py` to a temporary directory and
set `CTI14_PR2_FIXTURE_DIR` to that directory before running the HTTP tests. This
tests module/router composition, not a merged full application. The default
test run explicitly skips this case when the overlay is unavailable.

For DOM tests, install test-only `jsdom@26.1.0` outside the app, expose that
installation's `node_modules` through `NODE_PATH`, and run:

```
node frontend/test-customer-registry.cjs
```

The DOM harness checks creation/opening, identity switch with a late response,
revocation/refresh, admin metadata, workstation and forbidden browser storage.
It does not replace an independent real-browser smoke test of the complete UI.

Independent QA must repeat the two-customer matrix on the exact delivery SHA,
perform full combined startup/auth/browser smoke with PR 2, review upgrade and
recovery, and run the upstream preservation suite in a complete isolated
dependency environment. No merge, deployment or live integration is performed
by these tests.
