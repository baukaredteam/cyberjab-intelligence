import { Button } from "../../components/uistacks/button";
import { Textarea } from "../../components/ui/textarea";
import type { CopilotAgent } from "./api";
import { COPILOT_AGENT_ROLE_LABELS, isCopilotCapableRole } from "./labels";

const FALLBACK_AGENT: CopilotAgent = {
  agentKey: "copilot",
  kind: "BUILTIN",
  role: "copilot",
  displayName: "Copilot",
  enabled: true,
  chatCapable: true,
};

function selectableAgents(agents: readonly CopilotAgent[]): CopilotAgent[] {
  const allowed = agents.filter(
    (agent) =>
      agent.kind === "BUILTIN" ||
      (agent.enabled && agent.chatCapable && isCopilotCapableRole(agent.role)),
  );
  return allowed.length > 0 ? allowed : [FALLBACK_AGENT];
}

function optionLabel(agent: CopilotAgent): string {
  if (agent.kind === "BUILTIN") {
    return agent.displayName;
  }
  const roleLabel = COPILOT_AGENT_ROLE_LABELS[agent.role] ?? agent.role;
  const version = agent.definitionVersion ? ` · v${agent.definitionVersion}` : "";
  return `${agent.displayName} · ${roleLabel}${version}`;
}

export type CopilotAgentSelectProps = {
  readonly agents: readonly CopilotAgent[];
  readonly value: string;
  readonly onChange: (value: string) => void;
  readonly disabled?: boolean;
};

export function CopilotAgentSelect({
  agents,
  value,
  onChange,
  disabled = false,
}: CopilotAgentSelectProps) {
  const options = selectableAgents(agents);
  const selected = options.some((agent) => agent.agentKey === value)
    ? value
    : (options[0]?.agentKey ?? "copilot");
  return (
    <label className="min-w-0 flex-1">
      <span className="sr-only">Агент</span>
      <select
        data-testid="copilot-agent-select"
        aria-label="Агент"
        value={selected}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="h-8 w-full min-w-0 rounded-full border border-[var(--line)] bg-bg px-2.5 text-[12px] leading-4 text-fg-muted outline-none focus-visible:border-[var(--select)] focus-visible:ring-2 focus-visible:ring-[var(--accent-soft)] disabled:opacity-50"
      >
        {options.map((agent) => (
          <option key={agent.agentKey} value={agent.agentKey}>
            {optionLabel(agent)}
          </option>
        ))}
      </select>
    </label>
  );
}

export type CopilotComposerProps = {
  readonly input: string;
  readonly onInputChange: (value: string) => void;
  readonly agentKey: string;
  readonly onAgentChange: (value: string) => void;
  readonly agents: readonly CopilotAgent[];
  readonly sending: boolean;
  readonly archived: boolean;
  readonly onSubmit: () => void;
  readonly submitVariant?: "primary" | "secondary" | undefined;
};

/**
 * Compact sticky composer: shadcn Textarea + native agent select + UI Stacks Button.
 * The capability hint and 4000-character counter stay sr-only.
 */
export function CopilotComposer({
  input,
  onInputChange,
  agentKey,
  onAgentChange,
  agents,
  sending,
  archived,
  onSubmit,
  submitVariant = "primary",
}: CopilotComposerProps) {
  const disabled = sending || archived;
  const canSend = !disabled && input.trim().length > 0;
  return (
    <form
      className="copilot-composer sticky bottom-0 z-10 mt-1 flex flex-col gap-1.5 rounded-[18px] bg-surface p-2.5 shadow-[var(--shadow-card)]"
      data-testid="copilot-composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSend) {
          onSubmit();
        }
      }}
    >
      <label className="sr-only" htmlFor="copilot-input">
        Сообщение
      </label>
      <Textarea
        id="copilot-input"
        data-testid="copilot-input"
        rows={2}
        maxLength={4000}
        value={input}
        disabled={archived}
        placeholder="Спросите Copilot…"
        onChange={(event) => onInputChange(event.target.value)}
        className="min-h-[52px] resize-none rounded-[14px] border-0 bg-transparent px-2 py-1.5 text-[13px] leading-5 text-fg shadow-none placeholder:text-fg-subtle focus-visible:border-0 focus-visible:ring-0 disabled:opacity-50"
      />

      <div className="flex min-w-0 items-center gap-2">
        <CopilotAgentSelect
          agents={agents}
          value={agentKey}
          onChange={onAgentChange}
          disabled={disabled}
        />
        <span
          className="sr-only"
          data-testid="copilot-input-count"
          title={`${input.length} / 4000`}
        >
          {input.length} / 4000
        </span>
        <Button
          type="submit"
          variant={submitVariant === "primary" ? "primary" : "secondary"}
          size="sm"
          className="copilot-send !h-8 !px-3 !text-[13px]"
          data-variant={submitVariant}
          data-testid="copilot-send"
          disabled={!canSend}
        >
          {sending ? "Отправка…" : "Отправить"}
        </Button>
      </div>

      {archived && (
        <p
          className="m-0 text-[12px] text-fg-muted"
          data-testid="copilot-archived-hint"
        >
          Сессия в архиве — отправка недоступна. Создайте новый диалог.
        </p>
      )}

      <div className="sr-only" data-testid="copilot-composer-hint">
        <ul className="copilot-capability-chips" aria-label="Возможности Copilot">
          <li>relevance</li>
          <li>поля</li>
          <li>AQL</li>
          <li>гипотеза</li>
          <li>статус run</li>
        </ul>
      </div>
    </form>
  );
}
