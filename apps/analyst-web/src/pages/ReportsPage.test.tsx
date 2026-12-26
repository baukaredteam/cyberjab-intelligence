import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type {
  DeliverableOut,
  HarnessArtifactRefOut,
  ProductType,
  SourceRefOut,
} from "../api/deliverables";
import { ReportsView } from "./ReportsPage";

const CUSTOMER_ID = "11111111-1111-4111-8111-111111111111";
const DIGEST_A = "a".repeat(64);
const DIGEST_B = "b".repeat(64);
const DIGEST_C = "c".repeat(64);

function sourceRef(entity: SourceRefOut["entity"], digest = DIGEST_A): SourceRefOut {
  return {
    entity,
    revision_id: "22222222-2222-4222-8222-222222222222",
    digest,
  };
}

function artifactRef(artifactId: string, digest = DIGEST_B): HarnessArtifactRefOut {
  return { artifactId, digest };
}

function deliverable(
  productType: ProductType,
  overrides: Partial<DeliverableOut> = {},
): DeliverableOut {
  return {
    id: `00000000-0000-4000-8000-00000000000${productType.length}`,
    customer_id: CUSTOMER_ID,
    product_type: productType,
    hypothesis_id: productType === "ANALYSIS_BRIEF" ? "33333333-3333-4333-8333-333333333333" : null,
    match_revision_id: productType === "INTEL_NOTIFICATION" ? "44444444-4444-4444-8444-444444444444" : null,
    harness_run_id: productType === "HUNT_REPORT" ? "55555555-5555-4555-8555-555555555555" : null,
    current_revision: {
      id: "66666666-6666-4666-8666-666666666666",
      revision_no: productType === "HUNT_REPORT" ? 3 : 1,
      title: `Заголовок ${productType}`,
      body: `Текст ${productType}`,
      content_digest: DIGEST_C,
      created_at: "2026-12-25T10:00:00Z",
      source_refs: [sourceRef("report"), artifactRef("artifact-0001")],
    },
    ...overrides,
  };
}

function render(items: DeliverableOut[] | null, error: unknown = null): string {
  return renderToStaticMarkup(
    <ReportsView items={items} error={error} devEmail="analyst@cyberjab.local" />,
  );
}

describe("ReportsView", () => {
  it("renders the unified reports and notifications copy without outdated wording", () => {
    const html = render([deliverable("ANALYSIS_BRIEF")]);
    expect(html).toContain("<h1>Отчёты и уведомления</h1>");
    expect(html).toContain(
      "Утверждённые отчёты по гипотезам, уведомления из разведданных и отчёты ханта: экспорт, запись доставки человеком и триаж фидбэка",
    );
    expect(html).not.toContain("из утверждённых гипотез");
    expect(html).not.toContain("Отправка и доставка в M1 отсутствуют");
    expect(html).not.toContain("Отправить");
  });

  it("renders three deliverable types with badges, revision, export and delivery panels", () => {
    const items = [
      deliverable("ANALYSIS_BRIEF"),
      deliverable("INTEL_NOTIFICATION"),
      deliverable("HUNT_REPORT"),
    ];
    const html = render(items);
    expect(html).toContain('data-testid="product-list"');
    expect(html.match(/data-testid="product-card"/g)).toHaveLength(3);
    expect(html).toContain('data-product-type="ANALYSIS_BRIEF"');
    expect(html).toContain('data-product-type="INTEL_NOTIFICATION"');
    expect(html).toContain('data-product-type="HUNT_REPORT"');
    expect(html.match(/data-testid="deliverable-type-badge"/g)).toHaveLength(3);
    expect(html).toContain("По гипотезе");
    expect(html).toContain("Из разведданных");
    expect(html).toContain("Отчёт ханта");
    expect(html).toContain("Заголовок ANALYSIS_BRIEF");
    expect(html).toContain("Текст ANALYSIS_BRIEF");
    expect(html).toContain("ревизия 1");
    expect(html).toContain("ревизия 3");
    expect(html.match(/data-testid="export-panel"/g)).toHaveLength(3);
    expect(html.match(/data-testid="delivery-history"/g)).toHaveLength(3);
  });

  it("renders readable source refs with short digests for ANALYSIS_BRIEF", () => {
    const html = render([
      deliverable("ANALYSIS_BRIEF", {
        current_revision: {
          ...deliverable("ANALYSIS_BRIEF").current_revision,
          source_refs: [sourceRef("hypothesis", DIGEST_A), sourceRef("report", DIGEST_B)],
        },
      }),
    ]);
    expect(html).toContain('data-testid="deliverable-refs"');
    expect(html).toContain("Гипотеза");
    expect(html).toContain("Отчёт");
    expect(html).toContain(`${DIGEST_A.slice(0, 12)}…`);
    expect(html).toContain(`${DIGEST_B.slice(0, 12)}…`);
    expect(html).not.toContain("Артефакт:");
  });

  it("renders only report and match source refs for INTEL_NOTIFICATION", () => {
    const html = render([
      deliverable("INTEL_NOTIFICATION", {
        current_revision: {
          ...deliverable("INTEL_NOTIFICATION").current_revision,
          source_refs: [
            sourceRef("report", DIGEST_A),
            sourceRef("match", DIGEST_B),
            artifactRef("should-not-render", DIGEST_C),
          ],
        },
      }),
    ]);
    expect(html).toContain("Отчёт");
    expect(html).toContain("Матч");
    expect(html).not.toContain("Артефакт:");
    expect(html).not.toContain("should-not-render");
  });

  it("renders harness artifact refs for HUNT_REPORT", () => {
    const html = render([
      deliverable("HUNT_REPORT", {
        current_revision: {
          ...deliverable("HUNT_REPORT").current_revision,
          source_refs: [
            artifactRef("11111111-2222-4333-8444-555555555555", DIGEST_B),
            sourceRef("hypothesis", DIGEST_A),
          ],
        },
      }),
    ]);
    expect(html).toContain(
      `Артефакт: 11111111-2222-4333-8444-555555555555 (${DIGEST_B.slice(0, 12)}…)`,
    );
    expect(html).not.toContain("Гипотеза");
  });

  it("renders a compact empty state with hint chips when there are no deliverables", () => {
    const html = render([]);
    expect(html).toContain("Отчётов пока нет");
    expect(html).not.toContain("Пока нет отчётов и уведомлений");
    expect(html).toContain('data-testid="empty-state"');
    expect(html).toContain("Утвердите гипотезу");
    expect(html).toContain("уведомление");
    expect(html).toContain("H3 ACCEPT");
    expect(html).toContain("<li>гипотеза</li>");
    expect(html).toContain("<li>уведомление</li>");
    expect(html).toContain("<li>HUNT_REPORT</li>");
    expect(html).not.toContain('data-testid="product-card"');
  });

  it("shows loading before the first response", () => {
    const html = render(null);
    expect(html).toContain('data-testid="loading-state"');
    expect(html).not.toContain('data-testid="empty-state"');
  });

  it("shows a load error instead of cards", () => {
    const html = render(null, new Error("Сеть недоступна"));
    expect(html).toContain('data-testid="error-banner"');
    expect(html).toContain("Сеть недоступна");
    expect(html).not.toContain('data-testid="product-card"');
  });
});
