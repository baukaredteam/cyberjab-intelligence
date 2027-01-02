import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

vi.mock("../workspace", () => ({
  useWorkspace: () => ({
    identity: "analyst",
    devEmail: "analyst@cyberjab.local",
    customerId: "11111111-1111-4111-8111-111111111111",
    roles: ["ANALYST"],
    customers: [],
    customersStatus: "success",
    setIdentity: () => undefined,
    setCustomerId: () => undefined,
    meStatus: "success",
  }),
}));

vi.mock("../api/hooks", () => ({
  useMe: () => ({
    status: "success",
    data: { id: "99999999-9999-4999-8999-999999999999" },
  }),
  useFeed: () => ({ status: "success", data: [] }),
}));

vi.mock("../features/harness/hooks", () => ({
  useHarnessRuns: () => ({ status: "success", data: [] }),
  useHarnessTimeline: () => ({ status: "success", data: null }),
  useReportRunContext: () => ({ status: "success", data: null }),
  useCreateHarnessRun: () => ({ isPending: false, mutateAsync: vi.fn() }),
  useAdvanceHarnessRun: () => ({ isPending: false, mutateAsync: vi.fn() }),
  useCancelHarnessRun: () => ({ isPending: false, mutateAsync: vi.fn() }),
}));

import { HuntRunPage } from "./HuntRunPage";

describe("HuntRunPage runs list", () => {
  it("shows the 'no runs yet' empty state with its hint chips when the tenant has no runs", () => {
    const html = renderToStaticMarkup(
      <MemoryRouter>
        <HuntRunPage />
      </MemoryRouter>,
    );

    expect(html).toContain("Запусков пока нет");
    expect(html).toContain("Выберите MATCH-отчёт и запустите проверку.");
    expect(html).toContain("<li>выберите отчёт</li>");
    expect(html).toContain("<li>запустите run</li>");
    expect(html).toContain("<li>ревью H1</li>");
  });
});
