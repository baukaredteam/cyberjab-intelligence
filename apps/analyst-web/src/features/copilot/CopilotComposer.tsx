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
    <label className="field copilot-composer__agent">
      <span className="sr-only">Агент</span>
      <select
        data-testid="copilot-agent-select"
        aria-label="Агент"
        value={selected}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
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
      className="copilot-composer"
      data-testid="copilot-composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSend) {
          onSubmit();
        }
      }}
    >
      <label className="field copilot-composer__field" htmlFor="copilot-input">
        <span className="sr-only">Сообщение</span>
        <textarea
          id="copilot-input"
          data-testid="copilot-input"
          rows={2}
          maxLength={4000}
          value={input}
          disabled={archived}
          placeholder="Спросите Copilot…"
          onChange={(event) => onInputChange(event.target.value)}
        />
      </label>

      <div className="copilot-composer__row">
        <CopilotAgentSelect
          agents={agents}
          value={agentKey}
          onChange={onAgentChange}
          disabled={disabled}
        />
        <span
          className="copilot-composer__count mono muted sr-only"
          data-testid="copilot-input-count"
          title={`${input.length} / 4000`}
        >
          {input.length} / 4000
        </span>
        <button
          type="submit"
          className={`${submitVariant} copilot-send`}
          data-testid="copilot-send"
          disabled={!canSend}
        >
          {sending ? "Отправка…" : "Отправить"}
        </button>
      </div>

      {archived && (
        <p className="copilot-archived-hint" data-testid="copilot-archived-hint">
          Сессия в архиве — отправка недоступна. Создайте новый диалог.
        </p>
      )}

      <div className="copilot-composer-hint sr-only" data-testid="copilot-composer-hint">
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
