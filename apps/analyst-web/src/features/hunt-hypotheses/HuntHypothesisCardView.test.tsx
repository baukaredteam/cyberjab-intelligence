import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { HuntHypothesisCard } from "./api";
import { HuntHypothesisCardView } from "./HuntHypothesisCardView";

const CARD: HuntHypothesisCard = {
  id: "00000000-0000-4000-8000-000000000101",
  customerId: "00000000-0000-4000-8000-000000000102",
  reportId: "00000000-0000-4000-8000-000000000103",
  reportDigest: "a".repeat(64),
  techniqueId: "T1059.001",
  logSourceType: "Windows Sysmon",
  statement: "Подозрительный запуск PowerShell с обфусцированной командной строкой.",
  evidence: [
    {
      quote: "The actor executed PowerShell with encoded commands on Windows hosts.",
      reportRevisionId: "00000000-0000-4000-8000-000000000104",
      reportDigest: "a".repeat(64),
      verified: true,
    },
  ],
  admiralty: {
    sourceReliability: "B",
    informationCredibility: "3",
    confidence: "LOW",
  },
  aqlDraft: {
    query: "SELECT sourceip, username FROM events WHERE LOWER(devicepayload) LIKE '%powershell%'",
    mapping: [
      { sigmaField: "CommandLine", qradarField: "devicepayload", source: "DETERMINISTIC" },
      { sigmaField: "Image", qradarField: "processname", source: "LLM_PROPOSED" },
    ],
    staticCheck: "PASS",
    note: "Маппинг полей Sigma→QRadar; запрос не выполнялся.",
  },
  status: "PROPOSED",
  note: null,
  linkedCustomerId: null,
  linkedAsset: null,
  contentDigest: "b".repeat(64),
  createdAt: "2026-12-17T08:00:00Z",
};

function render(card: HuntHypothesisCard = CARD): string {
  return renderToStaticMarkup(<HuntHypothesisCardView card={card} />);
}

describe("HuntHypothesisCardView", () => {
  it("renders statement, status, ATT&CK, log source and Admiralty codes", () => {
    const html = render();
    expect(html).toContain('data-testid="hunt-hypothesis-card"');
    expect(html).toContain(CARD.statement);
    expect(html).toContain('data-testid="hunt-card-status"');
    expect(html).toContain("На рассмотрении");
    expect(html).toContain("T1059.001");
    expect(html).toContain("Windows Sysmon");
    const admiralty = html.slice(html.indexOf('data-testid="hunt-card-admiralty"'));
    expect(admiralty).toContain("B");
    expect(admiralty).toContain("3");
    expect(html).toContain("Низкая");
    expect(html).toContain("LOW");
  });

  it("shows verbatim quotes with the code-verification indicator", () => {
    const html = render();
    expect(html).toContain("The actor executed PowerShell with encoded commands on Windows hosts.");
    expect(html).toContain('data-testid="hunt-evidence-verified"');
    expect(html).toContain("Проверено кодом");
    expect(html).toContain("ревизия");
  });

  it("renders the AQL draft, static check and mapping provenance", () => {
    const html = render();
    expect(html).toContain("SELECT sourceip, username FROM events");
    expect(html).toContain("devicepayload");
    expect(html).toContain('data-testid="hunt-aql-static-check"');
    expect(html).toContain("PASS");
    expect(html).toContain('data-testid="hunt-aql-mapping"');
    expect(html).toContain("CommandLine");
    expect(html).toContain("devicepayload");
    expect(html).toContain("DETERMINISTIC");
    expect(html).toContain("Image");
    expect(html).toContain("processname");
    expect(html).toContain("LLM_PROPOSED");
    expect(html).toContain("запрос не выполнялся");
  });

  it("shows decision outcome and never shows vault refs or keys", () => {
    const html = render({
      ...CARD,
      status: "ACCEPTED",
      note: "Подтверждено по инвентарю.",
      linkedCustomerId: CARD.customerId,
      linkedAsset: { name: "dc-01", scope: "corp.example" },
    });
    expect(html).toContain("Принята");
    expect(html).toContain("Подтверждено по инвентарю.");
    expect(html).toContain("dc-01");
    expect(html).toContain("corp.example");
    expect(html).not.toContain("vault://");
    expect(html).not.toContain("sk-");
  });
});
