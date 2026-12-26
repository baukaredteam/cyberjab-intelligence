import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { StatusBadge } from "./StatusBadge";
import {
  agentDefinitionStatus,
  artifactStatus,
  copilotSuggestionStatus,
  gateStatus,
  huntStatus,
  hypothesisProposalStatus,
  reviewQueueStatus,
  runStatus,
  sessionStatus,
} from "./status";

describe("status mapping matrix", () => {
  it.each([
    ["RUNNING", null, "Выполняется", "info", "RUNNING"],
    ["WAITING_HUMAN", "H1", "Ждёт ревью", "wait", "WAITING_HUMAN"],
    ["WAITING_HUMAN", "H2", "Ждёт ревью", "wait", "WAITING_HUMAN"],
    ["WAITING_HUMAN", "H3", "Ждёт ревью", "wait", "WAITING_HUMAN"],
    ["WAITING_HUMAN", "S4", "Ждёт решения", "wait", "WAITING_HUMAN"],
    ["COMPLETED", null, "Завершён", "success", "COMPLETED"],
    ["CANCELLED", null, "Отменён", "neutral", "CANCELLED"],
    ["FAILED", null, "Ошибка", "danger", "FAILED"],
    ["NO_GO", null, "NO-GO", "danger", "NO_GO"],
  ] as const)("run %s at %s", (status, stage, label, tone, code) => {
    expect(runStatus(status, stage)).toEqual({ label, tone, code });
  });

  it.each([
    ["PROPOSED", "Предложена", "neutral"],
    ["IN_REVIEW", "На ревью", "wait"],
    ["ACCEPTED", "Принята к охоте", "success"],
    ["REJECTED", "Отклонена", "danger"],
  ] as const)("hunt %s", (status, label, tone) => {
    expect(huntStatus(status)).toEqual({ label, tone, code: status });
  });

  it.each([
    ["PROPOSED", "Предложение", "neutral"],
    ["APPLIED", "Применено", "success"],
    ["DISCARDED", "Отклонено", "neutral"],
    ["SUPERSEDED", "Заменено", "neutral"],
  ] as const)("copilot suggestion %s", (status, label, tone) => {
    expect(copilotSuggestionStatus(status)).toEqual({ label, tone, code: status });
  });

  it.each([
    ["PASS", "success"],
    ["GO", "success"],
    ["ACCEPT", "success"],
    ["FAIL", "danger"],
    ["NO_GO", "danger"],
    ["REJECT", "danger"],
    ["ESCALATE", "danger"],
    ["CONDITIONAL", "wait"],
    ["NEEDS_CONTEXT", "wait"],
    ["REQUEST_CHANGES", "wait"],
    ["INCONCLUSIVE", "neutral"],
    ["SKIP", "neutral"],
  ] as const)("gate %s is %s", (outcome, tone) => {
    expect(gateStatus(outcome).tone).toBe(tone);
    expect(gateStatus(outcome).code).toBe(outcome);
  });

  it("keeps artifact, agent, session, hypothesis and feedback statuses human readable", () => {
    expect(artifactStatus("ACCEPTED")).toEqual({
      code: "ACCEPTED",
      label: "Принят",
      tone: "success",
    });
    expect(artifactStatus("ACCEPTED", true).label).toBe("Принята к охоте");
    expect(agentDefinitionStatus("APPROVED").tone).toBe("success");
    expect(agentDefinitionStatus("PROPOSED").code).toBe("PROPOSED");
    expect(sessionStatus("completed").label).toBe("Завершена");
    expect(sessionStatus("completed").code).toBe("completed");
    expect(hypothesisProposalStatus("ACCEPTED").tone).toBe("success");
    expect(reviewQueueStatus().tone).toBe("wait");
  });
});

describe("StatusBadge", () => {
  it("renders the human label as the badge and the machine code beside it", () => {
    const html = renderToStaticMarkup(
      <StatusBadge spec={runStatus("WAITING_HUMAN", "H1")} testId="harness-run-status" />,
    );
    expect(html).toContain('data-testid="harness-run-status"');
    expect(html).toContain('data-tone="wait"');
    expect(html).toContain('class="status-badge status-badge--wait">Ждёт ревью<');
    expect(html).toContain('class="status-code">WAITING_HUMAN<');
    expect(html.match(/status-badge status-badge--/g)).toHaveLength(1);
  });

  it("does not repeat the code when the human label already is the code", () => {
    const html = renderToStaticMarkup(<StatusBadge spec={gateStatus("PASS")} />);
    expect(html).toContain(">PASS<");
    expect(html).not.toContain("status-code");
  });
});

describe("semantic tokens and badge discipline CSS", () => {
  const css = readFileSync(fileURLToPath(new URL("../styles.css", import.meta.url)), "utf8");

  it("defines the semantic surface, text, accent and status tokens in :root", () => {
    for (const token of [
      "--surface-base",
      "--surface-panel",
      "--surface-raised",
      "--border-subtle",
      "--border-strong",
      "--text-primary",
      "--text-secondary",
      "--text-muted",
      "--accent",
      "--status-neutral-bg",
      "--status-neutral-fg",
      "--status-info-bg",
      "--status-info-fg",
      "--status-wait-bg",
      "--status-wait-fg",
      "--status-success-bg",
      "--status-success-fg",
      "--status-danger-bg",
      "--status-danger-fg",
      "--focus-ring",
    ]) {
      expect(css).toContain(`${token}:`);
    }
  });

  it("keeps wait/success/danger status tokens out of the purple accent family", () => {
    const root = css.slice(css.indexOf(":root"), css.indexOf("}", css.indexOf(":root")));
    const block = (name: string) => {
      const match = root.match(new RegExp(`${name}:\\s*([^;]+);`));
      return match?.[1]?.trim() ?? "";
    };
    expect(block("--status-wait-fg")).not.toBe(block("--accent"));
    expect(block("--status-success-fg")).not.toBe(block("--accent"));
    expect(block("--status-danger-fg")).not.toBe(block("--accent"));
    expect(root).toMatch(/--accent:\s*#6b4fe0/i);
  });

  it("disables transitions for prefers-reduced-motion and styles focus-visible", () => {
    expect(css).toContain("prefers-reduced-motion: reduce");
    expect(css).toContain(":focus-visible");
    expect(css).toContain("var(--focus-ring)");
    expect(css).toMatch(/\.status-badge--wait\s*\{[^}]*var\(--status-wait-bg\)/s);
  });
});
