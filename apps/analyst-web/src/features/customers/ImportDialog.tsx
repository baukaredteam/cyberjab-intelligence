import type { ChangeEvent } from "react";

import type { ImportPreview, RevisionDetailOut } from "../../api/client";
import { APPROVAL_LABELS, displayValue } from "./profileFormat";

export type ImportMode = "yaml" | "form";

export type ProfileFormValues = {
  readonly company: string;
  readonly sector: string;
  readonly siem: string;
  readonly updated: string;
  readonly geo: string;
  readonly platforms: string;
  readonly technologies: string;
  readonly website: string;
};

export const EMPTY_FORM_VALUES: ProfileFormValues = {
  company: "",
  sector: "",
  siem: "",
  updated: "",
  geo: "",
  platforms: "",
  technologies: "",
  website: "",
};

function asText(value: unknown): string {
  if (value === undefined || value === null) {
    return "";
  }
  return Array.isArray(value) ? value.map((item) => String(item)).join(", ") : String(value);
}

export function formValuesFromContent(content: Record<string, unknown> | undefined): ProfileFormValues {
  const source = content ?? {};
  return {
    company: asText(source.company),
    sector: asText(source.sector),
    siem: asText(source.siem),
    updated: asText(source.updated),
    geo: asText(source.geo),
    platforms: asText(source.platforms),
    technologies: asText(source.technologies),
    website: asText(source.website),
  };
}

function splitList(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item !== "");
}

/**
 * The form is the second projection of the same revision: unknown keys from
 * the base content are carried through untouched.
 */
export function contentFromFormValues(
  base: Record<string, unknown> | undefined,
  values: ProfileFormValues,
): Record<string, unknown> {
  const content: Record<string, unknown> = { ...(base ?? {}) };
  content.company = values.company.trim();
  content.sector = values.sector.trim() || null;
  content.siem = values.siem.trim() || null;
  content.updated = values.updated.trim() || null;
  content.geo = splitList(values.geo);
  content.platforms = splitList(values.platforms);
  content.technologies = splitList(values.technologies);
  content.website = values.website.trim() || null;
  if (content.schema === undefined || content.schema === null) {
    content.schema = "organization-context/v1";
  }
  return content;
}

/** JSON is a subset of YAML 1.2, so the draft keeps every key verbatim. */
export function draftYaml(content: Record<string, unknown> | undefined, company: string): string {
  const base: Record<string, unknown> =
    content && Object.keys(content).length > 0
      ? content
      : { schema: "organization-context/v1", company };
  return JSON.stringify({ profile: base }, null, 2);
}

export type ImportDialogProps = {
  readonly mode: ImportMode;
  readonly yaml: string;
  readonly values: ProfileFormValues;
  readonly currentRevision?: RevisionDetailOut | null | undefined;
  readonly preview?: ImportPreview | null | undefined;
  readonly previewing: boolean;
  readonly previewError?: unknown;
  readonly committing: boolean;
  readonly commitError?: unknown;
  readonly onModeChange?: ((mode: ImportMode) => void) | undefined;
  readonly onYamlChange?: ((value: string) => void) | undefined;
  readonly onFormChange?:
    | ((field: keyof ProfileFormValues, value: string) => void)
    | undefined;
  readonly onPreview?: (() => void) | undefined;
  readonly onCommit?: (() => void) | undefined;
  readonly onCancel?: (() => void) | undefined;
};

const OP_LABELS: Record<string, string> = {
  added: "добавлено",
  removed: "удалено",
  changed: "изменено",
};

const FORM_FIELDS: readonly {
  readonly key: keyof ProfileFormValues;
  readonly label: string;
  readonly hint?: string;
}[] = [
  { key: "company", label: "Организация" },
  { key: "sector", label: "Отрасль" },
  { key: "siem", label: "SIEM" },
  { key: "updated", label: "Обновлено" },
  { key: "geo", label: "География", hint: "через запятую" },
  { key: "platforms", label: "Платформы", hint: "через запятую" },
  { key: "technologies", label: "Технологии / вендоры", hint: "через запятую" },
  { key: "website", label: "Сайт", hint: "https://…" },
];

function commitLabel(mode: ImportMode): string {
  return mode === "yaml" ? "Подтвердить импорт" : "Сохранить ревизию";
}

export function ImportDialog({
  mode,
  yaml,
  values,
  currentRevision,
  preview,
  previewing,
  previewError,
  committing,
  commitError,
  onModeChange,
  onYamlChange,
  onFormChange,
  onPreview,
  onCommit,
  onCancel,
}: ImportDialogProps) {
  const approved = currentRevision?.approval?.active ? currentRevision : null;
  const accepted = preview?.accepted === true;
  const commitDisabled = !accepted || committing || onCommit === undefined;

  const handleFormInput =
    (field: keyof ProfileFormValues) => (event: ChangeEvent<HTMLInputElement>) => {
      onFormChange?.(field, event.target.value);
    };

  return (
    <section className="panel" data-testid="import-dialog" aria-label="Импорт профиля">
      <div className="row spread">
        <div>
          <h3>{mode === "yaml" ? "Импорт YAML" : "Редактор формы"}</h3>
          <small className="muted">
            Preview не записывает в базу: ревизия появляется только после подтверждения.
          </small>
        </div>
        <div className="row">
          <button
            type="button"
            className={mode === "yaml" ? "tab tab--active" : "tab"}
            aria-pressed={mode === "yaml"}
            onClick={() => onModeChange?.("yaml")}
          >
            YAML
          </button>
          <button
            type="button"
            className={mode === "form" ? "tab tab--active" : "tab"}
            aria-pressed={mode === "form"}
            onClick={() => onModeChange?.("form")}
          >
            Форма
          </button>
        </div>
      </div>

      <div className="row spread import-projection">
        <div>
          <small className="muted">Текущая одобренная</small>
          <p className="mono" data-testid="current-approved">
            {approved
              ? `ревизия №${approved.revision_no} · ${approved.content_digest.slice(0, 12)}…`
              : "нет одобренной ревизии"}
          </p>
        </div>
        <div>
          <small className="muted">Предложенная</small>
          <p className="mono" data-testid="proposed-revision">
            {preview
              ? `${preview.diff.to_digest.slice(0, 12)}… · ${preview.diff.entries.length} изменений`
              : "черновик не проверен"}
          </p>
        </div>
      </div>

      {mode === "yaml" ? (
        <label className="import-field">
          <span>YAML профиля (organization-context/v1)</span>
          <textarea
            className="mono"
            rows={14}
            value={yaml}
            onChange={(event) => onYamlChange?.(event.target.value)}
          />
        </label>
      ) : (
        <div className="import-form">
          {FORM_FIELDS.map((field) => (
            <label key={field.key} className="import-field">
              <span>
                {field.label}
                {field.hint ? <small className="muted"> — {field.hint}</small> : null}
              </span>
              <input
                type="text"
                value={values[field.key]}
                onChange={handleFormInput(field.key)}
              />
            </label>
          ))}
        </div>
      )}

      {previewError ? <p className="error">Не удалось проверить документ.</p> : null}

      <div className="row">
        <button type="button" onClick={onPreview} disabled={previewing}>
          {previewing ? "Проверка…" : "Проверить и показать diff"}
        </button>
      </div>

      {preview ? (
        <div className="import-review">
          <section aria-label="Проблемы проверки">
            <h4>Проблемы проверки</h4>
            {preview.issues.length === 0 ? (
              <p className="muted">Проблем не найдено.</p>
            ) : (
              <ul className="issues">
                {preview.issues.map((issue, index) => (
                  <li key={`${issue.code}-${index}`}>
                    <span className="mono">{issue.code}</span>{" "}
                    {issue.field ? `(${issue.field})` : ""} {issue.message}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="unknown-keys" aria-label="Неизвестные ключи">
            <h4>Неизвестные ключи сохранены, не интерпретируются</h4>
            {preview.diff.unknown_keys.length === 0 ? (
              <p className="muted">Неизвестных ключей нет.</p>
            ) : (
              <ul>
                {preview.diff.unknown_keys.map((key) => (
                  <li key={key} className="mono">
                    {key}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-label="Изменения профиля">
            <h4>Изменения</h4>
            {preview.diff.entries.length === 0 ? (
              <p className="muted">Содержимое совпадает с базовой ревизией.</p>
            ) : (
              <table className="diff">
                <thead>
                  <tr>
                    <th>Поле</th>
                    <th>Операция</th>
                    <th>Было</th>
                    <th>Стало</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.diff.entries.map((entry) => (
                    <tr key={entry.field}>
                      <td className="mono">{entry.field}</td>
                      <td>{OP_LABELS[entry.op] ?? entry.op}</td>
                      <td>{entry.before === null ? "—" : displayValue(entry.before)}</td>
                      <td>{entry.after === null ? "—" : displayValue(entry.after)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <p className="muted">
            Ревизия станет активной только после явного подтверждения; одобрение
            остаётся у REVIEWER.
          </p>
        </div>
      ) : (
        <p className="muted">
          Сначала выполните проверку: без preview подтверждение недоступно.
        </p>
      )}

      {commitError ? <p className="error">Изменение не сохранено.</p> : null}

      <div className="row">
        <button type="button" onClick={onCommit} disabled={commitDisabled}>
          {committing ? "Сохранение…" : commitLabel(mode)}
        </button>
        <button type="button" className="secondary" onClick={onCancel}>
          Отмена
        </button>
        {preview && !accepted ? (
          <span className="muted">
            {APPROVAL_LABELS.pending}: commit заблокирован до устранения проблем.
          </span>
        ) : null}
      </div>
    </section>
  );
}
