import { useState } from "react";

import { ErrorBanner } from "../../components/states";
import type { AgentProfileOut } from "./contracts";

export type ProfileDecision = "ACCEPT" | "REJECT";

export type AgentProfileDecideBarProps = {
  readonly profile: AgentProfileOut;
  readonly canDecide: boolean;
  /** The profile author, when the contract exposes it; null means unknown. */
  readonly authorId: string | null;
  readonly meId: string | null;
  readonly pending: boolean;
  readonly error?: unknown;
  readonly onDecide: (decision: ProfileDecision, rationale: string) => void;
};

/**
 * Rendered only for a REVIEWER who is not the author. The M15-07 contract does not expose the
 * profile author, so `authorId` is usually null here and the server stays the authority (403).
 */
export function AgentProfileDecideBar({
  profile,
  canDecide,
  authorId,
  meId,
  pending,
  error,
  onDecide,
}: AgentProfileDecideBarProps) {
  const [rationale, setRationale] = useState("");
  if (!canDecide || (authorId !== null && authorId === meId)) {
    return null;
  }
  const disabled = pending || rationale.trim() === "";
  return (
    <form
      className="multiagent-decide"
      data-testid={`multiagent-agent-decide-${profile.id}`}
      onSubmit={(event) => {
        event.preventDefault();
        if (!disabled) {
          onDecide("ACCEPT", rationale.trim());
        }
      }}
    >
      <label className="field" htmlFor={`multiagent-rationale-${profile.id}`}>
        Обоснование решения
        <textarea
          id={`multiagent-rationale-${profile.id}`}
          data-testid={`multiagent-decide-rationale-${profile.id}`}
          value={rationale}
          onChange={(event) => setRationale(event.target.value)}
        />
      </label>
      <div className="row spread">
        <small className="muted">Автор профиля не может одобрить его сам.</small>
        <div className="row multiagent-decide__actions">
          <button
            type="button"
            className="secondary"
            data-testid={`multiagent-agent-reject-${profile.id}`}
            disabled={disabled}
            onClick={() => {
              if (!disabled) {
                onDecide("REJECT", rationale.trim());
              }
            }}
          >
            Отклонить
          </button>
          <button
            type="submit"
            className="primary"
            data-testid={`multiagent-agent-accept-${profile.id}`}
            disabled={disabled}
          >
            Одобрить
          </button>
        </div>
      </div>
      {error ? <ErrorBanner error={error} /> : null}
    </form>
  );
}
