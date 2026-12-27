import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client";
import type {
  IntelligenceItem,
  MatchDetail,
  RequestContext,
} from "../api/client";
import {
  describeError,
  type IntelNotificationOut,
  type IntelNotificationRequest,
} from "../api/deliverables";

const workspace = vi.hoisted(() => ({
  current: {
    identity: "analyst",
    devEmail: "analyst@cyberjab.local",
    customerId: "11111111-1111-4111-8111-111111111111",
    roles: ["ANALYST"],
  },
}));

vi.mock("../workspace", () => ({
  useWorkspace: () => ({
    ...workspace.current,
    customers: [],
    customersStatus: "success",
    setIdentity: () => undefined,
    setCustomerId: () => undefined,
    meStatus: "success",
  }),
}));

import {
  DrawerContent,
  IntelligencePage,
  IntelNotificationFormView,
  IntelNotificationPanel,
  initialNotificationTitle,
  notificationMatchKey,
  submitIntelNotification,
  type IntelNotificationFormViewProps,
} from "./IntelligencePage";

const CUSTOMER_ID = "11111111-1111-4111-8111-111111111111";
const REPORT_ID = "22222222-2222-4222-8222-222222222222";
const MATCH_ID = "33333333-3333-4333-8333-333333333333";
const MATCH_REVISION_ID = "44444444-4444-4444-8444-444444444444";
const REPORT_REVISION_ID = "55555555-5555-4555-8555-555555555555";
const DEV_EMAIL = "analyst@cyberjab.local";

const ITEM: IntelligenceItem = {
  customer_id: CUSTOMER_ID,
  outcome: "MATCH",
  report_id: REPORT_ID,
  summary: "Сводка материала",
  title: "Заголовок разведданных",
};

const MATCH: MatchDetail = {
  actor: "system",
  content_digest: "a".repeat(64),
  created_at: "2026-12-25T10:00:00Z",
  effective_revision_no: 2,
  factors: [
    {
      evidence_field: "sector",
      evidence_value: "energy",
      explanation: "Сектор совпадает",
      factor: "sector",
      state: "MATCH",
    },
  ],
  head_revision_no: 2,
  inventory_revision_id: null,
  match_id: MATCH_ID,
  outcome: "MATCH",
  override_stale: false,
  pir_revision_id: null,
  prepared_card: {
    evidence_pointers: [],
    hypothesis_brief: {
      alternatives: [],
      rationale: "Обоснование",
      statement: "Гипотеза",
    },
    limitations: [],
    outcome: "MATCH",
    recommended_route: "START_ANALYSIS",
    relevance_summary: [],
    rule_version: "v1",
    template_version: "v1",
  },
  profile_revision_id: null,
  rationale: "Причина",
  reassessment_required: false,
  report_revision_id: REPORT_REVISION_ID,
  revision_id: MATCH_REVISION_ID,
  revision_no: 2,
  rule_version: "v1",
};

const CREATED: IntelNotificationOut = {
  id: "66666666-6666-4666-8666-666666666666",
  customer_id: CUSTOMER_ID,
  match_revision_id: MATCH_REVISION_ID,
  product_type: "INTEL_NOTIFICATION",
  current_revision: {
    id: "77777777-7777-4777-8777-777777777777",
    revision_no: 4,
    title: "Заголовок разведданных",
    body: "Текст уведомления",
    source_refs: [
      {
        entity: "report",
        revision_id: REPORT_REVISION_ID,
        digest: "b".repeat(64),
      },
    ],
    content_digest: "c".repeat(64),
    created_at: "2026-12-25T11:00:00Z",
  },
};

function fakeCreate() {
  return vi.fn<
    (
      context: RequestContext,
      customerId: string,
      body: IntelNotificationRequest,
    ) => Promise<IntelNotificationOut>
  >(async () => CREATED);
}

function buttonTag(html: string, testId: string): string {
  const match = html.match(new RegExp(`<button[^>]*data-testid="${testId}"[^>]*>`));
  return match?.[0] ?? "";
}

function renderView(
  overrides: Partial<IntelNotificationFormViewProps> = {},
): string {
  const props: IntelNotificationFormViewProps = {
    outcome: "MATCH",
    title: "Заголовок разведданных",
    body: "Текст уведомления",
    busy: false,
    error: null,
    created: null,
    onTitleChange: vi.fn(),
    onBodyChange: vi.fn(),
    onSubmit: vi.fn(),
    ...overrides,
  };
  return renderToStaticMarkup(
    <MemoryRouter>
      <IntelNotificationFormView {...props} />
    </MemoryRouter>,
  );
}

function renderPanel(): string {
  return renderToStaticMarkup(
    <MemoryRouter>
      <IntelNotificationPanel match={MATCH} item={ITEM} customerId={CUSTOMER_ID} />
    </MemoryRouter>,
  );
}

function renderDrawer(): string {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return renderToStaticMarkup(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <DrawerContent
          match={MATCH}
          item={ITEM}
          tab="overview"
          analysis={null}
          setAnalysis={() => undefined}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("intel notification entry point", () => {
  it("offers the draft button in the overview drawer without an analysis or hypothesis", () => {
    const html = renderDrawer();
    expect(html).toContain('data-testid="intel-notification-open"');
    expect(html).toContain("Черновик уведомления");
    expect(html).not.toContain('data-testid="intel-notification-form"');
  });

  it("renders the entry button from the panel before it is opened", () => {
    const html = renderPanel();
    expect(html).toContain('data-testid="intel-notification-open"');
    expect(html).not.toContain('data-testid="intel-notification-form"');
    expect(html).not.toContain('data-testid="intel-notification-title"');
  });

  it("truncates the prefilled title to 300 characters", () => {
    const long = `Начало ${"я".repeat(400)}`;
    const title = initialNotificationTitle(long);
    expect(title).toHaveLength(300);
    expect(title).toBe(long.slice(0, 300));
    expect(initialNotificationTitle("Коротко")).toBe("Коротко");
  });

  it("keys the notification form by match and revision so a switch resets it", () => {
    const otherMatch = {
      ...MATCH,
      match_id: "88888888-8888-4888-8888-888888888888",
      revision_id: "99999999-9999-4999-8999-999999999999",
    };
    expect(notificationMatchKey(MATCH)).toContain(MATCH_REVISION_ID);
    expect(notificationMatchKey(otherMatch)).not.toBe(notificationMatchKey(MATCH));
    expect(notificationMatchKey({ ...MATCH, revision_id: otherMatch.revision_id })).not.toBe(
      notificationMatchKey(MATCH),
    );
  });
});

describe("IntelNotificationFormView", () => {
  it("shows the outcome, prefilled title limit, body limit and disabled submit on empty body", () => {
    const html = renderView({
      outcome: "NO_MATCH",
      title: initialNotificationTitle(`Тема ${"z".repeat(400)}`),
      body: "",
    });
    expect(html).toContain('data-testid="intel-notification-form"');
    expect(html).toContain('data-testid="intel-notification-outcome"');
    expect(html).toContain("Итог матча: NO_MATCH");
    expect(html).toContain('data-testid="intel-notification-title"');
    expect(html).toContain('maxLength="300"');
    expect(html).toContain(`value="${`Тема ${"z".repeat(400)}`.slice(0, 300)}"`);
    expect(html).toContain('data-testid="intel-notification-body"');
    expect(html).toContain('maxLength="20000"');
    expect(html).toContain('data-testid="intel-notification-create"');
    expect(buttonTag(html, "intel-notification-create")).toContain("disabled");
    expect(html).not.toContain('data-testid="intel-notification-error"');
    expect(html).not.toContain('data-testid="intel-notification-result"');
  });

  it("enables submit once title and body are non-empty", () => {
    const html = renderView({ title: "Тема", body: "Текст" });
    expect(buttonTag(html, "intel-notification-create")).not.toContain("disabled");
  });

  it("disables submit while a create request is in flight", () => {
    const html = renderView({ busy: true });
    expect(buttonTag(html, "intel-notification-create")).toContain("disabled");
    expect(html).toContain("Создание…");
  });

  it("shows the created revision message and the reports link", () => {
    const html = renderView({ created: CREATED });
    expect(html).toContain('data-testid="intel-notification-result"');
    expect(html).toContain("Черновик уведомления создан/обновлён, ревизия 4");
    expect(html).toContain('data-testid="intel-notification-open-reports"');
    expect(html).toContain('href="/reports"');
    expect(html).toContain("Открыть в Отчётах");
  });

  it("shows a readable INVALID_PROVENANCE error on 409", () => {
    const html = renderView({
      error: describeError(
        new ApiError(409, "CONFLICT", "INVALID_PROVENANCE", "cid-409"),
      ),
    });
    expect(html).toContain('data-testid="intel-notification-error"');
    expect(html).toContain("Провенанс не подтверждён (INVALID_PROVENANCE)");
    expect(html).toContain("Код обращения: cid-409");
    expect(html).not.toContain('data-testid="intel-notification-result"');
  });

  it("shows a readable not-found error on 404", () => {
    const html = renderView({
      error: describeError(new ApiError(404, "NOT_FOUND", "Match revision not found")),
    });
    expect(html).toContain('data-testid="intel-notification-error"');
    expect(html).toContain("Не найдено (NOT_FOUND)");
  });
});

describe("submitIntelNotification", () => {
  it("POSTs match_revision_id, title and body through the injected creator", async () => {
    const create = fakeCreate();
    const outcome = await submitIntelNotification({
      create,
      context: { devEmail: DEV_EMAIL },
      customerId: CUSTOMER_ID,
      match: MATCH,
      fields: { title: "Заголовок", body: "Текст" },
    });
    expect(outcome).toEqual({ ok: true, notification: CREATED });
    expect(create).toHaveBeenCalledWith({ devEmail: DEV_EMAIL }, CUSTOMER_ID, {
      match_revision_id: MATCH_REVISION_ID,
      title: "Заголовок",
      body: "Текст",
    });
  });

  it("clamps title to 300 and body to 20000 before sending", async () => {
    const create = fakeCreate();
    await submitIntelNotification({
      create,
      context: { devEmail: DEV_EMAIL },
      customerId: CUSTOMER_ID,
      match: MATCH,
      fields: { title: "т".repeat(350), body: "б".repeat(25000) },
    });
    const sent = create.mock.calls[0]?.[2] as
      | { match_revision_id: string; title: string; body: string }
      | undefined;
    expect(sent?.title).toHaveLength(300);
    expect(sent?.body).toHaveLength(20000);
  });

  it("refuses whitespace-only fields without calling the API", async () => {
    const create = vi.fn(async () => CREATED);
    const outcome = await submitIntelNotification({
      create,
      context: { devEmail: DEV_EMAIL },
      customerId: CUSTOMER_ID,
      match: MATCH,
      fields: { title: "   ", body: "Текст" },
    });
    expect(create).not.toHaveBeenCalled();
    expect(outcome.ok).toBe(false);
    if (!outcome.ok) expect(outcome.error.message).toContain("заголовок");
  });

  it("maps 409 INVALID_PROVENANCE and 404 into readable errors", async () => {
    const conflict = await submitIntelNotification({
      create: vi.fn(async () => {
        throw new ApiError(409, "CONFLICT", "INVALID_PROVENANCE", "cid-9");
      }),
      context: { devEmail: DEV_EMAIL },
      customerId: CUSTOMER_ID,
      match: MATCH,
      fields: { title: "Заголовок", body: "Текст" },
    });
    expect(conflict.ok).toBe(false);
    if (!conflict.ok) {
      expect(conflict.error.message).toBe("Провенанс не подтверждён (INVALID_PROVENANCE)");
      expect(conflict.error.correlationId).toBe("cid-9");
    }
    const missing = await submitIntelNotification({
      create: vi.fn(async () => {
        throw new ApiError(404, "NOT_FOUND", "Match revision not found");
      }),
      context: { devEmail: DEV_EMAIL },
      customerId: CUSTOMER_ID,
      match: MATCH,
      fields: { title: "Заголовок", body: "Текст" },
    });
    expect(missing.ok).toBe(false);
    if (!missing.ok) expect(missing.error.message).toBe("Не найдено (NOT_FOUND)");
  });
});

describe("IntelligencePage full-text toggle", () => {
  function renderPage(): string {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    return renderToStaticMarkup(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/intelligence"]}>
          <IntelligencePage />
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  it("uses the visible label as the accessible name and omits aria-controls while closed", () => {
    const html = renderPage();
    const toggleTag = buttonTag(html, "intel-fulltext-toggle");
    expect(toggleTag).toContain('aria-expanded="false"');
    expect(toggleTag).not.toContain("aria-label");
    expect(toggleTag).not.toContain("aria-controls");
    const buttonHtml =
      html.match(/<button[^>]*data-testid="intel-fulltext-toggle"[\s\S]*?<\/button>/)?.[0] ?? "";
    expect(buttonHtml).not.toContain("aria-hidden");
    expect(buttonHtml).toContain("Полнотекстовый поиск");
    expect(buttonHtml).toContain("по утверждённым ревизиям");
    expect(html).not.toContain('id="intel-fulltext-panel"');
  });
});
