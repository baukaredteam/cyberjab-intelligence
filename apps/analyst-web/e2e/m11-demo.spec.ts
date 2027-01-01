import { createHash, randomUUID } from "node:crypto";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { apiCall, apiContext } from "./support/api";
import { ensureArtifacts, identities, repoRoot } from "./support/env";
import {
  executeSql,
  finalizeEvidence,
  runStep,
  screenshot,
  viewportScreenshot,
  watchPage,
  writeArtifact,
} from "./support/evidence";
import { startAll, stopAll } from "./support/servers";

/**
 * End-to-end demo on MINIMAL SYNTHETIC TEST DATA.
 *
 * The owner's live SIEM logs, feed token and cloud LLM key are not used. Every
 * report, profile, inventory revision and canary below is synthetic. The
 * harness executes no SIEM query: the analyst copies the AQL draft and enters
 * manual hunt results through the Run sheet.
 */

const API = "/api/analyst/v1";
const ORG_NAME = "Meridian Fintech";

// v2 (HARNESS_HYPOTHESIS_V2 default) needs code-extractable atoms in the
// verified quotes; the sentences below carry a process image, a command flag
// and a path so S2 yields contract-valid proposals instead of EMPTY_HYPOTHESES.
const QUOTE_A =
  "The loader executes PowerShell commands via technique T1059.001 on Windows hosts, " +
  "spawning powershell.exe with the -EncodedCommand flag and dropping " +
  "C:\\Users\\public\\Downloads\\invoice.doc before execution.";
const QUOTE_B =
  "Persistence uses a scheduled task via technique T1053.005 on Windows hosts, " +
  "launching svcrun.exe from C:\\Windows\\Temp with the -ru flag on startup.";
const CANARY_PII = "CANARY_M11_PII_198.51.100.77";
const CANARY_SECRET = "CANARY_M11_SECRET_sk-do-not-render";
const REPORT_BODY =
  "SYNTHETIC TEST DATA ONLY. " +
  `${QUOTE_A} ${QUOTE_B} ` +
  `Unrelated raw log canary ${CANARY_PII} ${CANARY_SECRET} must never reach the DOM.`;
const TITLE = "M11-08 SYNTHETIC demo report";
const CANCEL_TITLE = "M11-08 SYNTHETIC cancel report";
const SIGMA_RULE =
  "title: PowerShell process creation\n" +
  "detection:\n" +
  "  selection:\n" +
  "    CommandLine|contains: powershell\n" +
  "    Image|endswith: svchost\n" +
  "  condition: selection\n";
const SPLUNK_QUERY = 'index=main CommandLine="*powershell*"';
const LOG_SOURCE_TYPE = "windows_sysmon";

const runTag = randomUUID().slice(0, 8);
const REPORT_ID = randomUUID();
const REPORT_REVISION_ID = randomUUID();
const CANCEL_REPORT_ID = randomUUID();
const CANCEL_REPORT_REVISION_ID = randomUUID();
const MATCH_ID = randomUUID();
const MATCH_REVISION_ID = randomUUID();
const CANCEL_MATCH_ID = randomUUID();
const CANCEL_MATCH_REVISION_ID = randomUUID();
const PROFILE_REVISION_ID = randomUUID();
const INVENTORY_REVISION_ID = randomUUID();
const MCP_SOURCE_ID = randomUUID();
const FEED_SOURCE_ID = randomUUID();
const FEED_ITEM_ID = randomUUID();
const PROMOTED_ANALYSIS_ID = randomUUID();
const PROMOTED_HYPOTHESIS_ID = randomUUID();
const PROMOTED_REVISION_ID = randomUUID();
const DEMO_DIGEST = createHash("sha256").update(REPORT_BODY, "utf8").digest("hex");
const CANCEL_DIGEST = createHash("sha256")
  .update(`${REPORT_BODY} cancel ${runTag}`, "utf8")
  .digest("hex");
const PROFILE_DIGEST = createHash("sha256")
  .update(`m11-profile-${runTag}`, "utf8")
  .digest("hex");
const INVENTORY_DIGEST = createHash("sha256")
  .update(`m11-inventory-${runTag}`, "utf8")
  .digest("hex");

type Customer = { id: string; name: string };
type Me = { id: string; email: string; roles: string[] };

let analystCtx: APIRequestContext;
let reviewerCtx: APIRequestContext;
let limitedCtx: APIRequestContext;
let customerId = "";
let foreignCustomerId = "";
let analystId = "";
let reviewerId = "";
let demoRunId = "";
let cancelRunId = "";

function sqlText(value: string): string {
  return `'${value.replace(/'/g, "''")}'`;
}

function parseRow(output: string): number[] {
  const line = output
    .split(/\r?\n/)
    .map((row) => row.trim())
    .filter((row) => /^\d+(\s*\|\s*\d+)+$/.test(row))
    .pop();
  return line ? line.split("|").map((value) => Number(value.trim())) : [];
}

function seedDatabase(): void {
  const profileContent = {
    sector: "finance",
    geo: ["Singapore"],
    platforms: [LOG_SOURCE_TYPE],
    technologies: [LOG_SOURCE_TYPE, "website"],
    website: "https://meridian.example",
  };
  const inventoryContent = {
    siem: [
      {
        name: "qradar",
        scope: "customer",
        source: "qradar",
        status_code: "verified",
      },
    ],
    log_sources: [
      {
        name: LOG_SOURCE_TYPE,
        scope: "customer",
        source: "synthetic-vpn",
        status_code: "verified",
      },
    ],
    // v2 G3/G4 derive the AQL field schema source-scoped from the pinned
    // inventory, so the sampled fields must carry the telemetry source token
    // (windows_sysmon) and cover every required field, including User.
    fields: ["CommandLine", "Image", "ParentImage", "User"].map((name) => ({
      name,
      scope: "customer",
      source: LOG_SOURCE_TYPE,
      status_code: "verified",
      gap_reason: null,
      last_validated_at: "2026-12-01T00:00:00+00:00",
    })),
    retentionDays: 90,
  };
  const rawFeed = {
    title: TITLE,
    summary: REPORT_BODY,
    sigma: [SIGMA_RULE],
    splunk: [SPLUNK_QUERY],
  };
  const sql = `
DO $$
DECLARE
  v_profile_revision_no integer;
  v_inventory_revision_no integer;
BEGIN
  SELECT COALESCE(MAX(revision_no), 0) + 1
    INTO v_profile_revision_no
  FROM customers.profile_revisions
  WHERE customer_id = CAST(${sqlText(customerId)} AS uuid);

  INSERT INTO customers.profile_revisions
    (id, customer_id, revision_no, content, content_digest)
  VALUES
    (CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), v_profile_revision_no,
     CAST(${sqlText(JSON.stringify(profileContent))} AS jsonb),
     ${sqlText(PROFILE_DIGEST)});
  INSERT INTO customers.revision_approvals
    (id, customer_id, entity_type, revision_id, revision_no, content_digest,
     decision, approver_id, rationale, correlation_id)
  VALUES
    (CAST(${sqlText(randomUUID())} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     'profile', CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), v_profile_revision_no,
     ${sqlText(PROFILE_DIGEST)}, 'APPROVED',
     CAST(${sqlText(reviewerId)} AS uuid), 'm11-08 synthetic approval',
     ${sqlText(`m11-08-profile-${runTag}`)});

  SELECT COALESCE(MAX(revision_no), 0) + 1
    INTO v_inventory_revision_no
  FROM customers.inventory_revisions
  WHERE customer_id = CAST(${sqlText(customerId)} AS uuid);

  INSERT INTO customers.inventory_revisions
    (id, customer_id, revision_no, content, content_digest, schema_marker, created_by)
  VALUES
    (CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), v_inventory_revision_no,
     CAST(${sqlText(JSON.stringify(inventoryContent))} AS jsonb),
     ${sqlText(INVENTORY_DIGEST)}, 'm11-08-v1', CAST(${sqlText(analystId)} AS uuid));
  INSERT INTO customers.revision_approvals
    (id, customer_id, entity_type, revision_id, revision_no, content_digest,
     decision, approver_id, rationale, correlation_id)
  VALUES
    (CAST(${sqlText(randomUUID())} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     'inventory', CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid), v_inventory_revision_no,
     ${sqlText(INVENTORY_DIGEST)}, 'APPROVED',
     CAST(${sqlText(reviewerId)} AS uuid), 'm11-08 synthetic approval',
     ${sqlText(`m11-08-inventory-${runTag}`)});
  INSERT INTO customers.field_catalog_entries
    (id, customer_id, inventory_revision_id, name, scope, source, status_code)
  VALUES
    ${["CommandLine", "Image", "ParentImage"]
      .map(
        (name) =>
          `(CAST(${sqlText(randomUUID())} AS uuid), CAST(${sqlText(customerId)} AS uuid), ` +
          `CAST(${sqlText(INVENTORY_REVISION_ID)} AS uuid), ${sqlText(name)}, ` +
          `'customer', '${LOG_SOURCE_TYPE}', 'verified')`,
      )
      .join(",\n    ")};

  INSERT INTO intelligence.reports (id, source_key)
  VALUES
    (CAST(${sqlText(REPORT_ID)} AS uuid), ${sqlText(`feed:m11-08-demo-${runTag}`)}),
    (CAST(${sqlText(CANCEL_REPORT_ID)} AS uuid), ${sqlText(`feed:m11-08-cancel-${runTag}`)});

  INSERT INTO intelligence.report_revisions
    (id, report_id, revision_no, title, summary, affected_platforms,
     applicability, sectors, geography, content_digest)
  VALUES
    (CAST(${sqlText(REPORT_REVISION_ID)} AS uuid), CAST(${sqlText(REPORT_ID)} AS uuid),
     1, ${sqlText(TITLE)}, ${sqlText(REPORT_BODY)}, ARRAY['${LOG_SOURCE_TYPE}'],
     'exhaustive', ARRAY['finance'], ARRAY['Singapore'], ${sqlText(DEMO_DIGEST)}),
    (CAST(${sqlText(CANCEL_REPORT_REVISION_ID)} AS uuid),
     CAST(${sqlText(CANCEL_REPORT_ID)} AS uuid),
     1, ${sqlText(CANCEL_TITLE)}, ${sqlText(`${REPORT_BODY} cancel ${runTag}`)},
     ARRAY['${LOG_SOURCE_TYPE}'], 'exhaustive', ARRAY['finance'],
     ARRAY['Singapore'], ${sqlText(CANCEL_DIGEST)});

  INSERT INTO relevance.matches (id, customer_id, report_id)
  VALUES
    (CAST(${sqlText(MATCH_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     CAST(${sqlText(REPORT_ID)} AS uuid)),
    (CAST(${sqlText(CANCEL_MATCH_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     CAST(${sqlText(CANCEL_REPORT_ID)} AS uuid));

  INSERT INTO relevance.match_revisions
    (id, match_id, customer_id, report_id, report_revision_id,
     profile_revision_id, revision_no, rule_version, outcome, rationale,
     factors, content_digest, actor)
  VALUES
    (CAST(${sqlText(MATCH_REVISION_ID)} AS uuid), CAST(${sqlText(MATCH_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), CAST(${sqlText(REPORT_ID)} AS uuid),
     CAST(${sqlText(REPORT_REVISION_ID)} AS uuid),
     CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), 1, 'relevance-v1', 'MATCH',
     'm11-08 synthetic demo match', '[]'::jsonb, ${sqlText(DEMO_DIGEST)}, 'system'),
    (CAST(${sqlText(CANCEL_MATCH_REVISION_ID)} AS uuid),
     CAST(${sqlText(CANCEL_MATCH_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     CAST(${sqlText(CANCEL_REPORT_ID)} AS uuid),
     CAST(${sqlText(CANCEL_REPORT_REVISION_ID)} AS uuid),
     CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), 1, 'relevance-v1', 'MATCH',
     'm11-08 synthetic cancel match', '[]'::jsonb, ${sqlText(CANCEL_DIGEST)}, 'system');

  UPDATE relevance.matches
  SET current_revision_id = CAST(${sqlText(MATCH_REVISION_ID)} AS uuid),
      effective_revision_id = CAST(${sqlText(MATCH_REVISION_ID)} AS uuid)
  WHERE id = CAST(${sqlText(MATCH_ID)} AS uuid);
  UPDATE relevance.matches
  SET current_revision_id = CAST(${sqlText(CANCEL_MATCH_REVISION_ID)} AS uuid),
      effective_revision_id = CAST(${sqlText(CANCEL_MATCH_REVISION_ID)} AS uuid)
  WHERE id = CAST(${sqlText(CANCEL_MATCH_ID)} AS uuid);

  INSERT INTO intel.mcp_sources
    (id, customer_id, scope_key, url, auth_mode, auth_secret_ref,
     tool_allowlist, sync_schedule, enabled, source_reliability, status)
  VALUES
    (CAST(${sqlText(MCP_SOURCE_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)},
     ${sqlText(`https://intel.feed.example/mcp/m11-08-${runTag}`)},
     'token_header', 'vault://m11-08/synthetic/demo-ref',
     ARRAY['get_report'], 'interval:15m', false, 'B', 'ACTIVE');

  INSERT INTO intel.feed_sources
    (id, customer_id, scope_key, mcp_source_id, channel_key,
     source_reliability, status)
  VALUES
    (CAST(${sqlText(FEED_SOURCE_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(MCP_SOURCE_ID)} AS uuid),
     ${sqlText(`m11-08-${runTag}`)}, 'B', 'ACTIVE');

  INSERT INTO intel.feed_items
    (id, customer_id, scope_key, source_id, external_id, content_digest,
     raw, tlp, report_id)
  VALUES
    (CAST(${sqlText(FEED_ITEM_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     ${sqlText(`customer:${customerId}`)}, CAST(${sqlText(FEED_SOURCE_ID)} AS uuid),
     ${sqlText(`m11-08-demo-${runTag}`)}, ${sqlText(DEMO_DIGEST)},
     CAST(${sqlText(JSON.stringify(rawFeed))} AS jsonb), 'CLEAR',
     CAST(${sqlText(REPORT_ID)} AS uuid));

  INSERT INTO analysis.analyses
    (id, customer_id, report_id, match_revision_id, profile_revision_id,
     title, created_by)
  VALUES
    (CAST(${sqlText(PROMOTED_ANALYSIS_ID)} AS uuid), CAST(${sqlText(customerId)} AS uuid),
     CAST(${sqlText(REPORT_ID)} AS uuid), CAST(${sqlText(MATCH_REVISION_ID)} AS uuid),
     CAST(${sqlText(PROFILE_REVISION_ID)} AS uuid), 'M11-08 promoted analysis',
     CAST(${sqlText(analystId)} AS uuid));

  INSERT INTO analysis.hypotheses
    (id, analysis_id, customer_id, author_id, status, current_revision_id)
  VALUES
    (CAST(${sqlText(PROMOTED_HYPOTHESIS_ID)} AS uuid),
     CAST(${sqlText(PROMOTED_ANALYSIS_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), CAST(${sqlText(analystId)} AS uuid),
     'APPROVED', NULL);

  INSERT INTO analysis.hypothesis_revisions
    (id, hypothesis_id, customer_id, revision_no, statement, rationale,
     alternatives, criteria, content_digest, author_id)
  VALUES
    (CAST(${sqlText(PROMOTED_REVISION_ID)} AS uuid),
     CAST(${sqlText(PROMOTED_HYPOTHESIS_ID)} AS uuid),
     CAST(${sqlText(customerId)} AS uuid), 1,
     'Manually promoted analysis hypothesis for harness memory.',
     'synthetic rationale', 'none', 'scope',
     ${sqlText(createHash("sha256").update("Manually promoted analysis hypothesis for harness memory.", "utf8").digest("hex"))},
     CAST(${sqlText(analystId)} AS uuid));

  UPDATE analysis.hypotheses
  SET current_revision_id = CAST(${sqlText(PROMOTED_REVISION_ID)} AS uuid)
  WHERE id = CAST(${sqlText(PROMOTED_HYPOTHESIS_ID)} AS uuid);
END $$;
`;
  executeSql(sql);
}

async function clickStart(page: Page, previousId: string): Promise<string> {
  await page.getByTestId("harness-start-run").click();
  await expect
    .poll(
      async () => {
        const summary = page.getByTestId("harness-run-summary");
        if ((await summary.count()) === 0) {
          return "";
        }
        const id = await summary.getAttribute("data-run-id");
        return id && id !== previousId ? id : "";
      },
      { timeout: 15_000 },
    )
    .not.toBe("");
  const id = await page.getByTestId("harness-run-summary").getAttribute("data-run-id");
  expect(id).toBeTruthy();
  return id ?? "";
}

/** Waits until the H1 ApprovalRequest card and its action row finish the entrance motion. */
async function settleApprovalRequest(page: Page): Promise<void> {
  const detail = page.getByTestId("hunt-review-detail");
  await expect(detail).toBeVisible();
  await expect
    .poll(
      async () =>
        detail.evaluate((element) => {
          const card = element.firstElementChild;
          if (!card) return "missing";
          const nodes = [card, ...card.querySelectorAll<HTMLElement>("div, dl, dt, dd, button")].filter(
            (node) => {
              const inline = node.getAttribute("style") ?? "";
              return inline.includes("opacity") || inline.includes("transform");
            },
          );
          const moving = nodes.filter((node) => {
            const style = getComputedStyle(node);
            const opacity = Number(style.opacity);
            const transform = style.transform;
            let identity = transform === "none";
            if (!identity) {
              try {
                const matrix = new DOMMatrixReadOnly(transform);
                identity =
                  Math.abs(matrix.a - 1) < 0.001 &&
                  Math.abs(matrix.d - 1) < 0.001 &&
                  Math.abs(matrix.b) < 0.001 &&
                  Math.abs(matrix.c) < 0.001 &&
                  Math.abs(matrix.e) < 0.25 &&
                  Math.abs(matrix.f) < 0.25;
              } catch {
                identity = true;
              }
            }
            return opacity < 0.999 || !identity;
          });
          return moving.length === 0
            ? "settled"
            : `${moving.length} moving: ${moving
                .map((node) => `${node.tagName}.${node.className.slice(0, 24)} ${getComputedStyle(node).opacity} ${getComputedStyle(node).transform}`)
                .join(" | ")}`;
        }),
      { timeout: 5_000 },
    )
    .toBe("settled");
  // Two frames so the settled styles are painted before the screenshot.
  await page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
      ),
  );
}

/**
 * P2-1 (v2 review detail): the three H1 decision CTAs stay reachable; each is
 * scrolled into the pane and must sit completely in the 1440x900 viewport. The
 * v2 assessment panel makes the card taller than one screen, so the pane scrolls.
 */
async function expectHuntReviewCtasInViewport(page: Page): Promise<void> {
  for (const testId of ["hunt-review-accept", "hunt-review-request-changes", "hunt-review-reject"]) {
    const control = page.getByTestId(testId);
    await expect(control, `${testId} visible`).toBeVisible();
    await control.scrollIntoViewIfNeeded();
    await expect(control, `${testId} fully in the 1440x900 viewport`).toBeInViewport({
      ratio: 1,
    });
    const box = await control.boundingBox();
    expect(box, `${testId} box`).not.toBeNull();
    expect(box!.y, `${testId} top`).toBeGreaterThanOrEqual(0);
    expect(box!.y + box!.height, `${testId} bottom`).toBeLessThanOrEqual(900);
  }
  const scroll = await page.evaluate(() => ({ windowY: window.scrollY }));
  expect(scroll.windowY, "the window never scrolls; the review pane scrolls inside").toBe(0);
}

async function openReviewNoteDetails(page: Page): Promise<void> {
  const details = page.getByTestId("hunt-review-note-details");
  await expect(details).toBeVisible();
  const open = await details.evaluate((element) => (element as HTMLDetailsElement).open);
  if (!open) {
    await details.locator(":scope > summary").click();
  }
  await expect(details).toHaveAttribute("open", "");
  await expect(page.getByTestId("hunt-review-note")).toBeVisible();
}

async function assertNoSensitiveDom(page: Page): Promise<void> {
  const dom = await page.evaluate(
    () =>
      document.body.innerHTML +
      "|" +
      Array.from(document.querySelectorAll("textarea,input"))
        .map((element) => (element as HTMLInputElement).value)
        .join("|"),
  );
  expect(dom).not.toContain("Run in QRadar");
  expect(dom).not.toContain(CANARY_PII);
  expect(dom).not.toContain(CANARY_SECRET);
  expect(dom).not.toContain("vault://");
}

function removedCount(base: unknown, current: unknown, pointer = ""): string[] {
  if (base === null || typeof base !== "object") {
    return current === undefined ? [pointer || "$"] : [];
  }
  if (current === null || typeof current !== "object") {
    return [pointer || "$"];
  }
  if (Array.isArray(base)) {
    if (!Array.isArray(current)) {
      return [pointer || "$"];
    }
    return base.flatMap((item, index) =>
      removedCount(item, current[index], `${pointer}[${index}]`),
    );
  }
  const baseRecord = base as Record<string, unknown>;
  const currentRecord = current as Record<string, unknown>;
  return Object.keys(baseRecord).flatMap((key) => {
    if (!(key in currentRecord)) {
      return [`${pointer}/${key}`];
    }
    return removedCount(baseRecord[key], currentRecord[key], `${pointer}/${key}`);
  });
}

const M13_APPROVED_SOURCE_REFS_ITEMS_POINTER =
  "/components/schemas/ExportOut/properties/source_refs/items";
const M13_APPROVED_SOURCE_REFS_REMOVED_POINTER = `${M13_APPROVED_SOURCE_REFS_ITEMS_POINTER}/$ref`;

// M13 H-04 / OQ-05 (H-01 §2): the only owner-approved non-additive OpenAPI delta is
// ExportOut.source_refs.items changing from SourceRefOut $ref to the two-ref anyOf.
function isApprovedM13ExportSourceRefsDelta(base: unknown, current: unknown): boolean {
  const valueAt = (root: unknown, pointer: string): unknown =>
    pointer
      .split("/")
      .slice(1)
      .reduce<unknown>((node, segment) => {
        if (node === null || typeof node !== "object" || Array.isArray(node)) {
          return undefined;
        }
        return (node as Record<string, unknown>)[segment];
      }, root);
  const isExactRef = (value: unknown, target: string): boolean => {
    if (value === null || typeof value !== "object" || Array.isArray(value)) {
      return false;
    }
    const record = value as Record<string, unknown>;
    const keys = Object.keys(record);
    return keys.length === 1 && keys[0] === "$ref" && record.$ref === target;
  };
  const baseItems = valueAt(base, M13_APPROVED_SOURCE_REFS_ITEMS_POINTER);
  const currentItems = valueAt(current, M13_APPROVED_SOURCE_REFS_ITEMS_POINTER);
  if (!isExactRef(baseItems, "#/components/schemas/SourceRefOut")) {
    return false;
  }
  if (
    currentItems === null ||
    typeof currentItems !== "object" ||
    Array.isArray(currentItems)
  ) {
    return false;
  }
  const currentRecord = currentItems as Record<string, unknown>;
  const currentKeys = Object.keys(currentRecord);
  if (
    currentKeys.length !== 1 ||
    currentKeys[0] !== "anyOf" ||
    !Array.isArray(currentRecord.anyOf)
  ) {
    return false;
  }
  const anyOf = currentRecord.anyOf;
  return (
    anyOf.length === 2 &&
    isExactRef(anyOf[0], "#/components/schemas/SourceRefOut") &&
    isExactRef(anyOf[1], "#/components/schemas/HarnessArtifactRefOut")
  );
}

const M13_APPROVED_FEEDBACK_STATUS_CONST_POINTER =
  "/components/schemas/FeedbackOut/properties/status/const";

// M13 H-06 / OQ-06 (H-01 §2.1.4, §6.1): the second owner-approved non-additive
// OpenAPI delta is FeedbackOut.status going from const "DRAFT" to enum
// ["DRAFT", "TRIAGED"]. Optional title/type metadata must stay identical.
function isApprovedM13FeedbackStatusDelta(base: unknown, current: unknown): boolean {
  const valueAt = (root: unknown, pointer: string): unknown =>
    pointer
      .split("/")
      .slice(1)
      .reduce<unknown>((node, segment) => {
        if (node === null || typeof node !== "object" || Array.isArray(node)) {
          return undefined;
        }
        return (node as Record<string, unknown>)[segment];
      }, root);
  const baseStatus = valueAt(base, "/components/schemas/FeedbackOut/properties/status");
  const currentStatus = valueAt(current, "/components/schemas/FeedbackOut/properties/status");
  if (
    baseStatus === null ||
    typeof baseStatus !== "object" ||
    Array.isArray(baseStatus) ||
    currentStatus === null ||
    typeof currentStatus !== "object" ||
    Array.isArray(currentStatus)
  ) {
    return false;
  }
  const baseRecord = baseStatus as Record<string, unknown>;
  const currentRecord = currentStatus as Record<string, unknown>;
  const allowedBaseKeys = new Set(["const", "title", "type"]);
  const allowedCurrentKeys = new Set(["enum", "title", "type"]);
  if (
    !Object.keys(baseRecord).every((key) => allowedBaseKeys.has(key)) ||
    !Object.keys(currentRecord).every((key) => allowedCurrentKeys.has(key))
  ) {
    return false;
  }
  if (baseRecord.const !== "DRAFT" || "enum" in baseRecord) {
    return false;
  }
  if (
    !Array.isArray(currentRecord.enum) ||
    currentRecord.enum.length !== 2 ||
    currentRecord.enum[0] !== "DRAFT" ||
    currentRecord.enum[1] !== "TRIAGED" ||
    "const" in currentRecord
  ) {
    return false;
  }
  return baseRecord.title === currentRecord.title && baseRecord.type === currentRecord.type;
}

const V302_APPROVED_EGRESS_QUERY_REMOVED = [
  "/components/schemas/EgressQueryArguments/properties/query/maxLength",
  "/components/schemas/EgressQueryArguments/properties/query/minLength",
  "/components/schemas/EgressQueryArguments/properties/query/type",
  "/components/schemas/EgressQueryArguments/required",
];

// V3-02 live fetch: EgressQueryArguments.query became nullable and gained the wire
// alias q, so its direct string shape moved under an anyOf and the top-level
// required list was dropped. Only that exact transformation is accepted here; any
// other removal still fails the additive check.
function isApprovedV302EgressQueryDelta(base: unknown, current: unknown): boolean {
  const valueAt = (root: unknown, pointer: string): unknown =>
    pointer
      .split("/")
      .slice(1)
      .reduce<unknown>((node, segment) => {
        if (node === null || typeof node !== "object" || Array.isArray(node)) {
          return undefined;
        }
        return (node as Record<string, unknown>)[segment];
      }, root);
  const isRecord = (value: unknown): value is Record<string, unknown> =>
    value !== null && typeof value === "object" && !Array.isArray(value);
  const baseQuery = valueAt(base, "/components/schemas/EgressQueryArguments/properties/query");
  const currentQuery = valueAt(current, "/components/schemas/EgressQueryArguments/properties/query");
  const baseArgs = valueAt(base, "/components/schemas/EgressQueryArguments");
  const currentArgs = valueAt(current, "/components/schemas/EgressQueryArguments");
  if (!isRecord(baseQuery) || !isRecord(currentQuery) || !isRecord(baseArgs) || !isRecord(currentArgs)) {
    return false;
  }
  if (
    baseQuery.maxLength !== 512 ||
    baseQuery.minLength !== 1 ||
    baseQuery.type !== "string" ||
    baseQuery.title !== currentQuery.title
  ) {
    return false;
  }
  const anyOf = currentQuery.anyOf;
  if (!Array.isArray(anyOf) || anyOf.length !== 2) {
    return false;
  }
  const [stringBranch, nullBranch] = anyOf as [unknown, unknown];
  return (
    isRecord(stringBranch) &&
    stringBranch.maxLength === 512 &&
    stringBranch.minLength === 1 &&
    stringBranch.type === "string" &&
    isRecord(nullBranch) &&
    nullBranch.type === "null" &&
    isRecord(valueAt(current, "/components/schemas/EgressQueryArguments/properties/q")) &&
    !("required" in currentArgs) &&
    Array.isArray(baseArgs.required) &&
    baseArgs.required.length === 1 &&
    baseArgs.required[0] === "query"
  );
}

test.describe.configure({ mode: "serial" });

test.beforeAll(async () => {
  ensureArtifacts();
  await startAll();
  analystCtx = await apiContext(identities.analyst);
  reviewerCtx = await apiContext(identities.reviewer);
  limitedCtx = await apiContext(identities.limited);
  const analystMe = (await apiCall(analystCtx, "m11-08-me-analyst", "GET", `${API}/me`))
    .body as Me;
  const reviewerMe = (await apiCall(reviewerCtx, "m11-08-me-reviewer", "GET", `${API}/me`))
    .body as Me;
  analystId = analystMe.id;
  reviewerId = reviewerMe.id;
  expect(analystId).not.toBe(reviewerId);
  const customers = (
    await apiCall(analystCtx, "m11-08-customers", "GET", `${API}/customers`)
  ).body as Customer[];
  const chosen = customers.find((row) => row.name === ORG_NAME) ?? customers[0];
  const foreign = customers.find((row) => row.id !== chosen?.id);
  expect(chosen, "seeded synthetic organization").toBeTruthy();
  expect(foreign, "a second seeded organization exists").toBeTruthy();
  customerId = chosen!.id;
  foreignCustomerId = foreign!.id;
  seedDatabase();
});

test.afterAll(async () => {
  const { summary } = finalizeEvidence({ ticket: "M11-08", candidateId: customerId });
  await analystCtx?.dispose();
  await reviewerCtx?.dispose();
  await limitedCtx?.dispose();
  await stopAll();
  if (summary.verdict !== "PASS") {
    throw new Error(`Evidence gate FAIL: ${summary.gate_failures.join("; ")}`);
  }
});

test("M11-08: Run timeline, H1/H2/H3 gates, manual outcome, report draft and no SIEM execution", async ({
  page,
}) => {
  watchPage(page);
  await page.setViewportSize({ width: 1440, height: 900 });

  await runStep("Run page: terms, report picker, launch and cancel controls", async () => {
    await page.goto("/run");
    await expect(page.getByTestId("hunt-run-page")).toBeVisible();
    await expect(page.getByRole("heading", { name: "Run охоты", level: 1 })).toBeVisible();
    await expect(page.getByTestId("harness-terminology")).toContainText(
      /аналитическая гипотеза/i,
    );
    await expect(page.getByTestId("harness-terminology")).toContainText(
      /хант-гипотеза/i,
    );
    await expect(page.getByTestId("harness-terminology")).toContainText(
      "Принята к охоте",
    );
    const reportSelect = page.getByTestId("harness-report-select");
    await expect(reportSelect).toBeVisible();
    await expect
      .poll(async () => reportSelect.locator("option").allTextContents())
      .toContain(TITLE);
    const options = await reportSelect.locator("option").allTextContents();
    expect(options).toContain(TITLE);
    expect(options).toContain(CANCEL_TITLE);
    await expect(page.getByTestId("harness-start-run")).toBeVisible();
    await assertNoSensitiveDom(page);
    await screenshot(page, "m11-08-run-empty");
  });

  await runStep("Cancel path: a second report run can be cancelled from the Run sheet", async () => {
    await page.getByTestId("harness-report-select").selectOption({ label: CANCEL_TITLE });
    cancelRunId = await clickStart(page, "");
    await expect(page.getByTestId("harness-run-status")).toContainText("RUNNING");
    await page.getByTestId("harness-cancel-run").click();
    await expect(page.getByTestId("harness-run-status")).toContainText("CANCELLED");
    await expect(page.getByTestId("harness-run-notice")).toContainText(/отмен/i);
    expect(cancelRunId).not.toBe("");
    await screenshot(page, "m11-08-run-cancelled");
  });

  await runStep("Launch run for the external report; S0 pins context and G0 PASS", async () => {
    await page.getByTestId("harness-report-select").selectOption({ label: TITLE });
    demoRunId = await clickStart(page, cancelRunId);
    await expect(page.getByTestId("harness-run-status")).toContainText("RUNNING");
    await expect(page.getByTestId("harness-run-stage")).toContainText("S0");
    await expect(page.getByTestId("harness-context-pins")).toContainText("MATCH");
    await expect(page.getByTestId("harness-details")).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("harness-timeline")).not.toBeVisible();
    await expect(page.locator('[data-testid="hunt-run-page"] .primary:visible')).toHaveCount(1);
    await page.getByTestId("harness-details").locator(":scope > summary").click();
    await expect(page.getByTestId("harness-details")).toHaveAttribute("open", "");
    await page.getByTestId("harness-advance-run").click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S1");
    await expect(
      page.getByTestId("harness-gate-item").filter({ hasText: "G0" }),
    ).toContainText("PASS");
    await expect(page.getByTestId("harness-stage-item").filter({ hasText: "S0" })).toBeVisible();
    await assertNoSensitiveDom(page);
    await screenshot(page, "m11-08-run-s1");
  });

  await runStep("S1–S4: analyst advances through G1-G4 PASS to the H1 human gate", async () => {
    const advance = page.getByTestId("harness-advance-run");
    await advance.click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S2");
    await advance.click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S3");
    await advance.click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("S4");
    await advance.click();
    await expect(page.getByTestId("harness-run-status")).toContainText("WAITING_HUMAN");
    await expect(page.getByTestId("harness-run-status")).toContainText("Ждёт ревью");
    await expect(page.getByTestId("harness-run-stage")).toContainText("H1");
    const visibleSummary = await page.getByTestId("harness-run-summary").innerText();
    expect(visibleSummary).not.toContain(demoRunId);
    expect(visibleSummary).not.toMatch(/[0-9a-f]{32,}/);
    await expect(page.getByTestId("harness-open-review")).toHaveClass(/primary/);
    await expect(page.locator('[data-testid="hunt-run-page"] .primary:visible')).toHaveCount(1);
    for (const gate of ["G0", "G1", "G2", "G3", "G4"]) {
      await expect(
        page.getByTestId("harness-gate-item").filter({ hasText: gate }).first(),
      ).toContainText(/PASS|GO/);
    }
    await expect(page.getByTestId("harness-artifact-item")).toHaveCount(7);
    await expect(page.getByTestId("harness-timeline")).toContainText("QUERY_DRAFT");
    await expect(page.getByTestId("harness-timeline")).toContainText("HUNT_PLAN");
    await assertNoSensitiveDom(page);
    await screenshot(page, "m11-08-run-h1");
  });

  await runStep("H1 default after clean reload: details closed, no identifiers, one primary CTA", async () => {
    await page.goto(`/run?run=${demoRunId}`);
    await expect(page.getByTestId("harness-run-summary")).toHaveAttribute(
      "data-run-id",
      demoRunId,
    );
    await expect(page.getByTestId("harness-run-status")).toContainText("WAITING_HUMAN");
    await expect(page.getByTestId("harness-run-status")).toContainText("Ждёт ревью");
    await expect(page.getByTestId("harness-run-stage")).toContainText("H1");
    await expect(page.getByTestId("harness-details")).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("harness-timeline")).not.toBeVisible();
    await expect(page.getByTestId("harness-checks-list")).toBeVisible();
    await expect(page.getByTestId("harness-checks-list").getByTestId("harness-gate-item").first()).toBeVisible();
    await expect(page.getByTestId("harness-terminology")).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("harness-run-notice")).toHaveCount(0);
    const defaultSummary = await page.getByTestId("harness-run-summary").innerText();
    expect(defaultSummary).not.toContain(demoRunId);
    expect(defaultSummary).not.toMatch(/[0-9a-f]{32,}/);
    expect(defaultSummary).not.toContain("idempotency");
    await expect(page.getByTestId("harness-open-review")).toHaveText("Перейти к ревью");
    await expect(page.getByTestId("harness-open-review")).toHaveClass(/primary/);
    await expect(page.locator('[data-testid="hunt-run-page"] .primary:visible')).toHaveCount(1);
    await viewportScreenshot(page, "ui-pass-run-h1-default-1440");

    await page.setViewportSize({ width: 360, height: 800 });
    await page.goto(`/run?run=${demoRunId}`);
    await expect(page.getByTestId("harness-run-summary")).toHaveAttribute(
      "data-run-id",
      demoRunId,
    );
    await expect(page.getByTestId("harness-run-status")).toContainText("Ждёт ревью");
    await expect(page.getByTestId("harness-details")).not.toHaveAttribute("open", "");
    await expect(page.getByTestId("harness-timeline")).not.toBeVisible();
    await expect(page.locator('[data-testid="hunt-run-page"] .primary:visible')).toHaveCount(1);
    const mobileMetrics = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth,
      body: document.body.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(mobileMetrics.doc).toBeLessThanOrEqual(mobileMetrics.client + 1);
    expect(mobileMetrics.body).toBeLessThanOrEqual(mobileMetrics.client + 1);
    // 360 default top: no scripted scrolling, shell locked, summary in the first screen.
    const mobileShell = await page.evaluate(() => ({
      docH: document.documentElement.scrollHeight,
      bodyH: document.body.scrollHeight,
      innerH: window.innerHeight,
      scrollY: window.scrollY,
      pageScrollTop: document.querySelector(".page")?.scrollTop ?? 0,
    }));
    expect(mobileShell.docH).toBeLessThanOrEqual(mobileShell.innerH + 1);
    expect(mobileShell.bodyH).toBeLessThanOrEqual(mobileShell.innerH + 1);
    expect(mobileShell.scrollY).toBe(0);
    expect(mobileShell.pageScrollTop).toBe(0);
    const mobileTopbar = await page.locator(".topbar").boundingBox();
    expect(Math.abs(mobileTopbar!.y)).toBeLessThanOrEqual(1);
    const summaryBox = await page
      .locator('[data-testid="hunt-run-page"] .harness-run-summary')
      .boundingBox();
    expect(summaryBox).not.toBeNull();
    expect(summaryBox!.y).toBeGreaterThanOrEqual(-0.5);
    expect(summaryBox!.y + summaryBox!.height).toBeLessThanOrEqual(800.5);
    await viewportScreenshot(page, "ui-pass-run-h1-default-360");
    await page.setViewportSize({ width: 1440, height: 900 });

    await page.goto(`/run?run=${demoRunId}`);
    await expect(page.getByTestId("harness-details")).not.toHaveAttribute("open", "");
    await page.getByTestId("harness-details").locator(":scope > summary").click();
    await expect(page.getByTestId("harness-details")).toHaveAttribute("open", "");
    await expect(page.getByTestId("harness-timeline")).toBeVisible();
    await expect(page.getByTestId("harness-stage-item").filter({ hasText: "H1" })).toBeVisible();
    await viewportScreenshot(page, "ui-pass-run-h1-details-open-1440");
  });

  await runStep("H1 queue: reviewer accepts one harness card and rejects the other with a note", async () => {
    await page.goto("/hunt-reviews");
    await expect(page.getByTestId("hunt-review-queue-page")).toBeVisible();
    await page.getByTestId("auth-switch-reviewer").click();
    const cardA = page.getByTestId("hunt-review-item").filter({ hasText: "T1059.001" });
    await expect(cardA).toHaveCount(1);
    await cardA.click();
    await expect(page.getByTestId("harness-origin-note")).toBeVisible();
    const originVisible = await page.getByTestId("harness-origin-note").innerText();
    expect(originVisible).not.toContain(analystId);
    expect(originVisible).not.toContain(reviewerId);
    expect(originVisible).not.toMatch(/[0-9a-f]{32,}/);
    // UI-pass v2 rework P2-1: let the card entrance settle and check all three decision
    // CTAs fit in the 1440x900 first screen before any scrolling.
    await settleApprovalRequest(page);
    await expectHuntReviewCtasInViewport(page);
    // The v2 assessment panel makes the review card taller than one screen, so the
    // check above scrolled the pane; return to the top for the default-state
    // screenshot and the 360px shell metrics that follow.
    await page.evaluate(() => {
      const pane = document.querySelector<HTMLElement>(".page");
      if (pane) pane.scrollTop = 0;
      window.scrollTo(0, 0);
    });
    await viewportScreenshot(page, "ui-pass-hunt-review-default-1440");
    const originDetails = page
      .getByTestId("harness-origin-note")
      .locator(":scope > details")
      .first();
    await expect(originDetails).not.toHaveAttribute("open", "");
    await page.setViewportSize({ width: 360, height: 800 });
    const mobileReviewMetrics = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth,
      body: document.body.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    expect(mobileReviewMetrics.doc).toBeLessThanOrEqual(mobileReviewMetrics.client + 1);
    expect(mobileReviewMetrics.body).toBeLessThanOrEqual(mobileReviewMetrics.client + 1);
    const reviewShell = await page.evaluate(() => ({
      docH: document.documentElement.scrollHeight,
      innerH: window.innerHeight,
      scrollY: window.scrollY,
      pageScrollTop: document.querySelector(".page")?.scrollTop ?? 0,
    }));
    expect(reviewShell.docH).toBeLessThanOrEqual(reviewShell.innerH + 1);
    expect(reviewShell.scrollY).toBe(0);
    expect(reviewShell.pageScrollTop).toBe(0);
    const reviewTopbar = await page.locator(".topbar").boundingBox();
    expect(Math.abs(reviewTopbar!.y)).toBeLessThanOrEqual(1);
    const detailBox = await page.getByTestId("hunt-review-detail").boundingBox();
    expect(detailBox).not.toBeNull();
    expect(detailBox!.y).toBeGreaterThanOrEqual(-0.5);
    expect(detailBox!.y).toBeLessThan(800);
    // UI-pass v2: the approval panel (statement + 4 details + visible note + Rework)
    // sits below the queue on phones; scrolling the pane to the primary action is expected.
    await page.getByTestId("hunt-review-accept").scrollIntoViewIfNeeded();
    await expect(page.getByTestId("hunt-review-accept")).toBeInViewport({ ratio: 1 });
    await settleApprovalRequest(page);
    await viewportScreenshot(page, "ui-pass-hunt-review-default-360");
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(originDetails).not.toHaveAttribute("open", "");
    await originDetails.locator(":scope > summary").click();
    await expect(page.getByTestId("harness-origin-author")).toBeVisible();
    await expect(page.getByTestId("harness-origin-reviewer")).toBeVisible();
    await expect(page.getByTestId("harness-origin-note")).toContainText(analystId);
    await expect(page.getByTestId("harness-origin-note")).toContainText(reviewerId);
    await expect(page.getByTestId("harness-origin-note")).toContainText(/self-review|403/i);
    await expect(page.getByTestId("harness-origin-run-link")).toHaveAttribute(
      "href",
      `/run?run=${demoRunId}`,
    );
    await viewportScreenshot(page, "ui-pass-hunt-review-origin-open-1440");
    await screenshot(page, "m11-08-review-origin");
    await openReviewNoteDetails(page);
    // UI-pass v2: Rework (REQUEST_CHANGES) requires a reviewer note; it is
    // disabled while the visible note is empty and enabled as soon as it has text.
    const reworkButton = page.getByTestId("hunt-review-request-changes");
    await expect(reworkButton).toBeDisabled();
    await page.getByTestId("hunt-review-note").fill("M11-08 synthetic: clarify scope before re-review.");
    await expect(reworkButton).toBeEnabled();
    await page.getByTestId("hunt-review-note").fill("");
    await expect(reworkButton).toBeDisabled();
    await page.getByTestId("hunt-review-note").fill("M11-08 synthetic: accepted by reviewer.");
    await page.getByTestId("hunt-review-accept").click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/принят/i);
    await expect(
      page.getByTestId("hunt-review-item").filter({ hasText: "T1059.001" }),
    ).toHaveCount(0);

    const cardB = page.getByTestId("hunt-review-item").filter({ hasText: "T1053.005" });
    await expect(cardB).toHaveCount(1);
    await cardB.click();
    await expect(page.getByTestId("harness-origin-note")).toBeVisible();
    await openReviewNoteDetails(page);
    await page.getByTestId("hunt-review-note").fill("M11-08 synthetic: duplicate narrative.");
    await page.getByTestId("hunt-review-reject").click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/отклон/i);
    await expect(
      page.getByTestId("hunt-review-item").filter({ hasText: "T1053.005" }),
    ).toHaveCount(0);
    await assertNoSensitiveDom(page);
    await page.waitForLoadState("networkidle");
    await screenshot(page, "m11-08-review-h1");
    await page.setViewportSize({ width: 360, height: 800 });
    // Same page state after both decisions; reset the inner pane to its top (no reload, no CSS injection).
    await page.evaluate(() => {
      const pane = document.querySelector(".page");
      if (pane) {
        pane.scrollTop = 0;
      }
      window.scrollTo(0, 0);
    });
    const empty = page.getByTestId("hunt-review-empty");
    await expect(empty).toBeVisible();
    await expect(empty.getByTestId("empty-state")).toContainText("Очередь пуста");
    await expect(page.getByTestId("loading-state")).toHaveCount(0);
    const emptyShell = await page.evaluate(() => ({
      scrollY: window.scrollY,
      pageScrollTop: document.querySelector(".page")?.scrollTop ?? 0,
      docH: document.documentElement.scrollHeight,
      innerH: window.innerHeight,
    }));
    expect(emptyShell.docH).toBeLessThanOrEqual(emptyShell.innerH + 1);
    expect(emptyShell.scrollY).toBe(0);
    expect(emptyShell.pageScrollTop).toBe(0);
    const emptyBox = await empty.getByTestId("empty-state").boundingBox();
    expect(emptyBox).not.toBeNull();
    expect(emptyBox!.y).toBeGreaterThanOrEqual(-0.5);
    expect(emptyBox!.y + emptyBox!.height).toBeLessThanOrEqual(800.5);
    await viewportScreenshot(page, "ui-pass-hunt-review-empty-360");
    await page.setViewportSize({ width: 1440, height: 900 });
  });

  await runStep("Run after H1: ACCEPT/REJECT gates and accepted hunt hypothesis terminology", async () => {
    await page.goto(`/run?run=${demoRunId}`);
    await expect(page.getByTestId("harness-run-stage")).toContainText("S6");
    const h1Gates = page.getByTestId("harness-gate-item").filter({ hasText: "H1" });
    await expect(h1Gates.filter({ hasText: "ACCEPT" })).toHaveCount(1);
    await expect(h1Gates.filter({ hasText: "REJECT" })).toHaveCount(1);
    await expect(
      page
        .getByTestId("harness-artifact-item")
        .filter({ hasText: "Хант-гипотеза" })
        .filter({ hasText: "Принята к охоте" }),
    ).toHaveCount(1);
    await expect(page.getByTestId("harness-run-stage")).not.toContainText("H1");
    await assertNoSensitiveDom(page);
  });

  await runStep("Outcome form: copy AQL, enter hits/dispositions, first line is escalation row", async () => {
    const form = page.getByTestId("harness-outcome-form");
    await expect(form).toBeVisible();
    await expect(form).toContainText("Копировать AQL");
    await expect(form).not.toContainText("Run in QRadar");
    const copyButtons = form.getByTestId("harness-copy-aql");
    await expect(copyButtons).toHaveCount(2);
    await copyButtons.first().click();
    await expect(form.getByTestId("harness-copy-status").first()).toContainText(/скопирован/i);

    const rows = form.getByTestId("harness-hit-row");
    await expect(rows).toHaveCount(2);
    const rowOne = rows.filter({ hasText: "story-1" });
    const rowTwo = rows.filter({ hasText: "story-2" });
    await rowOne.getByTestId("harness-hit-enabled").check();
    await rowOne.getByTestId("harness-hit-disposition").selectOption("TP");
    await rowTwo.getByTestId("harness-hit-enabled").check();
    await rowTwo.getByTestId("harness-hit-disposition").selectOption("UNDETERMINED");
    await form.getByTestId("harness-typed-outcome-DETECTION_OPPORTUNITY").check();
    await form.getByTestId("harness-outcome-submit").click();

    const result = page.getByTestId("harness-outcome-result");
    await expect(result).toBeVisible();
    await expect(result).toContainText("SUPPORTED");
    const escalation = result.getByTestId("harness-outcome-escalation");
    await expect(escalation).toBeVisible();
    await expect(escalation).toContainText("SUSPICIOUS_SECURITY_EVENT");
    const typed = result.getByTestId("harness-typed-outcome-item");
    await expect(typed.first()).toContainText("SUSPICIOUS_SECURITY_EVENT");
    await expect(typed.nth(1)).toContainText("DETECTION_OPPORTUNITY");
    await expect(result).toContainText("TP");
    await expect(result).toContainText("UNDETERMINED");
    await expect(page.getByTestId("harness-run-status")).toContainText("WAITING_HUMAN");
    await expect(page.getByTestId("harness-run-stage")).toContainText("H2");
    await expect(page.getByTestId("harness-open-review")).toHaveClass(/primary/);
    await expect(page.locator('[data-testid="hunt-run-page"] .primary:visible')).toHaveCount(1);
    await assertNoSensitiveDom(page);
    await page.waitForLoadState("networkidle");
    await screenshot(page, "m11-08-outcome-escalate");
  });

  await runStep("H2 queue tab: a different reviewer accepts the outcome", async () => {
    await page.goto("/hunt-reviews");
    await expect(page.getByTestId("harness-review-tab-h2")).toBeVisible();
    await expect(page.getByTestId("harness-review-tab-h3")).toBeVisible();
    await page.getByTestId("auth-switch-reviewer").click();
    await page.getByTestId("harness-review-tab-h2").click();
    const h2Panel = page.getByTestId("harness-h2-panel");
    await expect(h2Panel).toBeVisible();
    await expect(h2Panel).toContainText("SUPPORTED");
    await expect(h2Panel.getByTestId("harness-h2-author")).toContainText(analystId);
    await expect(h2Panel.getByTestId("harness-h2-author")).not.toContainText(reviewerId);
    await h2Panel.getByTestId("harness-h2-note").fill("M11-08 synthetic: H2 accepted.");
    await h2Panel.getByTestId("harness-h2-accept").click();
    await expect(page.getByTestId("hunt-review-notice")).toContainText(/H2|итог/i);
    await expect(page.getByTestId("harness-h2-panel")).toHaveCount(0);
    await assertNoSensitiveDom(page);
    await page.waitForLoadState("networkidle");
    await screenshot(page, "m11-08-review-h2");
  });

  await runStep("S7 draft: analyst generates report with artifactRefs, disclaimer and memory candidates", async () => {
    await page.getByTestId("auth-switch-analyst").click();
    await page.goto(`/run?run=${demoRunId}`);
    await expect(page.getByTestId("harness-run-stage")).toContainText("S7");
    await page.getByTestId("harness-advance-run").click();
    await expect(page.getByTestId("harness-run-stage")).toContainText("H3");
    await expect(page.getByTestId("harness-run-status")).toContainText("WAITING_HUMAN");
    const draft = page.getByTestId("harness-report-draft");
    await expect(draft).toBeVisible();
    await expect(draft.getByTestId("harness-report-draft-label")).toContainText(
      "Черновик · 0 доставок",
    );
    await expect(draft.getByTestId("harness-report-memory-policy")).toContainText(
      "Память — только после ручного H3",
    );
    await expect(draft.getByTestId("harness-report-disclaimer")).toContainText(
      "внешний отчёт ≠ локальная валидация",
    );
    await expect(draft.getByTestId("harness-report-section").first()).toContainText(
      "ESCALATION",
    );
    const refs = draft.getByTestId("harness-report-ref");
    expect(await refs.count()).toBeGreaterThanOrEqual(2);
    await expect(refs.first()).toContainText(/[0-9a-f]{8}-/);
    await expect(draft.getByTestId("harness-memory-candidate")).toHaveCount(2);
    await expect(draft.getByTestId("harness-memory-candidate").first()).toContainText(
      /OBSERVATION|DECISION/,
    );
    await expect(draft.getByTestId("harness-h3-form")).toContainText(
      /только REVIEWER/i,
    );
    await assertNoSensitiveDom(page);
    await screenshot(page, "m11-08-report-draft");
  });

  await runStep("H3 report draft: reviewer publishes with manual memory revision, 0 deliveries", async () => {
    await page.getByTestId("auth-switch-reviewer").click();
    await expect(page.getByTestId("harness-h3-form")).toBeVisible();
    await expect(page.getByTestId("harness-h3-author")).toContainText(analystId);
    await expect(page.getByTestId("harness-h3-author")).not.toContainText(reviewerId);
    await page.getByTestId("harness-h3-note").fill("M11-08 synthetic: report accepted at H3.");
    await page
      .getByTestId("harness-h3-memory-revision")
      .fill(PROMOTED_REVISION_ID);
    await page.getByTestId("harness-h3-accept").click();
    const result = page.getByTestId("harness-h3-result");
    await expect(result).toBeVisible();
    await expect(result).toContainText(/DRAFT/);
    await expect(result).toContainText(/0 доставок/);
    await expect(result).toContainText(/memory|памят/i);
    await expect(page.getByTestId("harness-run-status")).toContainText("COMPLETED");
    await expect(page.getByTestId("harness-run-stage")).toContainText("DONE");
    await expect(
      page.getByTestId("harness-artifact-item").filter({ hasText: "HUNT_REPORT_DRAFT" }),
    ).toContainText("ACCEPTED");
    await assertNoSensitiveDom(page);
    await page.waitForLoadState("networkidle");
    await screenshot(page, "m11-08-report-h3-accepted");
  });

  await runStep("360px viewport: Run and review queue have no horizontal scroll", async () => {
    await page.setViewportSize({ width: 360, height: 800 });
    await page.goto(`/run?run=${demoRunId}`);
    await expect(page.getByTestId("harness-report-draft")).toBeVisible();
    let metrics = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth,
      body: document.body.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    writeArtifact("sql/m11-mobile-run.txt", JSON.stringify(metrics));
    expect(metrics.doc).toBeLessThanOrEqual(metrics.client + 1);
    expect(metrics.body).toBeLessThanOrEqual(metrics.client + 1);
    await screenshot(page, "m11-08-run-360");

    await page.goto("/hunt-reviews");
    await expect(page.getByTestId("hunt-review-queue-page")).toBeVisible();
    metrics = await page.evaluate(() => ({
      doc: document.documentElement.scrollWidth,
      body: document.body.scrollWidth,
      client: document.documentElement.clientWidth,
    }));
    writeArtifact("sql/m11-mobile-review.txt", JSON.stringify(metrics));
    expect(metrics.doc).toBeLessThanOrEqual(metrics.client + 1);
    expect(metrics.body).toBeLessThanOrEqual(metrics.client + 1);
    await screenshot(page, "m11-08-review-360");
    await page.waitForLoadState("networkidle");
    await page.setViewportSize({ width: 1280, height: 720 });
  });

  await runStep("Repeat launch of the same report returns the same run; SQL shows no duplicates", async () => {
    await page.goto("/run");
    await page.getByTestId("harness-report-select").selectOption({ label: TITLE });
    const repeatedId = await clickStart(page, "");
    expect(repeatedId).toBe(demoRunId);
    const demoRuns = page
      .getByTestId("harness-run-item")
      .filter({ hasText: TITLE });
    await expect(demoRuns).toHaveCount(1);
    await expect(page.getByTestId("harness-run-status")).toContainText("COMPLETED");
    const sql = executeSql(
      `SELECT
         (SELECT count(*) FROM harness.runs
           WHERE customer_id = '${customerId}'
             AND trigger_ref->>'reportId' = '${REPORT_ID}') AS demo_runs,
         (SELECT count(*) FROM harness.runs
           WHERE customer_id = '${customerId}'
             AND trigger_ref->>'reportId' = '${CANCEL_REPORT_ID}'
             AND status = 'CANCELLED') AS cancelled_runs,
         (SELECT count(*) FROM products.products
           WHERE customer_id = '${customerId}' AND product_type = 'HUNT_REPORT') AS hunt_products,
         (SELECT count(*) FROM products.deliveries
           WHERE customer_id = '${customerId}') AS deliveries,
         (SELECT count(*) FROM products.export_artifacts
           WHERE customer_id = '${customerId}') AS exports,
         (SELECT count(*) FROM memory.records
           WHERE customer_id = '${customerId}') AS memory_records,
         (SELECT count(*) FROM harness.gate_results
           WHERE run_id = '${demoRunId}' AND gate = 'H1' AND outcome = 'ACCEPT') AS h1_accepts,
         (SELECT count(*) FROM harness.gate_results
           WHERE run_id = '${demoRunId}' AND gate = 'H1' AND outcome = 'REJECT') AS h1_rejects,
         (SELECT count(*) FROM harness.gate_results
           WHERE run_id = '${demoRunId}' AND gate = 'H4') AS invalid_gates`,
    );
    writeArtifact("sql/m11-demo-final.txt", sql);
    expect(parseRow(sql)).toEqual([1, 1, 1, 0, 0, 2, 1, 1, 0]);
    const gates = executeSql(
      `SELECT
         (SELECT count(*) FROM harness.gate_results
           WHERE run_id = '${demoRunId}' AND gate = 'G5' AND outcome = 'ESCALATE') AS g5_escalate,
         (SELECT count(*) FROM harness.gate_results
           WHERE run_id = '${demoRunId}' AND gate = 'H3' AND outcome = 'ACCEPT'
             AND reason_code = 'HUNT_PUBLISHED') AS h3_accepted,
         (SELECT count(*) FROM harness.artifacts
           WHERE run_id = '${demoRunId}' AND artifact_type = 'HUNT_REPORT_DRAFT') AS report_artifacts,
         (SELECT count(*) FROM harness.artifacts
           WHERE run_id = '${demoRunId}' AND artifact_type = 'MEMORY_CANDIDATE') AS candidate_artifacts,
         (SELECT count(*) FROM relevance.matches
           WHERE id = '${MATCH_ID}' AND report_id = '${REPORT_ID}') AS match_rows`,
    );
    writeArtifact("sql/m11-demo-gates.txt", gates);
    expect(parseRow(gates)).toEqual([1, 1, 1, 1, 1]);
  });

  await runStep("Tenant isolation: foreign customer timeline is 404 with no data", async () => {
    const foreign = await apiCall(
      limitedCtx,
      "m11-08-foreign-timeline",
      "GET",
      `${API}/customers/${customerId}/harness/runs/${demoRunId}/timeline`,
    );
    expect(foreign.status, JSON.stringify(foreign.body)).toBe(404);
    const own = await apiCall(
      analystCtx,
      "m11-08-own-timeline",
      "GET",
      `${API}/customers/${customerId}/harness/runs/${demoRunId}/timeline`,
    );
    expect(own.status).toBe(200);
    const ownBody = own.body as { run: { id: string }; artifacts: unknown[] };
    expect(ownBody.run.id).toBe(demoRunId);
    expect(ownBody.artifacts.length).toBeGreaterThan(0);
    expect(foreignCustomerId).not.toBe(customerId);
    await assertNoSensitiveDom(page);
  });
});

test("M11-08: OpenAPI is additive and generated.ts is byte-stable", async () => {
  const base = spawnSync("git", ["show", "786a689:contracts/analyst/openapi.json"], {
    cwd: repoRoot,
    encoding: "utf8",
    windowsHide: true,
    maxBuffer: 32 * 1024 * 1024,
  });
  expect(base.status, base.stderr).toBe(0);
  const current = JSON.parse(
    fs.readFileSync(path.join(repoRoot, "contracts", "analyst", "openapi.json"), "utf8"),
  ) as Record<string, unknown>;
  expect(current.paths).toHaveProperty(
    "/api/analyst/v1/customers/{customer_id}/harness/report-run-context",
  );
  const baseDocument: unknown = JSON.parse(base.stdout);
  const removed = removedCount(baseDocument, current);
  const acceptedDeltas = [
    ...(removed.includes(M13_APPROVED_SOURCE_REFS_REMOVED_POINTER) &&
    isApprovedM13ExportSourceRefsDelta(baseDocument, current)
      ? [M13_APPROVED_SOURCE_REFS_REMOVED_POINTER]
      : []),
    ...(removed.includes(M13_APPROVED_FEEDBACK_STATUS_CONST_POINTER) &&
    isApprovedM13FeedbackStatusDelta(baseDocument, current)
      ? [M13_APPROVED_FEEDBACK_STATUS_CONST_POINTER]
      : []),
    ...(V302_APPROVED_EGRESS_QUERY_REMOVED.every((pointer) => removed.includes(pointer)) &&
    isApprovedV302EgressQueryDelta(baseDocument, current)
      ? V302_APPROVED_EGRESS_QUERY_REMOVED
      : []),
  ];
  const unexpectedRemoved = removed.filter((pointer) => !acceptedDeltas.includes(pointer));
  writeArtifact(
    "contracts/openapi-removed.txt",
    `${unexpectedRemoved.length}\n${unexpectedRemoved.join("\n")}\n`,
  );
  writeArtifact(
    "contracts/accepted-m13-deltas.txt",
    `${acceptedDeltas.length}\n${acceptedDeltas.join("\n")}\n`,
  );
  expect(unexpectedRemoved).toEqual([]);

  const generated = spawnSync("pnpm", ["--dir", "apps/analyst-web", "generate:api"], {
    cwd: repoRoot,
    encoding: "utf8",
    windowsHide: true,
    shell: process.platform === "win32",
  });
  expect(generated.status, `${generated.stdout}\n${generated.stderr}`).toBe(0);
  const diff = spawnSync(
    "git",
    ["diff", "--exit-code", "--", "apps/analyst-web/src/api/generated.ts"],
    { cwd: repoRoot, encoding: "utf8", windowsHide: true },
  );
  expect(diff.status, `${diff.stdout}\n${diff.stderr}`).toBe(0);
});
