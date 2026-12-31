import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { HuntHypothesisCard } from "./api";
import { HuntReviewDetail, type HuntReviewDetailProps } from "./HuntReviewDetail";

const CARD: HuntHypothesisCard = {
  id: "00000000-0000-4000-8000-000000000201",
  customerId: "00000000-0000-4000-8000-000000000202",
  reportId: "00000000-0000-4000-8000-000000000203",
  reportDigest: "a".repeat(64),
  techniqueId: "T1059.001",
  logSourceType: "Windows Sysmon",
  statement: "PowerShell с обфускацией на хостах Windows.",
  evidence: [
    {
      quote: "Synthetic verified sentence.",
      reportRevisionId: "00000000-0000-4000-8000-000000000204",
      reportDigest: "a".repeat(64),
      verified: true,
    },
  ],
  admiralty: { sourceReliability: "B", informationCredibility: "3", confidence: "LOW" },
  aqlDraft: { query: "SELECT * FROM events", mapping: [], staticCheck: "PASS", note: "draft" },
  status: "PROPOSED",
  note: null,
  linkedCustomerId: null,
  linkedAsset: null,
  contentDigest: "b".repeat(64),
  createdAt: "2026-12-17T08:00:00Z",
};

const CUSTOMERS = [{ id: CARD.customerId, name: "Northwind Aviation" }];

function props(overrides: Partial<HuntReviewDetailProps> = {}): HuntReviewDetailProps {
  return {
    card: CARD,
    note: "",
    onNoteChange: () => undefined,
    linkedCustomerId: CARD.customerId,
    customers: CUSTOMERS,
    onLinkedCustomerChange: () => undefined,
    assetName: "",
    onAssetNameChange: () => undefined,
    assetScope: "",
    onAssetScopeChange: () => undefined,
    canDecide: true,
    busy: false,
    onDecide: () => undefined,
    ...overrides,
  };
}

function render(overrides: Partial<HuntReviewDetailProps> = {}): string {
  return renderToStaticMarkup(<HuntReviewDetail {...props(overrides)} />);
}

describe("HuntReviewDetail", () => {
  it("disables Rework while the visible note is empty and enables it with a note", () => {
    const empty = render({ showRequestChanges: true, onRequestChanges: () => undefined, note: "" });
    const emptyButton = empty.match(/<button[^>]*data-testid="hunt-review-request-changes"[^>]*>/)?.[0] ?? "";
    expect(emptyButton).toContain("disabled");
    const withNote = render({
      showRequestChanges: true,
      onRequestChanges: () => undefined,
      note: "Уточнить область охоты",
    });
    const enabledButton = withNote.match(/<button[^>]*data-testid="hunt-review-request-changes"[^>]*>/)?.[0] ?? "";
    expect(enabledButton).not.toContain("disabled");
  });

  it("shows the hypothesis summary and review controls", () => {
    const html = render();
    expect(html).toContain(CARD.statement);
    expect(html).toContain("T1059.001");
    expect(html).toContain("Windows Sysmon");
    expect(html).toContain('data-testid="hunt-review-note"');
    expect(html).toContain('data-testid="hunt-review-linked-customer"');
    expect(html).toContain("Northwind Aviation");
    expect(html).toContain('data-testid="hunt-review-asset-name"');
    expect(html).toContain('data-testid="hunt-review-asset-scope"');
    expect(html).toContain('data-testid="hunt-review-accept"');
    expect(html).toContain('data-testid="hunt-review-reject"');
    expect(html).not.toContain('disabled=""');
  });

  it("keeps the decision buttons disabled for a non-reviewer", () => {
    const html = render({ canDecide: false });
    expect(html).toContain("Только роль REVIEWER");
    expect(html.match(/data-testid="hunt-review-(accept|reject)"[^>]*disabled=""/g)?.length).toBe(2);
  });

  it("keeps the normal approve label for a non-reviewer (locked, not pending ellipsis)", () => {
    const html = render({ canDecide: false });
    expect(html).toContain(">Принять</button>");
    expect(html).not.toContain(">…</button>");
    expect(html.match(/data-testid="hunt-review-(accept|reject)"[^>]*disabled=""/g)?.length).toBe(2);
  });

  it("disables both decisions while a request is in flight", () => {
    const html = render({ busy: true });
    expect(html.match(/data-testid="hunt-review-(accept|reject)"[^>]*disabled=""/g)?.length).toBe(2);
    expect(html).toContain(">…</button>");
  });

  it("shows REQUEST_CHANGES only for harness cards when the callback is supplied", () => {
    const withoutHarness = render();
    expect(withoutHarness).not.toContain('data-testid="hunt-review-request-changes"');
    const harness = render({
      showRequestChanges: true,
      onRequestChanges: () => undefined,
    });
    expect(harness).toContain('data-testid="hunt-review-request-changes"');
    expect(harness).toContain("На доработку");
  });

  it("renders an optional assessment slot without changing H1 controls", () => {
    const withoutSlot = render({ showRequestChanges: true, onRequestChanges: () => undefined });
    expect(withoutSlot).not.toContain('data-testid="m14-assessment-slot"');
    expect(withoutSlot).toContain('data-testid="hunt-review-accept"');
    expect(withoutSlot).toContain('data-testid="hunt-review-reject"');
    expect(withoutSlot).toContain('data-testid="hunt-review-request-changes"');
    expect(withoutSlot).toContain('data-testid="hunt-review-note"');

    const withSlot = render({
      showRequestChanges: true,
      onRequestChanges: () => undefined,
      assessmentSlot: (
        <div data-testid="m14-assessment-slot">Приоритет очереди, не вероятность</div>
      ),
    });
    expect(withSlot).toContain('data-testid="m14-assessment-slot"');
    expect(withSlot).toContain("Приоритет очереди, не вероятность");
    expect(withSlot).toContain('data-testid="hunt-review-accept"');
    expect(withSlot).toContain('data-testid="hunt-review-reject"');
    expect(withSlot).toContain('data-testid="hunt-review-request-changes"');
    expect(withSlot).toContain('data-testid="hunt-review-note"');
  });

  it("shows the v1 fallback note only when requested", () => {
    expect(render()).not.toContain('data-testid="m14-v1-note"');
    const html = render({ v1AssessmentNote: true });
    expect(html).toContain('data-testid="m14-v1-note"');
    expect(html).toContain("Карточка v1 · оценка недоступна");
    expect(html).not.toContain('data-testid="m14-score-value"');
    expect(html).toContain('data-testid="hunt-review-accept"');
  });

  it("shows a distinct note for an invalid v2 card instead of the v1 label", () => {
    const html = render({ assessmentFallbackNote: "Оценка v2 недоступна: артефакт не прошёл проверку" });
    expect(html).toContain('data-testid="m14-v1-note"');
    expect(html).toContain("Оценка v2 недоступна");
    expect(html).not.toContain("Карточка v1");
    expect(html).not.toContain('data-testid="m14-score-value"');
  });
});
