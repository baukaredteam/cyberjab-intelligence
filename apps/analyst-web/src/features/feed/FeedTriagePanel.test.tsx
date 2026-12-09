import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { FeedTriageView, type FeedTriageViewProps } from "./FeedTriagePanel";

const ITEMS = [
  {
    id: "item-1",
    title: "Synthetic report",
    externalId: "ext-1",
    tlp: "CLEAR",
    contentDigest: "a".repeat(64),
  },
];

const PROPOSALS = [
  {
    id: "proposal-1",
    itemId: "item-1",
    sourceReliability: "B",
    credibility: 2,
    rationale: "sourced IOC and TTP",
    proposedBy: "rule",
  },
];

const RATINGS = [
  {
    id: "rating-1",
    itemId: "item-1",
    decision: "ACCEPTED",
    sourceReliability: "B",
    credibility: 2,
    rationale: "confirmed by reviewer",
  },
];

function render(overrides: Partial<FeedTriageViewProps> = {}): string {
  const props: FeedTriageViewProps = {
    items: ITEMS,
    proposals: PROPOSALS,
    ratings: RATINGS,
    canPropose: true,
    canDecide: true,
    busyId: null,
    notice: null,
    onPropose: () => undefined,
    onDecide: () => undefined,
    ...overrides,
  };
  return renderToStaticMarkup(<FeedTriageView {...props} />);
}

describe("FeedTriageView", () => {
  it("lists feed items and shows the deterministic proposal score", () => {
    const html = render();
    expect(html).toContain("Материалы ленты");
    expect(html).toContain("Synthetic report");
    expect(html).toContain("B2 · rule");
    expect(html).toContain("ACCEPTED");
  });

  it("offers the human decision only to a reviewer", () => {
    expect(render({ canDecide: true })).toContain('data-testid="feed-accept-proposal-1"');
    const analystHtml = render({ canDecide: false });
    expect(analystHtml).not.toContain('data-testid="feed-accept-proposal-1"');
    expect(analystHtml).toContain("подтверждает человек");
  });

  it("hides the proposal action from a caller who cannot propose", () => {
    expect(render({ canPropose: false })).not.toContain('data-testid="feed-propose-item-1"');
  });

  it("renders an empty feed as a state, not as a fake row", () => {
    const html = render({ items: [], proposals: [], ratings: [] });
    expect(html).toContain("В ленте пока нет материалов");
    expect(html).not.toContain("feed-proposal");
  });
});
