import { useEffect, useState } from "react";

import type {
  FieldCatalogEntryOut,
  InventoryAsset,
  InventoryContent,
  InventoryField,
  InventoryResponse,
  InventoryRevisionDetailOut,
} from "../../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";
import { ApprovalBar } from "./ApprovalBar";
import { APPROVAL_LABELS } from "./profileFormat";

export type PanelStatus = "pending" | "error" | "success";

type Provenance = InventoryAsset["status_code"];

const PROVENANCE_LABELS: Record<Provenance, string> = {
  declared: "Заявлено",
  source_sampled: "Выборка источника",
  verified: "Подтверждено SIEM",
};

const PROVENANCE_HINT =
  "declared — из слов клиента; source_sampled — выборка без подтверждения; " +
  "verified — только с подтверждением SIEM и временем валидации.";

export type InventoryPanelProps = {
  readonly status: PanelStatus;
  readonly error?: unknown;
  readonly inventory?: InventoryResponse | undefined;
  readonly canApprove: boolean;
  readonly canEdit: boolean;
  readonly currentUserEmail?: string | undefined;
  readonly approving: boolean;
  readonly approveError?: unknown;
  readonly committing?: boolean;
  readonly commitError?: unknown;
  readonly onApprove?: ((revisionId: string, rationale: string) => void) | undefined;
  readonly onCommit?: ((content: InventoryContent) => void) | undefined;
};

const EMPTY_ASSET: InventoryAsset = {
  name: "",
  scope: "",
  source: "",
  status_code: "declared",
};

const EMPTY_FIELD: InventoryField = {
  name: "",
  scope: "",
  source: "",
  status_code: "declared",
  gap_reason: null,
  last_validated_at: null,
};

function statusLabel(revision: InventoryRevisionDetailOut): string {
  if (revision.approval?.active) {
    return APPROVAL_LABELS.active;
  }
  if (revision.approval) {
    return APPROVAL_LABELS.inactive;
  }
  return APPROVAL_LABELS.pending;
}

function isAsset(value: unknown): value is InventoryAsset {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const record = value as Record<string, unknown>;
  return (
    typeof record.name === "string" &&
    typeof record.scope === "string" &&
    typeof record.source === "string" &&
    (record.status_code === "declared" ||
      record.status_code === "source_sampled" ||
      record.status_code === "verified")
  );
}

function isField(value: unknown): value is InventoryField {
  return isAsset(value);
}

function contentOf(revision: InventoryRevisionDetailOut | null): InventoryContent {
  const raw = revision?.content ?? {};
  const siem = Array.isArray(raw["siem"]) ? raw["siem"].filter(isAsset) : [];
  const logSources = Array.isArray(raw["log_sources"])
    ? raw["log_sources"].filter(isAsset)
    : [];
  const fields = Array.isArray(raw["fields"]) ? raw["fields"].filter(isField) : [];
  return { siem, log_sources: logSources, fields };
}

function ProvenanceBadge({ status }: { readonly status: Provenance }) {
  return (
    <span className={status === "verified" ? "pill pill--match" : "pill pill--unknown"} data-status={status}>
      {PROVENANCE_LABELS[status]}
    </span>
  );
}

function formatStamp(value: string | null | undefined): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("ru-RU", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(date);
}

function AssetsTable({
  title,
  assets,
}: {
  readonly title: string;
  readonly assets: readonly InventoryAsset[];
}) {
  return (
    <section>
      <h4>{title}</h4>
      {assets.length === 0 ? (
        <p className="muted">Нет записей.</p>
      ) : (
        <table className="pir-table">
          <thead>
            <tr>
              <th scope="col">Имя</th>
              <th scope="col">Scope</th>
              <th scope="col">Источник</th>
              <th scope="col">Provenance</th>
            </tr>
          </thead>
          <tbody>
            {assets.map((asset) => (
              <tr key={`${asset.scope}:${asset.name}`}>
                <td className="mono">{asset.name}</td>
                <td className="mono">{asset.scope}</td>
                <td>{asset.source}</td>
                <td>
                  <ProvenanceBadge status={asset.status_code} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function FieldsTable({ fields }: { readonly fields: readonly FieldCatalogEntryOut[] }) {
  if (fields.length === 0) {
    return <p className="muted">В этой ревизии нет полей.</p>;
  }
  return (
    <table className="pir-table">
      <thead>
        <tr>
          <th scope="col">Поле</th>
          <th scope="col">Scope</th>
          <th scope="col">Источник</th>
          <th scope="col">Provenance</th>
          <th scope="col">Пробел</th>
          <th scope="col">Валидация</th>
        </tr>
      </thead>
      <tbody>
        {fields.map((field) => (
          <tr key={field.id}>
            <td className="mono">{field.name}</td>
            <td className="mono">{field.scope}</td>
            <td>{field.source}</td>
            <td>
              <ProvenanceBadge status={field.status_code} />
            </td>
            <td>{field.gap_reason ?? "—"}</td>
            <td>{formatStamp(field.last_validated_at)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function StatusSelect({
  value,
  disabled,
  label,
  onChange,
}: {
  readonly value: Provenance;
  readonly disabled: boolean;
  readonly label: string;
  readonly onChange: (value: Provenance) => void;
}) {
  return (
    <label className="field">
      Provenance
      <select
        value={value}
        disabled={disabled}
        aria-label={label}
        onChange={(event) => onChange(event.target.value as Provenance)}
      >
        <option value="declared">{PROVENANCE_LABELS.declared}</option>
        <option value="source_sampled">{PROVENANCE_LABELS.source_sampled}</option>
        <option value="verified">{PROVENANCE_LABELS.verified}</option>
      </select>
    </label>
  );
}

function AssetEditor({
  title,
  assets,
  disabled,
  onChange,
}: {
  readonly title: string;
  readonly assets: readonly InventoryAsset[];
  readonly disabled: boolean;
  readonly onChange: (assets: InventoryAsset[]) => void;
}) {
  const replace = (index: number, patch: Partial<InventoryAsset>) => {
    onChange(
      assets.map((asset, position) =>
        position === index ? { ...asset, ...patch } : asset,
      ),
    );
  };
  return (
    <section>
      <h4>{title}</h4>
      <div className="pir-editor">
        {assets.map((asset, index) => (
          <fieldset key={index} className="pir-editor__row">
            <legend>
              {title} {index + 1}
            </legend>
            <label className="field">
              Имя
              <input
                value={asset.name}
                disabled={disabled}
                aria-label={`${title} ${index + 1}: имя`}
                onChange={(event) => replace(index, { name: event.target.value })}
              />
            </label>
            <label className="field">
              Scope
              <input
                value={asset.scope}
                disabled={disabled}
                aria-label={`${title} ${index + 1}: scope`}
                onChange={(event) => replace(index, { scope: event.target.value })}
              />
            </label>
            <label className="field">
              Источник
              <input
                value={asset.source}
                disabled={disabled}
                aria-label={`${title} ${index + 1}: источник`}
                onChange={(event) => replace(index, { source: event.target.value })}
              />
            </label>
            <StatusSelect
              value={asset.status_code}
              disabled={disabled}
              label={`${title} ${index + 1}: provenance`}
              onChange={(status_code) => replace(index, { status_code })}
            />
            <button
              type="button"
              className="secondary"
              disabled={disabled}
              onClick={() => onChange(assets.filter((_, position) => position !== index))}
            >
              Удалить
            </button>
          </fieldset>
        ))}
        <button
          type="button"
          className="secondary"
          disabled={disabled}
          onClick={() => onChange([...assets, { ...EMPTY_ASSET }])}
        >
          Добавить: {title}
        </button>
      </div>
    </section>
  );
}

function FieldEditor({
  fields,
  disabled,
  onChange,
}: {
  readonly fields: readonly InventoryField[];
  readonly disabled: boolean;
  readonly onChange: (fields: InventoryField[]) => void;
}) {
  const replace = (index: number, patch: Partial<InventoryField>) => {
    onChange(
      fields.map((field, position) =>
        position === index ? { ...field, ...patch } : field,
      ),
    );
  };
  return (
    <section>
      <h4>Поля</h4>
      <p className="muted">{PROVENANCE_HINT}</p>
      <div className="pir-editor">
        {fields.map((field, index) => (
          <fieldset key={index} className="pir-editor__row">
            <legend>Поле {index + 1}</legend>
            <label className="field">
              Имя
              <input
                value={field.name}
                disabled={disabled}
                aria-label={`Поле ${index + 1}: имя`}
                onChange={(event) => replace(index, { name: event.target.value })}
              />
            </label>
            <label className="field">
              Scope
              <input
                value={field.scope}
                disabled={disabled}
                aria-label={`Поле ${index + 1}: scope`}
                onChange={(event) => replace(index, { scope: event.target.value })}
              />
            </label>
            <label className="field">
              Источник
              <input
                value={field.source}
                disabled={disabled}
                aria-label={`Поле ${index + 1}: источник`}
                onChange={(event) => replace(index, { source: event.target.value })}
              />
            </label>
            <StatusSelect
              value={field.status_code}
              disabled={disabled}
              label={`Поле ${index + 1}: provenance`}
              onChange={(status_code) => replace(index, { status_code })}
            />
            <label className="field">
              Пробел
              <input
                value={field.gap_reason ?? ""}
                disabled={disabled}
                aria-label={`Поле ${index + 1}: пробел`}
                onChange={(event) =>
                  replace(index, { gap_reason: event.target.value || null })
                }
              />
            </label>
            <label className="field">
              Валидация (ISO, с зоной)
              <input
                value={field.last_validated_at ?? ""}
                disabled={disabled}
                placeholder="2026-12-06T10:00:00+00:00"
                aria-label={`Поле ${index + 1}: валидация`}
                onChange={(event) =>
                  replace(index, { last_validated_at: event.target.value || null })
                }
              />
            </label>
            <button
              type="button"
              className="secondary"
              disabled={disabled}
              onClick={() => onChange(fields.filter((_, position) => position !== index))}
            >
              Удалить поле
            </button>
          </fieldset>
        ))}
        <button
          type="button"
          className="secondary"
          disabled={disabled}
          onClick={() => onChange([...fields, { ...EMPTY_FIELD }])}
        >
          Добавить поле
        </button>
      </div>
    </section>
  );
}

function InventoryEditorForm({
  content,
  disabled,
  error,
  onChange,
  onSubmit,
  onCancel,
}: {
  readonly content: InventoryContent;
  readonly disabled: boolean;
  readonly error?: unknown;
  readonly onChange: (content: InventoryContent) => void;
  readonly onSubmit: () => void;
  readonly onCancel: () => void;
}) {
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <AssetEditor
        title="SIEM"
        assets={content.siem}
        disabled={disabled}
        onChange={(siem) => onChange({ ...content, siem })}
      />
      <AssetEditor
        title="Источники логов"
        assets={content.log_sources}
        disabled={disabled}
        onChange={(log_sources) => onChange({ ...content, log_sources })}
      />
      <FieldEditor
        fields={content.fields}
        disabled={disabled}
        onChange={(fields) => onChange({ ...content, fields })}
      />
      <div className="row">
        <button type="submit" className="primary" disabled={disabled}>
          Сохранить инвентарь
        </button>
        <button type="button" className="secondary" disabled={disabled} onClick={onCancel}>
          Отмена
        </button>
      </div>
      {error ? <ErrorBanner error={error} /> : null}
    </form>
  );
}

export function InventoryPanel({
  status,
  error,
  inventory,
  canApprove,
  canEdit,
  currentUserEmail,
  approving,
  approveError,
  committing = false,
  commitError,
  onApprove,
  onCommit,
}: InventoryPanelProps) {
  const current = inventory?.current_revision ?? null;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<InventoryContent>(() => contentOf(current));

  useEffect(() => {
    setEditing(false);
  }, [current?.id]);

  if (status === "pending") {
    return <LoadingState label="Загрузка инвентаря…" />;
  }
  if (status === "error") {
    return <ErrorBanner error={error} />;
  }

  const canWrite = canEdit && onCommit !== undefined;
  const openEditor = () => {
    setDraft(contentOf(current));
    setEditing(true);
  };

  if (!current) {
    return (
      <div className="panel" data-testid="inventory-panel">
        <EmptyState
          title="Инвентарь ещё не загружен"
          hint="Для этой организации нет ни одной ревизии инвентаря."
        />
        {canWrite && !editing ? (
          <button
            type="button"
            onClick={() => {
              setDraft({ siem: [], log_sources: [], fields: [] });
              setEditing(true);
            }}
          >
            Создать инвентарь
          </button>
        ) : null}
        {canWrite && editing ? (
          <InventoryEditorForm
            content={draft}
            disabled={committing}
            error={commitError}
            onChange={setDraft}
            onSubmit={() => onCommit?.(draft)}
            onCancel={() => setEditing(false)}
          />
        ) : null}
      </div>
    );
  }

  const content = contentOf(current);
  const isAuthor =
    current.actor_email !== null &&
    currentUserEmail !== undefined &&
    currentUserEmail !== "" &&
    current.actor_email.toLowerCase() === currentUserEmail.toLowerCase();

  return (
    <div className="panel" data-testid="inventory-panel">
      <div className="row spread">
        <div>
          <h3>Инвентарь · ревизия №{current.revision_no}</h3>
          <small className="muted">
            {inventory?.approved_revision
              ? `Одобренная ревизия №${inventory.approved_revision.revision_no}`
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

      <AssetsTable title="SIEM" assets={content.siem} />
      <AssetsTable title="Источники логов" assets={content.log_sources} />
      <section>
        <h4>Поля</h4>
        <p className="muted">{PROVENANCE_HINT}</p>
        <FieldsTable fields={current.field_catalog} />
      </section>
      <p className="mono muted">digest: {current.content_digest}</p>

      {canWrite && !editing ? (
        <button type="button" className="secondary" onClick={openEditor}>
          Редактировать инвентарь
        </button>
      ) : null}

      {canWrite && editing ? (
        <InventoryEditorForm
          content={draft}
          disabled={committing}
          error={commitError}
          onChange={setDraft}
          onSubmit={() => onCommit?.(draft)}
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
