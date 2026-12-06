import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { InventoryResponse } from "../../api/client";
import { InventoryPanel } from "./InventoryPanel";

const CONTENT = {
  siem: [
    {
      name: "qradar-prod",
      scope: "siem",
      source: "customer_yaml",
      status_code: "declared",
    },
  ],
  log_sources: [
    {
      name: "windows-security",
      scope: "source",
      source: "edr_sample",
      status_code: "source_sampled",
    },
  ],
  fields: [
    {
      name: "event.action",
      scope: "source:windows-security",
      source: "customer_yaml",
      status_code: "declared",
      gap_reason: "not sampled",
      last_validated_at: null,
    },
    {
      name: "event.action",
      scope: "source:linux-audit",
      source: "customer_yaml",
      status_code: "source_sampled",
      gap_reason: "one-day sample",
      last_validated_at: null,
    },
    {
      name: "event.outcome",
      scope: "source:windows-security",
      source: "siem_confirmation",
      status_code: "verified",
      gap_reason: null,
      last_validated_at: "2026-12-06T10:00:00Z",
    },
  ],
};

const INVENTORY = {
  customer_id: "00000000-0000-0000-0000-000000000001",
  current_revision: {
    id: "00000000-0000-0000-0000-000000000002",
    customer_id: "00000000-0000-0000-0000-000000000001",
    entity_type: "inventory",
    revision_no: 2,
    content_digest: "c".repeat(64),
    created_at: "2026-12-06T10:00:00Z",
    actor_email: "steward@cyberjab.local",
    approval: {
      decision: "APPROVED",
      approver_email: "reviewer@cyberjab.local",
      active: false,
    },
    content: CONTENT,
    field_catalog: [
      {
        id: "00000000-0000-0000-0000-000000000010",
        name: "event.action",
        scope: "source:linux-audit",
        source: "customer_yaml",
        status_code: "source_sampled",
        gap_reason: "one-day sample",
        last_validated_at: null,
      },
      {
        id: "00000000-0000-0000-0000-000000000011",
        name: "event.action",
        scope: "source:windows-security",
        source: "customer_yaml",
        status_code: "declared",
        gap_reason: "not sampled",
        last_validated_at: null,
      },
      {
        id: "00000000-0000-0000-0000-000000000012",
        name: "event.outcome",
        scope: "source:windows-security",
        source: "siem_confirmation",
        status_code: "verified",
        gap_reason: null,
        last_validated_at: "2026-12-06T10:00:00Z",
      },
    ],
  },
  approved_revision: null,
} as unknown as InventoryResponse;

function render(props: Parameters<typeof InventoryPanel>[0]): string {
  return renderToStaticMarkup(<InventoryPanel {...props} />);
}

describe("InventoryPanel", () => {
  it("renders sources, both scope rows for one field name and honest provenance", () => {
    const html = render({
      status: "success",
      inventory: INVENTORY,
      canApprove: false,
      canEdit: false,
      approving: false,
    });
    expect(html).toContain("qradar-prod");
    expect(html).toContain("windows-security");
    expect((html.match(/event\.action/g) ?? []).length).toBe(2);
    expect(html).toContain("source:windows-security");
    expect(html).toContain("source:linux-audit");
    expect(html).toContain('data-status="declared">Заявлено');
    expect(html).toContain('data-status="source_sampled">Выборка источника');
    expect(html).toContain('data-status="verified">Подтверждено SIEM');
    expect(html).toContain("digest:");
    expect(html).not.toContain("Одобрить ревизию");
  });

  it("shows the approval control to a reviewer who is not the author", () => {
    const html = render({
      status: "success",
      inventory: INVENTORY,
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
      inventory: INVENTORY,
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
      inventory: INVENTORY,
      canApprove: false,
      canEdit: true,
      approving: false,
      onCommit: () => undefined,
    });
    expect(steward).toContain("Редактировать инвентарь");

    const readOnly = render({
      status: "success",
      inventory: INVENTORY,
      canApprove: false,
      canEdit: false,
      approving: false,
      onCommit: () => undefined,
    });
    expect(readOnly).not.toContain("Редактировать инвентарь");
  });

  it("renders empty and loading states", () => {
    const empty = render({
      status: "success",
      inventory: undefined,
      canApprove: false,
      canEdit: true,
      approving: false,
      onCommit: () => undefined,
    });
    expect(empty).toContain("Инвентарь ещё не загружен");
    expect(empty).toContain("Создать инвентарь");

    const loading = render({
      status: "pending",
      canApprove: false,
      canEdit: false,
      approving: false,
    });
    expect(loading).toContain("Загрузка инвентаря");
  });
});
