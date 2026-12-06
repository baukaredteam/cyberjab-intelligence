import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { PirResponse } from "../../api/client";
import { PirPanel } from "./PirPanel";

const PIR = {
  customer_id: "00000000-0000-0000-0000-000000000001",
  current_revision: {
    id: "00000000-0000-0000-0000-000000000002",
    customer_id: "00000000-0000-0000-0000-000000000001",
    entity_type: "pir",
    revision_no: 2,
    content_digest: "b".repeat(64),
    created_at: "2026-12-06T10:00:00Z",
    actor_email: "steward@cyberjab.local",
    approval: {
      decision: "APPROVED",
      approver_email: "reviewer@cyberjab.local",
      active: false,
    },
    content: {
      requirements: [
        {
          key: "R1",
          question: "Which SIEM events are retained?",
          priority: "P1",
          status: "OPEN",
        },
      ],
    },
  },
  approved_revision: null,
} as unknown as PirResponse;

function render(props: Parameters<typeof PirPanel>[0]): string {
  return renderToStaticMarkup(<PirPanel {...props} />);
}

describe("PirPanel", () => {
  it("renders the current requirements and their approval state", () => {
    const html = render({
      status: "success",
      pir: PIR,
      canApprove: false,
      canEdit: false,
      approving: false,
    });
    expect(html).toContain("Which SIEM events are retained?");
    expect(html).toContain("P1");
    expect(html).toContain("OPEN");
    expect(html).toContain("Одобрение неактивно");
    expect(html).toContain("digest:");
    expect(html).not.toContain("Одобрить ревизию");
  });

  it("shows the approval control to a reviewer who is not the author", () => {
    const html = render({
      status: "success",
      pir: PIR,
      canApprove: true,
      canEdit: false,
      currentUserEmail: "reviewer@cyberjab.local",
      approving: false,
      onApprove: () => undefined,
    });
    expect(html).toContain("Одобрить ревизию");
    expect(html).toContain("Обоснование одобрения");
  });

  it("hides the approval control from the author", () => {
    const html = render({
      status: "success",
      pir: PIR,
      canApprove: true,
      canEdit: true,
      currentUserEmail: "steward@cyberjab.local",
      approving: false,
      onApprove: () => undefined,
      onCommit: () => undefined,
    });
    expect(html).not.toContain("Одобрить ревизию");
  });

  it("offers the editor only to a customer steward", () => {
    const steward = render({
      status: "success",
      pir: PIR,
      canApprove: false,
      canEdit: true,
      approving: false,
      onCommit: () => undefined,
    });
    expect(steward).toContain("Редактировать PIR");

    const readOnly = render({
      status: "success",
      pir: PIR,
      canApprove: false,
      canEdit: false,
      approving: false,
      onCommit: () => undefined,
    });
    expect(readOnly).not.toContain("Редактировать PIR");
  });

  it("renders empty and loading states", () => {
    const empty = render({
      status: "success",
      pir: undefined,
      canApprove: false,
      canEdit: true,
      approving: false,
      onCommit: () => undefined,
    });
    expect(empty).toContain("PIR ещё не загружен");
    expect(empty).toContain("Создать PIR");

    const loading = render({
      status: "pending",
      canApprove: false,
      canEdit: false,
      approving: false,
    });
    expect(loading).toContain("Загрузка PIR");
  });
});
