import { AgentStudioPanel } from "../features/agent-studio/AgentStudioPanel";

/**
 * Agent Studio route: definitions, workers and the append-only run journal.
 * The panel owns all fetch/mutation; this page only anchors the route.
 */
export function AgentStudioPage() {
  return <AgentStudioPanel />;
}
