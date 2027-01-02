import { useState } from "react";

import { Tabs, type TabItem } from "../../components/uistacks/tabs";
import { useWorkspace } from "../../workspace";
import { AgentsTab } from "./AgentsTab";
import { AuditTab } from "./AuditTab";
import { CandidatesTab } from "./CandidatesTab";
import { useRunIds, type MultiagentQueryContext } from "./hooks";
import { MemoryTab } from "./MemoryTab";
import { RunsTab } from "./RunsTab";

type MultiagentTab = "agents" | "runs" | "candidates" | "memory" | "audit";

export function MultiagentPage() {
  const { customerId, identity, devEmail } = useWorkspace();
  const context: MultiagentQueryContext = { identity, devEmail };
  const [tab, setTab] = useState<MultiagentTab>("agents");
  const { runIds, rememberRun } = useRunIds();
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  const tabItems: TabItem[] = [
    {
      value: "agents",
      label: "Агенты",
      testId: "multiagent-tab-agents",
      content: <AgentsTab customerId={customerId} context={context} />,
    },
    {
      value: "runs",
      label: "Запуски",
      testId: "multiagent-tab-runs",
      content: (
        <RunsTab
          customerId={customerId}
          context={context}
          runIds={runIds}
          selectedRunId={selectedRunId}
          onSelectRun={setSelectedRunId}
          onRunCreated={rememberRun}
        />
      ),
    },
    {
      value: "candidates",
      label: "Кандидаты",
      testId: "multiagent-tab-candidates",
      content: (
        <CandidatesTab
          customerId={customerId}
          context={context}
          runIds={runIds}
          selectedRunId={selectedRunId}
          onSelectRun={setSelectedRunId}
        />
      ),
    },
    {
      value: "memory",
      label: "Память",
      testId: "multiagent-tab-memory",
      content: <MemoryTab customerId={customerId} context={context} />,
    },
    {
      value: "audit",
      label: "Аудит",
      testId: "multiagent-tab-audit",
      content: (
        <AuditTab
          customerId={customerId}
          context={context}
          runIds={runIds}
          selectedRunId={selectedRunId}
          onSelectRun={setSelectedRunId}
        />
      ),
    },
  ];

  return (
    <div className="page multiagent-page" data-testid="multiagent-page">
      <header className="page-head">
        <h1>Мультиагентная генерация</h1>
        <p>
          Сетка агентов, поток выполнения, витрина кандидатов и аудит — в одном контуре
          организации.
        </p>
      </header>
      <Tabs
        items={tabItems}
        value={tab}
        onValueChange={(value) => setTab(value as MultiagentTab)}
        variant="underline"
        label="Разделы мультиагентной генерации"
      />
    </div>
  );
}
