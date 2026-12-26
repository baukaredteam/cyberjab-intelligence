import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../../api/client";
import {
  describeError,
  type DeliveryOut,
  type FeedbackOut,
} from "../../api/deliverables";
import {
  DeliveryHistory,
  FeedbackTriageBlock,
  buildDeliveryRequest,
  buildTriageBody,
  runFeedbackTriage,
  type TriageDraft,
} from "./DeliveryHistory";

const PRODUCT_ID = "00000000-0000-4000-8000-000000000001";
const REVISION_ID = "00000000-0000-4000-8000-000000000002";
const CUSTOMER_ID = "00000000-0000-4000-8000-000000000003";
const EXPORT_ID = "00000000-0000-4000-8000-000000000004";
const DELIVERY_ID = "00000000-0000-4000-8000-000000000005";
const FEEDBACK_ID = "00000000-0000-4000-8000-000000000006";
const ACTOR_ID = "00000000-0000-4000-8000-000000000007";
const OTHER_ACTOR_ID = "00000000-0000-4000-8000-000000000008";
const DEV_EMAIL = "analyst@cyberjab.local";

function feedback(overrides: Partial<FeedbackOut> = {}): FeedbackOut {
  return {
    id: FEEDBACK_ID,
    delivery_id: DELIVERY_ID,
    status: "DRAFT",
    due_at: "2026-12-25T12:00:00Z",
    occurred_at: "2026-12-25T10:00:00Z",
    verdict: null,
    triaged_at: null,
    triaged_by: null,
    ...overrides,
  };
}

function delivery(overrides: Partial<DeliveryOut> = {}): DeliveryOut {
  return {
    id: DELIVERY_ID,
    customer_id: CUSTOMER_ID,
    product_id: PRODUCT_ID,
    export_id: EXPORT_ID,
    revision_id: REVISION_ID,
    actor_id: ACTOR_ID,
    channel_code: "HUMAN_RECORDED",
    occurred_at: "2026-12-25T10:05:00Z",
    note: null,
    feedback: feedback(),
    ...overrides,
  };
}

function renderHistory(): string {
  return renderToStaticMarkup(
    <DeliveryHistory productId={PRODUCT_ID} revisionId={REVISION_ID} />,
  );
}

function renderBlock(
  item: FeedbackOut,
  options: { busy?: boolean; error?: ApiError | null; draft?: TriageDraft } = {},
): string {
  return renderToStaticMarkup(
    <FeedbackTriageBlock
      feedback={item}
      draft={options.draft ?? { verdict: "USEFUL", note: "" }}
      busy={options.busy ?? false}
      error={options.error ?? null}
      onDraftChange={vi.fn()}
      onSubmit={vi.fn()}
    />,
  );
}

function buttonTag(html: string, testId: string): string {
  const match = html.match(new RegExp(`<button[^>]*data-testid="${testId}"[^>]*>`));
  return match?.[0] ?? "";
}

describe("DeliveryHistory", () => {
  it("shows the human delivery history entry point and DRAFT wording", () => {
    const html = renderHistory();
    expect(html).toContain('data-testid="delivery-history"');
    expect(html).toContain("История доставки");
    expect(html).toContain("DRAFT");
    expect(html).toContain("Показать историю");
  });

  it("offers no send, notify or transport control", () => {
    const html = renderHistory();
    expect(html).not.toMatch(/отправ|send|notify|smtp|webhook/i);
  });
});

describe("FeedbackTriageBlock", () => {
  it("renders the triage form for a DRAFT feedback with verdict options and note limit", () => {
    const html = renderBlock(feedback());
    expect(html).toContain('data-testid="triage-form"');
    expect(html).toContain('data-testid="triage-verdict"');
    expect(html).toMatch(/<option value="USEFUL"[^>]*>Полезно<\/option>/);
    expect(html).toMatch(/<option value="NOT_USEFUL"[^>]*>Бесполезно<\/option>/);
    expect(html).toMatch(
      /<option value="NEEDS_FOLLOWUP"[^>]*>Нужно уточнить\/продолжить<\/option>/,
    );
    expect(html).toContain('data-testid="triage-note"');
    expect(html).toContain('maxLength="2000"');
    expect(html).toContain('data-testid="triage-submit"');
    expect(html).toContain("DRAFT");
    expect(html).not.toContain('data-testid="triage-status"');
    expect(html).not.toContain('data-testid="triage-error"');
    expect(buttonTag(html, "triage-submit")).not.toContain("disabled");
  });

  it("disables triage submit while busy", () => {
    const html = renderBlock(feedback(), { busy: true });
    expect(buttonTag(html, "triage-submit")).toContain("disabled");
  });

  it("shows TRIAGED status without the form for a triaged feedback", () => {
    const html = renderBlock(
      feedback({
        status: "TRIAGED",
        verdict: "USEFUL",
        triaged_at: "2026-12-25T11:30:00Z",
        triaged_by: OTHER_ACTOR_ID,
      }),
    );
    expect(html).toContain('data-testid="triage-status"');
    expect(html).toMatch(
      /TRIAGED · Полезно · .+ · 00000000-0000-4000-8000-000000000008/,
    );
    expect(html).not.toContain("TRIAGED · USEFUL");
    expect(html).not.toContain('data-testid="triage-form"');
    expect(html).not.toContain('data-testid="triage-submit"');
  });

  it.each([
    ["USEFUL", "Полезно"],
    ["NOT_USEFUL", "Бесполезно"],
    ["NEEDS_FOLLOWUP", "Нужно уточнить/продолжить"],
  ] as const)("renders the Russian verdict label for %s", (verdict, label) => {
    const html = renderBlock(
      feedback({
        status: "TRIAGED",
        verdict,
        triaged_at: "2026-12-25T11:30:00Z",
        triaged_by: OTHER_ACTOR_ID,
      }),
    );
    expect(html).toMatch(
      new RegExp(
        `TRIAGED · ${label.replace("/", "\\/")} · .+ · ${OTHER_ACTOR_ID}`,
      ),
    );
    expect(html).not.toContain(`· ${verdict} ·`);
  });

  it("uses a dash when a triaged feedback has no verdict", () => {
    const html = renderBlock(
      feedback({ status: "TRIAGED", verdict: null }),
    );
    expect(html).toMatch(/TRIAGED · — · — · —/);
  });

  it("shows a readable triage error banner with the code even after reload", () => {
    const html = renderBlock(
      feedback({ status: "TRIAGED", verdict: "USEFUL" }),
      {
        error: describeError(
          new ApiError(409, "CONFLICT", "FEEDBACK_ALREADY_TRIAGED", "cid-409"),
        ),
      },
    );
    expect(html).toContain('data-testid="triage-error"');
    expect(html).toContain("Обратная связь уже обработана (FEEDBACK_ALREADY_TRIAGED)");
    expect(html).toContain("Код обращения: cid-409");
    expect(html).toContain('data-testid="triage-status"');
  });
});

describe("triage payloads", () => {
  it("sends an empty note as null and trims/length-limits the note", () => {
    expect(buildTriageBody("USEFUL", "   ")).toEqual({ verdict: "USEFUL", note: null });
    expect(buildTriageBody("NOT_USEFUL", "  Коротко  ")).toEqual({
      verdict: "NOT_USEFUL",
      note: "Коротко",
    });
    const long = buildTriageBody("NEEDS_FOLLOWUP", "x".repeat(2500));
    expect(long.verdict).toBe("NEEDS_FOLLOWUP");
    expect(long.note).toHaveLength(2000);
  });

  it("keeps the existing delivery record payload shape", () => {
    expect(buildDeliveryRequest(REVISION_ID, EXPORT_ID, ACTOR_ID, "   ")).toEqual({
      revision_id: REVISION_ID,
      export_id: EXPORT_ID,
      actor_id: ACTOR_ID,
      expected_revision_id: REVISION_ID,
      note: null,
    });
    expect(buildDeliveryRequest(REVISION_ID, EXPORT_ID, ACTOR_ID, " Заметка ")).toEqual({
      revision_id: REVISION_ID,
      export_id: EXPORT_ID,
      actor_id: ACTOR_ID,
      expected_revision_id: REVISION_ID,
      note: " Заметка ",
    });
  });
});

describe("runFeedbackTriage", () => {
  it("posts the triage body and replaces the feedback in local deliveries", async () => {
    const updated = feedback({
      status: "TRIAGED",
      verdict: "USEFUL",
      triaged_at: "2026-12-25T11:00:00Z",
      triaged_by: ACTOR_ID,
    });
    const triage = vi.fn(async () => updated);
    const before = [delivery()];
    const outcome = await runFeedbackTriage({
      deliveries: before,
      feedbackId: FEEDBACK_ID,
      verdict: "USEFUL",
      note: "   ",
      context: { devEmail: DEV_EMAIL },
      triage,
    });
    expect(triage).toHaveBeenCalledWith({ devEmail: DEV_EMAIL }, FEEDBACK_ID, {
      verdict: "USEFUL",
      note: null,
    });
    expect(outcome.ok).toBe(true);
    expect(outcome.shouldReload).toBe(false);
    expect(outcome.error).toBeNull();
    expect(outcome.deliveries[0]?.feedback).toEqual(updated);
    expect(before[0]?.feedback.status).toBe("DRAFT");
  });

  it("reloads on 409 FEEDBACK_ALREADY_TRIAGED and keeps a mapped error", async () => {
    const triage = vi.fn(async () => {
      throw new ApiError(409, "CONFLICT", "FEEDBACK_ALREADY_TRIAGED", "cid-409");
    });
    const reloaded = [
      delivery({
        feedback: feedback({
          status: "TRIAGED",
          verdict: "NOT_USEFUL",
          triaged_at: "2026-12-25T11:45:00Z",
          triaged_by: OTHER_ACTOR_ID,
        }),
      }),
    ];
    const reload = vi.fn(async () => reloaded);
    const outcome = await runFeedbackTriage({
      deliveries: [delivery()],
      feedbackId: FEEDBACK_ID,
      verdict: "NOT_USEFUL",
      note: "",
      context: { devEmail: DEV_EMAIL },
      triage,
      reload,
    });
    expect(reload).toHaveBeenCalledTimes(1);
    expect(outcome.ok).toBe(false);
    expect(outcome.shouldReload).toBe(true);
    expect(outcome.error?.message).toBe(
      "Обратная связь уже обработана (FEEDBACK_ALREADY_TRIAGED)",
    );
    expect(outcome.error?.correlationId).toBe("cid-409");
    expect(outcome.deliveries).toEqual(reloaded);
  });

  it("shows a readable error without reloading on 404", async () => {
    const triage = vi.fn(async () => {
      throw new ApiError(404, "NOT_FOUND", "Feedback task not found");
    });
    const reload = vi.fn(async () => null);
    const before = [delivery()];
    const outcome = await runFeedbackTriage({
      deliveries: before,
      feedbackId: FEEDBACK_ID,
      verdict: "USEFUL",
      note: "",
      context: { devEmail: DEV_EMAIL },
      triage,
      reload,
    });
    expect(reload).not.toHaveBeenCalled();
    expect(outcome.ok).toBe(false);
    expect(outcome.shouldReload).toBe(false);
    expect(outcome.error?.message).toBe("Не найдено (NOT_FOUND)");
    expect(outcome.deliveries).toBe(before);
  });

  it("maps 422 validation errors and does not reload", async () => {
    const triage = vi.fn(async () => {
      throw new ApiError(422, "VALIDATION", "Validation failed");
    });
    const reload = vi.fn(async () => null);
    const outcome = await runFeedbackTriage({
      deliveries: [delivery()],
      feedbackId: FEEDBACK_ID,
      verdict: "NEEDS_FOLLOWUP",
      note: "x".repeat(2000),
      context: { devEmail: DEV_EMAIL },
      triage,
      reload,
    });
    expect(reload).not.toHaveBeenCalled();
    expect(outcome.ok).toBe(false);
    expect(outcome.error?.message).toBe("Некорректные данные запроса (VALIDATION)");
  });
});
