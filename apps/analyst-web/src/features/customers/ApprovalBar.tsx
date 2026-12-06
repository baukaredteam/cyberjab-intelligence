import { useState } from "react";

import { ErrorBanner } from "../../components/states";

export type ApprovalBarProps = {
  readonly revisionId: string;
  readonly pending: boolean;
  readonly error?: unknown;
  readonly onApprove: (revisionId: string, rationale: string) => void;
};

/** Shown only to reviewers; authors never see their own approval control. */
export function ApprovalBar({ revisionId, pending, error, onApprove }: ApprovalBarProps) {
  const [rationale, setRationale] = useState("");
  const disabled = pending || rationale.trim() === "";
  return (
    <form
      className="approval-bar"
      data-testid="approval-bar"
      onSubmit={(event) => {
        event.preventDefault();
        if (!disabled) {
          onApprove(revisionId, rationale.trim());
        }
      }}
    >
      <label className="field" htmlFor="approval-rationale">
        Обоснование одобрения
        <textarea
          id="approval-rationale"
          value={rationale}
          onChange={(event) => setRationale(event.target.value)}
        />
      </label>
      <div className="row spread">
        <small className="muted">Автор ревизии не может одобрить её сам.</small>
        <button type="submit" className="primary" disabled={disabled}>
          Одобрить ревизию
        </button>
      </div>
      {error ? <ErrorBanner error={error} /> : null}
    </form>
  );
}
