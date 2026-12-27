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
    expect(html).toContain('class="status-dot status-dot--wait"');
    expect(html).toContain('class="status-badge status-badge--wait">Ждёт ревью<');
    expect(html).toContain('class="status-code">WAITING_HUMAN<');
    expect(html.match(/status-badge status-badge--/g)).toHaveLength(1);
    expect(html.match(/status-dot status-dot--/g)).toHaveLength(1);
  });

  it("omits the machine code when showCode is false (human status only)", () => {
    const html = renderToStaticMarkup(
      <StatusBadge spec={runStatus("WAITING_HUMAN", "H1")} showCode={false} />,
    );
    expect(html).toContain(">Ждёт ревью<");
    expect(html).not.toContain("status-code");
    expect(html).not.toContain("WAITING_HUMAN");
  });

  it("does not repeat the code when the human label already is the code", () => {
    const html = renderToStaticMarkup(<StatusBadge spec={gateStatus("PASS")} />);
    expect(html).toContain(">PASS<");
    expect(html).not.toContain("status-code");
  });
});

describe("semantic tokens and badge discipline CSS", () => {
  const css = readFileSync(fileURLToPath(new URL("../styles.css", import.meta.url)), "utf8");

  it("defines the light semantic tokens in :root and a dark override", () => {
    for (const token of [
      "--bg",
      "--side",
      "--panel",
      "--card",
      "--line",
      "--line-strong",
      "--text",
      "--text-secondary",
      "--muted",
      "--accent",
      "--accent-hover",
      "--accent-active",
      "--accent-soft",
      "--accent-border",
      "--focus-ring",
      "--shadow-card",
      "--primary-bg",
      "--on-accent",
      "--status-neutral-fg",
      "--status-info-fg",
      "--status-wait-fg",
      "--status-success-fg",
      "--status-danger-fg",
      "--status-wait-dot",
      "--status-success-dot",
      "--status-danger-dot",
      "--surface-base",
      "--surface-panel",
      "--surface-raised",
      "--border-subtle",
      "--border-strong",
      "--text-primary",
      "--text-muted",
      "--status-neutral-bg",
      "--status-info-bg",
      "--status-wait-bg",
      "--status-success-bg",
      "--status-danger-bg",
    ]) {
      expect(css).toContain(`${token}:`);
    }
    expect(css).toContain(':root[data-theme="dark"]');
    expect(css).toMatch(/color-scheme:\s*light/);
    expect(css).toContain('color-scheme: dark');
  });

  it("pins the single violet accent and keeps status tones out of the accent family", () => {
    const root = css.slice(css.indexOf(":root"), css.indexOf("}", css.indexOf(":root")));
    const block = (name: string) => {
      const match = root.match(new RegExp(`${name}:\\s*([^;]+);`));
      return match?.[1]?.trim() ?? "";
    };
    expect(block("--status-wait-fg")).not.toBe(block("--accent"));
    expect(block("--status-success-fg")).not.toBe(block("--accent"));
    expect(block("--status-danger-fg")).not.toBe(block("--accent"));
    expect(root).toMatch(/--accent:\s*#6D28D9/i);
    expect(root).toMatch(/--bg:\s*#F7F7F8/i);
    expect(root).toMatch(/--panel:\s*#FFFFFF/i);
    expect(root).toMatch(/--text:\s*#18181B/i);
    expect(block("--status-wait-bg")).toBe("transparent");
    expect(block("--status-success-bg")).toBe("transparent");
    expect(block("--status-danger-bg")).toBe("transparent");
  });

  it("renders statuses as dot + text, never filled pills, and keeps focus/reduced-motion rules", () => {
    expect(css).toContain("prefers-reduced-motion: reduce");
    expect(css).toContain(":focus-visible");
    expect(css).toContain("var(--focus-ring)");
    expect(css).toMatch(/\.status-badge--wait\s*\{[^}]*color:\s*var\(--status-wait-fg\)/s);
    expect(css).toMatch(/\.status-badge\s*\{[^}]*background:\s*transparent/s);
    expect(css).toMatch(/\.status-badge\s*\{[^}]*border:\s*0/s);
    expect(css).toMatch(/\.status-dot\s*\{[^}]*width:\s*6px/s);
    expect(css).toMatch(/\.status-dot--wait\s*\{[^}]*background:\s*var\(--status-wait-dot\)/s);
    expect(css).toMatch(/\.status-dot--success\s*\{[^}]*background:\s*var\(--status-success-dot\)/s);
    expect(css).toMatch(/\.status-dot--danger\s*\{[^}]*background:\s*var\(--status-danger-dot\)/s);
  });

  it("ships light-first tokens with a dark data-theme override and no dark gradients/orbs", () => {
    expect(css).not.toMatch(/linear-gradient|radial-gradient/i);
    expect(css).toContain(":root[data-theme=\"dark\"]");
    const dark = css.slice(css.indexOf(':root[data-theme="dark"]'));
    expect(dark).toMatch(/--bg:\s*#101114/i);
    expect(dark).toContain("color-scheme: dark");
  });
});
