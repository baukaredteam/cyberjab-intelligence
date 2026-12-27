import { useEffect, useState } from "react";

import type { PirResponse, PirRequirement, RevisionDetailOut } from "../../api/client";
import { CopyValue } from "../../components/CopyValue";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { ApprovalBar } from "./ApprovalBar";
import { APPROVAL_LABELS } from "./profileFormat";

export type PanelStatus = "pending" | "error" | "success";

export type PirPanelProps = {
  readonly status: PanelStatus;
  readonly error?: unknown;
  readonly pir?: PirResponse | undefined;
  readonly canApprove: boolean;
  readonly canEdit: boolean;
  readonly currentUserEmail?: string | undefined;
  readonly approving: boolean;
  readonly approveError?: unknown;
  readonly committing?: boolean;
  readonly commitError?: unknown;
  readonly onApprove?: ((revisionId: string, rationale: string) => void) | undefined;
  readonly onCommit?: ((requirements: readonly PirRequirement[]) => void) | undefined;
};

const EMPTY_REQUIREMENT: PirRequirement = {
  key: "",
  question: "",
  priority: "P1",
  status: "OPEN",
};

function statusLabel(revision: RevisionDetailOut): string {
  if (revision.approval?.active) {
    return APPROVAL_LABELS.active;
  }
  if (revision.approval) {
    return APPROVAL_LABELS.inactive;
  }
  return APPROVAL_LABELS.pending;
}

function isRequirement(value: unknown): value is PirRequirement {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as Record<string, unknown>;
  return (
    typeof record.key === "string" &&
    typeof record.question === "string" &&
    typeof record.priority === "string" &&
    typeof record.status === "string"
  );
}

function requirementsOf(revision: RevisionDetailOut | null): PirRequirement[] {
  const raw = revision?.content["requirements"];
  return Array.isArray(raw) ? raw.filter(isRequirement) : [];
}

function RequirementsTable({ requirements }: { readonly requirements: readonly PirRequirement[] }) {
  if (requirements.length === 0) {
    return <p className="muted">В этой ревизии нет требований.</p>;
  }
  return (
    <table className="pir-table">
      <thead>
        <tr>
          <th scope="col">Ключ</th>
          <th scope="col">Вопрос</th>
          <th scope="col">Приоритет</th>
          <th scope="col">Статус</th>
        </tr>
      </thead>
      <tbody>
        {requirements.map((requirement) => (
          <tr key={requirement.key}>
            <td className="mono">{requirement.key}</td>
            <td>{requirement.question}</td>
            <td>{requirement.priority}</td>
            <td>{requirement.status}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RequirementEditor({
  requirements,
  disabled,
  onChange,
}: {
  readonly requirements: readonly PirRequirement[];
  readonly disabled: boolean;
  readonly onChange: (requirements: PirRequirement[]) => void;
}) {
  const replace = (index: number, patch: Partial<PirRequirement>) => {
    onChange(
      requirements.map((requirement, position) =>
        position === index ? { ...requirement, ...patch } : requirement,
      ),
    );
  };
  return (
    <div className="pir-editor">
      {requirements.map((requirement, index) => (
        <fieldset key={index} className="pir-editor__row">
          <legend>Требование {index + 1}</legend>
          <label className="field">
            Ключ
            <input
              value={requirement.key}
              disabled={disabled}
              aria-label={`Ключ требования ${index + 1}`}
              onChange={(event) => replace(index, { key: event.target.value })}
            />
          </label>
          <label className="field">
            Вопрос
            <textarea
              value={requirement.question}
              disabled={disabled}
              aria-label={`Вопрос требования ${index + 1}`}
              onChange={(event) => replace(index, { question: event.target.value })}
            />
          </label>
          <label className="field">
            Приоритет
            <select
              value={requirement.priority}
              disabled={disabled}
              aria-label={`Приоритет требования ${index + 1}`}
              onChange={(event) =>
                replace(index, { priority: event.target.value as PirRequirement["priority"] })
              }
            >
              <option value="P0">P0</option>
              <option value="P1">P1</option>
              <option value="P2">P2</option>
              <option value="P3">P3</option>
            </select>
          </label>
          <label className="field">
            Статус
            <select
              value={requirement.status}
              disabled={disabled}
              aria-label={`Статус требования ${index + 1}`}
              onChange={(event) =>
                replace(index, { status: event.target.value as PirRequirement["status"] })
              }
            >
              <option value="OPEN">OPEN</option>
              <option value="ANSWERED">ANSWERED</option>
              <option value="RETIRED">RETIRED</option>
            </select>
          </label>
          <button
            type="button"
            className="secondary"
            disabled={disabled}
            onClick={() =>
              onChange(requirements.filter((_, position) => position !== index))
            }
          >
            Удалить требование
          </button>
        </fieldset>
      ))}
      <button
        type="button"
        className="secondary"
        disabled={disabled}
        onClick={() => onChange([...requirements, { ...EMPTY_REQUIREMENT }])}
      >
        Добавить требование
      </button>
    </div>
  );
}

function PirEditorForm({
  requirements,
  disabled,
  error,
  onSubmit,
  onChange,
  onCancel,
}: {
  readonly requirements: readonly PirRequirement[];
  readonly disabled: boolean;
  readonly error?: unknown;
  readonly onSubmit: () => void;
  readonly onChange: (requirements: PirRequirement[]) => void;
  readonly onCancel: () => void;
}) {
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <RequirementEditor
        requirements={requirements}
        disabled={disabled}
        onChange={onChange}
      />
      <div className="row">
        <button type="submit" className="primary" disabled={disabled}>
          Сохранить PIR
        </button>
        <button type="button" className="secondary" disabled={disabled} onClick={onCancel}>
          Отмена
        </button>
      </div>
      {error ? <ErrorBanner error={error} /> : null}
    </form>
  );
}

export function PirPanel({
  status,
  error,
  pir,
  canApprove,
  canEdit,
  currentUserEmail,
  approving,
  approveError,
  committing = false,
  commitError,
  onApprove,
  onCommit,
}: PirPanelProps) {
  const current = pir?.current_revision ?? null;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<PirRequirement[]>([]);

  useEffect(() => {
    setEditing(false);
  }, [current?.id]);

  if (status === "pending") {
    return <LoadingState label="Загрузка PIR…" />;
  }
  if (status === "error") {
    return <ErrorBanner error={error} />;
  }

  const openEditor = () => {
    setDraft(requirementsOf(current));
    setEditing(true);
  };
  const canWrite = canEdit && onCommit !== undefined;

  if (!current) {
    return (
      <div className="panel" data-testid="pir-panel">
        <EmptyState
          title="PIR ещё не загружен"
          hint="Для этой организации нет ни одной ревизии PIR."
        />
        {canWrite ? (
          <button
            type="button"
            onClick={() => {
              setDraft([{ ...EMPTY_REQUIREMENT }]);
              setEditing(true);
            }}
          >
            Создать PIR
          </button>
        ) : null}
        {canWrite && editing ? (
          <PirEditorForm
            requirements={draft}
            disabled={committing}
            error={commitError}
            onSubmit={() => onCommit?.(draft)}
            onChange={setDraft}
            onCancel={() => setEditing(false)}
          />
        ) : null}
      </div>
    );
  }

  const requirements = requirementsOf(current);
  const isAuthor =
    current.actor_email !== null &&
    currentUserEmail !== undefined &&
    currentUserEmail !== "" &&
    current.actor_email.toLowerCase() === currentUserEmail.toLowerCase();

  return (
    <div className="panel" data-testid="pir-panel">
      <div className="row spread">
        <div>
          <h3>PIR · ревизия №{current.revision_no}</h3>
          <small className="muted">
            {pir?.approved_revision
              ? `Одобренная ревизия №${pir.approved_revision.revision_no}`
              : "Одобренная ревизия отсутствует"}
          </small>
        </div>
        <span
          className={
            current.approval?.active ? "pill pill--match" : "pill pill--unknown"
          }
        >
          {statusLabel(current)}
        </span>
      </div>

      <RequirementsTable requirements={requirements} />
      <TechnicalDetails summary="Технические детали">
        <CopyValue
          value={current.content_digest}
          label="digest ревизии PIR"
          display={`digest: ${current.content_digest.slice(0, 12)}…`}
        />
      </TechnicalDetails>

      {canWrite && !editing ? (
        <button type="button" className="secondary" onClick={openEditor}>
          Редактировать PIR
        </button>
      ) : null}

      {canWrite && editing ? (
        <PirEditorForm
          requirements={draft}
          disabled={committing}
          error={commitError}
          onSubmit={() => onCommit?.(draft)}
          onChange={setDraft}
          onCancel={() => setEditing(false)}
        />
      ) : null}

      {canApprove && !isAuthor && !current.approval?.active && onApprove ? (
        <ApprovalBar
          revisionId={current.id}
          pending={approving}
          error={approveError}
          onApprove={onApprove}
        />
      ) : null}
    </div>
  );
}
