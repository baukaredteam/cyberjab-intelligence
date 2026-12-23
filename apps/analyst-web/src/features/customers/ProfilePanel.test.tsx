import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { ProfileResponse } from "../../api/client";
import { ProfilePanel } from "./ProfilePanel";
import { ORGANIZATION_TABS, nextTabIndex } from "./tabs";

const PROFILE = {
  customer_id: "00000000-0000-0000-0000-000000000001",
  current_revision: {
    id: "00000000-0000-0000-0000-000000000002",
    customer_id: "00000000-0000-0000-0000-000000000001",
    entity_type: "profile",
    revision_no: 2,
    content_digest: "a".repeat(64),
    created_at: "2026-12-05T10:00:00Z",
    actor_email: "steward@cyberjab.local",
    approval: {
      decision: "APPROVED",
      approver_email: "reviewer@cyberjab.local",
      active: false,
    },
    content: {
      schema: "organization-context/v1",
      company: "Northwind Aviation",
      sector: "aviation",
      geo: ["Kazakhstan"],
      platforms: ["windows"],
      technologies: ["exchange", "exim"],
      website: "https://northwind.example",
      custom_extension: { retention_days: 30 },
    },
  },
  approved_revision: null,
} as unknown as ProfileResponse;

function render(props: Parameters<typeof ProfilePanel>[0]): string {
  return renderToStaticMarkup(<ProfilePanel {...props} />);
}

describe("ProfilePanel", () => {
  it("renders a read-only profile with unknown values and preserved keys", () => {
    const html = render({
      status: "success",
      profile: PROFILE,
      canApprove: false,
      approving: false,
    });
    expect(html).toContain("Northwind Aviation");
    expect(html).toContain("неизвестно");
    expect(html).toContain("Сайт");
    expect(html).toContain("https://northwind.example");
    expect(html).toContain("Технологии / вендоры");
    expect(html).toContain("exchange, exim");
    expect(html).not.toContain('<li class="mono">website</li>');
    expect(html).not.toContain('<li class="mono">technologies</li>');
    expect(html).toContain("custom_extension");
    expect(html).toContain("Неизвестные ключи сохранены");
    expect(html).toContain("Одобрение неактивно");
    expect(html).not.toContain("Одобрить ревизию");
  });

  it("shows the approval control to a reviewer", () => {
    const html = render({
      status: "success",
      profile: PROFILE,
      canApprove: true,
      approving: false,
      onApprove: () => undefined,
    });
    expect(html).toContain("Одобрить ревизию");
    expect(html).toContain("Обоснование одобрения");
    expect(html).toContain("Автор ревизии не может одобрить");
  });

  it("hides the approval control from the revision author", () => {
    const html = render({
      status: "success",
      profile: PROFILE,
      canApprove: true,
      currentUserEmail: "steward@cyberjab.local",
      approving: false,
      onApprove: () => undefined,
    });
    expect(html).not.toContain("Одобрить ревизию");
    expect(html).not.toContain("Обоснование одобрения");
  });

  it("renders loading and empty states", () => {
    expect(render({ status: "pending", canApprove: false, approving: false })).toContain(
      "Загрузка профиля",
    );
    expect(
      render({ status: "success", profile: undefined, canApprove: false, approving: false }),
    ).toContain("Профиль ещё не загружен");
  });

  it("shows import and editor controls only to a customer steward", () => {
    const steward = render({
      status: "success",
      profile: PROFILE,
      canApprove: false,
      canEdit: true,
      approving: false,
      onOpenImport: () => undefined,
      onOpenEditor: () => undefined,
    });
    expect(steward).toContain("Импорт YAML");
    expect(steward).toContain("Редактировать форму");

    const readOnly = render({
      status: "success",
      profile: PROFILE,
      canApprove: false,
      canEdit: false,
      approving: false,
      onOpenImport: () => undefined,
      onOpenEditor: () => undefined,
    });
    expect(readOnly).not.toContain("Импорт YAML");
    expect(readOnly).not.toContain("Редактировать форму");
  });

  it("lets a steward import the first revision of an empty profile", () => {
    const html = render({
      status: "success",
      profile: undefined,
      canApprove: false,
      canEdit: true,
      approving: false,
      onOpenImport: () => undefined,
    });
    expect(html).toContain("Профиль ещё не загружен");
    expect(html).toContain("Импорт YAML");
  });
});

describe("organization tabs", () => {
  it("lists the five required tabs", () => {
    expect(ORGANIZATION_TABS.map((tab) => tab.label)).toEqual([
      "Обзор",
      "Профиль",
      "PIR",
      "Источники и поля",
      "История",
    ]);
  });

  it("moves focus with arrows, Home and End", () => {
    expect(nextTabIndex(0, "ArrowRight", 5)).toBe(1);
    expect(nextTabIndex(4, "ArrowRight", 5)).toBe(0);
    expect(nextTabIndex(0, "ArrowLeft", 5)).toBe(4);
    expect(nextTabIndex(2, "Home", 5)).toBe(0);
    expect(nextTabIndex(2, "End", 5)).toBe(4);
    expect(nextTabIndex(2, "Enter", 5)).toBe(2);
    expect(nextTabIndex(0, "ArrowRight", 0)).toBe(0);
  });
});
