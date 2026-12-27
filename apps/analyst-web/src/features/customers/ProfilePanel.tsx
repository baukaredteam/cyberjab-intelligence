import { CopyValue } from "../../components/CopyValue";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import type { ProfileResponse, RevisionDetailOut } from "../../api/client";
import { APPROVAL_LABELS, displayValue, unknownKeys } from "./profileFormat";
import { ApprovalBar } from "./ApprovalBar";

export type PanelStatus = "pending" | "error" | "success";

export type ProfilePanelProps = {
  readonly status: PanelStatus;
  readonly error?: unknown;
  readonly profile?: ProfileResponse | undefined;
  readonly canApprove: boolean;
  readonly canEdit?: boolean;
  readonly currentUserEmail?: string | undefined;
  readonly approving: boolean;
  readonly approveError?: unknown;
  readonly onApprove?: ((revisionId: string, rationale: string) => void) | undefined;
  readonly onOpenImport?: (() => void) | undefined;
  readonly onOpenEditor?: (() => void) | undefined;
};

const KNOWN_FIELDS: readonly { readonly key: string; readonly label: string }[] = [
  { key: "company", label: "Организация" },
  { key: "schema", label: "Схема" },
  { key: "sector", label: "Отрасль" },
  { key: "geo", label: "География" },
  { key: "platforms", label: "Платформы" },
  { key: "technologies", label: "Технологии / вендоры" },
  { key: "website", label: "Сайт" },
  { key: "siem", label: "SIEM" },
  { key: "updated", label: "Обновлено" },
];

function statusLabel(revision: RevisionDetailOut): string {
  if (revision.approval?.active) {
    return APPROVAL_LABELS.active;
  }
  if (revision.approval) {
    return APPROVAL_LABELS.inactive;
  }
  return APPROVAL_LABELS.pending;
}

function EditorControls({
  canEdit,
  onOpenImport,
  onOpenEditor,
}: {
  readonly canEdit: boolean;
  readonly onOpenImport?: (() => void) | undefined;
  readonly onOpenEditor?: (() => void) | undefined;
}) {
  if (!canEdit) {
    return null;
  }
  return (
    <div className="row">
      {onOpenImport ? (
        <button type="button" onClick={onOpenImport}>
          Импорт YAML
        </button>
      ) : null}
      {onOpenEditor ? (
        <button type="button" className="secondary" onClick={onOpenEditor}>
          Редактировать форму
        </button>
      ) : null}
    </div>
  );
}

export function ProfilePanel({
  status,
  error,
  profile,
  canApprove,
  canEdit = false,
  currentUserEmail,
  approving,
  approveError,
  onApprove,
  onOpenImport,
  onOpenEditor,
}: ProfilePanelProps) {
  if (status === "pending") {
    return <LoadingState label="Загрузка профиля…" />;
  }
  if (status === "error") {
    return <ErrorBanner error={error} />;
  }
  const current = profile?.current_revision ?? null;
  if (!current) {
    return (
      <div className="panel" data-testid="profile-panel">
        <EmptyState
          title="Профиль ещё не загружен"
          hint="Для этой организации нет ни одной ревизии профиля."
        />
        <EditorControls
          canEdit={canEdit}
          onOpenImport={onOpenImport}
          onOpenEditor={onOpenEditor}
        />
      </div>
    );
  }

  const content = current.content;
  const unknown = unknownKeys(content);
  const isAuthor =
    current.actor_email !== null &&
    currentUserEmail !== undefined &&
    currentUserEmail !== "" &&
    current.actor_email.toLowerCase() === currentUserEmail.toLowerCase();
  return (
    <div className="panel" data-testid="profile-panel">
      <div className="row spread">
        <div>
          <h3>Текущая ревизия №{current.revision_no}</h3>
          <small className="muted">
            {profile?.approved_revision
              ? `Одобренная ревизия №${profile.approved_revision.revision_no}`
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

      <dl className="profile-fields">
        {KNOWN_FIELDS.map((field) => (
          <div key={field.key} className="profile-field">
            <dt>{field.label}</dt>
            <dd>{displayValue(content[field.key])}</dd>
          </div>
        ))}
      </dl>

      {unknown.length > 0 ? (
        <section className="unknown-keys">
          <h3>Неизвестные ключи сохранены, не интерпретируются</h3>
          <ul>
            {unknown.map((key) => (
              <li key={key} className="mono">
                {key}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <TechnicalDetails summary="Технические детали">
        <CopyValue
          value={current.content_digest}
          label="digest ревизии профиля"
          display={`digest: ${current.content_digest.slice(0, 12)}…`}
        />
      </TechnicalDetails>

      <EditorControls
        canEdit={canEdit}
        onOpenImport={onOpenImport}
        onOpenEditor={onOpenEditor}
      />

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
