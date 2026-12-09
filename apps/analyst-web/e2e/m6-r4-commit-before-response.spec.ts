import fs from "node:fs";
import path from "node:path";

import { expect, test, type APIRequestContext } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { ensureArtifacts, identities, repoRoot } from "./support/env";
import { executeSql } from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

/**
 * Regression for the M6-R4 CI e2e failure: a mutating analyst route must
 * commit before its response body is sent. A deferred trigger slows COMMIT, so
 * a client GET issued right after the POST response would read the pre-commit
 * snapshot on the old code (approval: null) and the post-commit row after the
 * fix. The window is widened, not the semantics changed.
 */

const API = "/api/analyst/v1";
const ORG = "Northwind Aviation";
const STEWARD = "steward@cyberjab.local";
const FIXTURE = path.join(repoRoot, "fixtures", "organizations", "with-unknown-keys.yaml");

const INSTALL_SLOW_COMMIT = `
CREATE OR REPLACE FUNCTION customers.zz_slow_approval_commit()
RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
  PERFORM pg_sleep(0.25);
  RETURN NULL;
END
$fn$;
CREATE CONSTRAINT TRIGGER zz_slow_approval_commit
AFTER INSERT ON customers.revision_approvals
DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION customers.zz_slow_approval_commit();
`;

const REMOVE_SLOW_COMMIT = `
DROP TRIGGER IF EXISTS zz_slow_approval_commit ON customers.revision_approvals;
DROP FUNCTION IF EXISTS customers.zz_slow_approval_commit();
`;

type Customer = { id: string; name: string };
type Approval = { decision: string; approver_email: string | null; active: boolean };
type Revision = { id: string; revision_no: number; approval: Approval | null };
type ProfileResponse = {
  current_revision: { id: string; revision_no: number; approval: Approval | null } | null;
  approved_revision: { id: string } | null;
};

function bodyOf<T>(body: unknown): T {
  return body as T;
}

function fixtureDocument(): string {
  return fs
    .readFileSync(FIXTURE, "utf8")
    .replace(/^ {2}company:.*$/m, `  company: ${ORG}`)
    .replace(/^ {2}updated:.*$/m, `  updated: "commit-race-${Date.now()}"`);
}

test.describe.configure({ mode: "serial" });

let stewardApi: APIRequestContext;
let reviewerApi: APIRequestContext;
let customerId = "";

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  stewardApi = await apiContext(STEWARD);
  reviewerApi = await apiContext(identities.reviewer);
  const customers = await apiCall(stewardApi, "m6-commit-customers", "GET", `${API}/customers`);
  expect(customers.status).toBe(200);
  customerId = bodyOf<Customer[]>(customers.body).find((row) => row.name === ORG)?.id ?? "";
  expect(customerId).not.toBe("");
});

test.afterAll(async () => {
  try {
    executeSql(REMOVE_SLOW_COMMIT);
  } catch {
    // The server may be gone; the trigger is dropped below in the test body too.
  }
  await stewardApi?.dispose();
  await reviewerApi?.dispose();
  await stopAll();
});

test("profile approval is visible to the next GET under a slow commit", async () => {
  test.setTimeout(120_000);

  const current = await apiCall(
    stewardApi,
    "m6-commit-profile-current",
    "GET",
    `${API}/customers/${customerId}/profile`,
  );
  expect(current.status).toBe(200);
  const currentView = bodyOf<ProfileResponse>(current.body);
  expect(currentView.current_revision).not.toBeNull();

  const imported = await apiCall(
    stewardApi,
    "m6-commit-profile-import",
    "POST",
    `${API}/customers/${customerId}/profile-imports`,
    {
      yaml: fixtureDocument(),
      expected_revision: currentView.current_revision?.revision_no,
    },
  );
  expect(imported.status).toBe(200);
  const revision = bodyOf<Revision>(imported.body);
  expect(revision.approval).toBeNull();

  executeSql(INSTALL_SLOW_COMMIT);
  try {
    const approved = await apiCall(
      reviewerApi,
      "m6-commit-profile-approve",
      "POST",
      `${API}/customers/${customerId}/revisions/profile:approve`,
      {
        revision_id: revision.id,
        rationale: "M6-R4 commit-before-response regression.",
      },
    );
    expect(approved.status).toBe(200);
    expect(bodyOf<Revision>(approved.body).approval?.active).toBe(true);

    // No polling and no wait: the very next request has to see the commit.
    const profile = await apiCall(
      reviewerApi,
      "m6-commit-profile-get",
      "GET",
      `${API}/customers/${customerId}/profile`,
    );
    expect(profile.status).toBe(200);
    const view = bodyOf<ProfileResponse>(profile.body);
    expect(view.current_revision?.id).toBe(revision.id);
    expect(view.current_revision?.approval?.active).toBe(true);
    expect(view.approved_revision?.id).toBe(revision.id);
  } finally {
    executeSql(REMOVE_SLOW_COMMIT);
  }
});
