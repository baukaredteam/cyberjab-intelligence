import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { HuntLogStructureOut, HuntSuggestionOut, HuntSuggestionPreviewOut } from "./api";
import { HuntLogStructureView, HuntSuggestionView } from "./HuntLogOnboardingViews";

const STRUCTURE: HuntLogStructureOut = {
  uploadId: "00000000-0000-4000-8000-000000000301",
  threadId: "00000000-0000-4000-8000-000000000302",
  customerId: "00000000-0000-4000-8000-000000000303",
  logSourceType: "Linux Server Auth Logs",
  sourceCategory: "linux-server-auth-logs",
  product: "Linux Server Auth Logs",
  detectedFormat: "key_value",
  eventNames: ["Password Reset", "User Login"],
  fields: [
    { name: "eventName", type: "keyword", examples: ["***"], pii: false },
    { name: "srcip", type: "ip", examples: ["***"], pii: true },
    { name: "action", type: "keyword", examples: ["***"], pii: false },
  ],
  sourceDigest: "c".repeat(64),
  redactionConfirmed: false,
  status: "PROPOSED",
};

const SUGGESTION: HuntSuggestionOut = {
  id: "00000000-0000-4000-8000-000000000304",
  customerId: STRUCTURE.customerId,
  uploadId: STRUCTURE.uploadId,
  logSourceType: STRUCTURE.logSourceType,
  sourceCategory: STRUCTURE.sourceCategory,
  product: STRUCTURE.product,
  fields: [
    { name: "srcip", type: "ip", examples: ["***"], aliases: [], pii: true },
    { name: "action", type: "keyword", examples: ["***"], aliases: [], pii: false },
  ],
  status: "PROPOSED",
  sourceDigest: "d".repeat(64),
  reviewerId: null,
  rationale: null,
  createdAt: "2026-12-17T08:00:00Z",
};

const PREVIEW: HuntSuggestionPreviewOut = {
  suggestionId: SUGGESTION.id,
  sourceDigest: SUGGESTION.sourceDigest,
  inventoryRevisionId: null,
  inventoryRevisionNo: null,
  entries: [
    {
      field: "srcip",
      op: "added",
      before: null,
      after: { type: "ip", examples: ["***"], aliases: [], pii: true },
      changes: [],
    },
    {
      field: "action",
      op: "changed",
      before: { type: "keyword", examples: ["***"], aliases: [], pii: false },
      after: { type: "keyword", examples: ["***"], aliases: ["disposition"], pii: true },
      changes: ["aliases", "pii"],
    },
  ],
};

describe("HuntLogStructureView", () => {
  it("shows EVENT NAME groups and only masked field examples", () => {
    const html = renderToStaticMarkup(
      <HuntLogStructureView
        structure={STRUCTURE}
        canConfirm
        busy={false}
        onConfirm={() => undefined}
      />,
    );
    expect(html).toContain("User Login");
    expect(html).toContain("Password Reset");
    expect(html).toContain('data-testid="hunt-log-field"');
    expect(html).toContain("srcip");
    expect(html).toContain("***");
    expect(html).not.toMatch(/\b\d{1,3}(\.\d{1,3}){3}\b/);
    expect(html).toContain('data-testid="hunt-log-confirm"');
  });

  it("hides the confirmation control from a non-reviewer and reflects confirmed state", () => {
    const analyst = renderToStaticMarkup(
      <HuntLogStructureView
        structure={STRUCTURE}
        canConfirm={false}
        busy={false}
        onConfirm={() => undefined}
      />,
    );
    expect(analyst).not.toContain('data-testid="hunt-log-confirm"');
    expect(analyst).toContain("Ожидает подтверждения");

    const confirmed = renderToStaticMarkup(
      <HuntLogStructureView
        structure={{ ...STRUCTURE, redactionConfirmed: true }}
        canConfirm
        busy={false}
        onConfirm={() => undefined}
      />,
    );
    expect(confirmed).toContain("Редакция подтверждена");
    expect(confirmed).not.toContain('data-testid="hunt-log-confirm"');
  });
});

describe("HuntSuggestionView", () => {
  it("shows proposed fields, masked examples and the preview diff", () => {
    const html = renderToStaticMarkup(
      <HuntSuggestionView
        structure={STRUCTURE}
        suggestion={SUGGESTION}
        preview={PREVIEW}
        canPropose
        canDecide
        busy={false}
        notice={null}
        onPropose={() => undefined}
        onDecide={() => undefined}
      />,
    );
    expect(html).toContain('data-testid="hunt-log-suggestion"');
    expect(html).toContain("srcip");
    expect(html).toContain("***");
    expect(html).toContain('data-testid="hunt-log-preview"');
    expect(html).toContain("changed");
    expect(html).toContain("aliases");
    expect(html).toContain('data-testid="hunt-log-accept"');
    expect(html).toContain('data-testid="hunt-log-reject"');
  });

  it("gates proposal behind the steward role and decisions behind the reviewer role", () => {
    const analyst = renderToStaticMarkup(
      <HuntSuggestionView
        structure={{ ...STRUCTURE, redactionConfirmed: true }}
        suggestion={null}
        preview={null}
        canPropose={false}
        canDecide={false}
        busy={false}
        notice={null}
        onPropose={() => undefined}
        onDecide={() => undefined}
      />,
    );
    expect(analyst).not.toContain('data-testid="hunt-log-propose"');
    expect(analyst).toContain("CUSTOMER_STEWARD");

    const steward = renderToStaticMarkup(
      <HuntSuggestionView
        structure={{ ...STRUCTURE, redactionConfirmed: true }}
        suggestion={SUGGESTION}
        preview={PREVIEW}
        canPropose
        canDecide={false}
        busy={false}
        notice={null}
        onPropose={() => undefined}
        onDecide={() => undefined}
      />,
    );
    expect(steward).not.toContain('data-testid="hunt-log-accept"');
  });

  it("blocks proposal until the redaction is confirmed", () => {
    const html = renderToStaticMarkup(
      <HuntSuggestionView
        structure={STRUCTURE}
        suggestion={null}
        preview={null}
        canPropose
        canDecide
        busy={false}
        notice={null}
        onPropose={() => undefined}
        onDecide={() => undefined}
      />,
    );
    expect(html).toContain('data-testid="hunt-log-propose"');
    expect(html.match(/data-testid="hunt-log-propose"[^>]*disabled=""/)).not.toBeNull();
  });
});
