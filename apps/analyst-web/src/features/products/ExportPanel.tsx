import { useState } from "react";

import {
  formatApiFailure,
  type ErrorBody,
  type HarnessArtifactRefOut,
  type SourceRefOut,
} from "../../api/deliverables";

const API = "/api/analyst/v1";

type ExportFormat = "md" | "json";

export type ExportOut = {
  id: string;
  product_id: string;
  revision_id: string;
  content_digest: string;
  format: ExportFormat;
  actor_id: string;
  created_at: string;
  source_refs: (SourceRefOut | HarnessArtifactRefOut)[];
};

type Props = {
  productId: string;
  revisionId: string;
  devEmail?: string | undefined;
};

export type ExportState =
  | { status: "idle" }
  | { status: "exporting" }
  | { status: "done"; artifact: ExportOut }
  | { status: "error"; message: string };

export type ExportPanelViewProps = {
  readonly productId: string;
  readonly format: ExportFormat;
  readonly state: ExportState;
  readonly onFormatChange: (format: ExportFormat) => void;
  readonly onCreate: () => void;
};

function headers(devEmail?: string, json = false): Record<string, string> {
  const result: Record<string, string> = { Accept: "application/json" };
  if (json) result["Content-Type"] = "application/json";
  if (import.meta.env.DEV && devEmail) result["X-Dev-User"] = devEmail;
  return result;
}

const EXPORT_ERROR_LABELS: Record<string, string> = {
  PROVENANCE_MISMATCH: "Провенанс не подтверждён",
  NOT_APPROVED: "Экспорт не одобрен",
  STALE_REVISION: "Ревизия устарела",
  FORBIDDEN: "Экспорт доступен только второму человеку",
  NOT_FOUND: "Продукт, ревизия или экспорт не найдены",
};

function exportReason(status: number, body: ErrorBody | null): string | null {
  if (status === 403) return "FORBIDDEN";
  if (status === 404) return "NOT_FOUND";
  if (body?.message && EXPORT_ERROR_LABELS[body.message]) return body.message;
  if (body?.code && EXPORT_ERROR_LABELS[body.code]) return body.code;
  return null;
}

export function exportErrorMessage(status: number, body: ErrorBody | null): string {
  const reason = exportReason(status, body);
  if (!reason) return formatApiFailure(status, body, "Ошибка экспорта");
  const text = `${EXPORT_ERROR_LABELS[reason]} (${reason})`;
  return body?.correlation_id ? `${text} · ${body.correlation_id}` : text;
}

async function failure(response: Response): Promise<string> {
  const body = (await response.json().catch(() => null)) as ErrorBody | null;
  return exportErrorMessage(response.status, body);
}

export function ExportPanelView({
  productId,
  format,
  state,
  onFormatChange,
  onCreate,
}: ExportPanelViewProps) {
  return (
    <div className="export-panel" data-testid="export-panel">
      <label htmlFor={`export-format-${productId}`}>Формат экспорта</label>
      <select
        id={`export-format-${productId}`}
        data-testid="export-format"
        value={format}
        onChange={(event) => onFormatChange(event.target.value as ExportFormat)}
      >
        <option value="md">Markdown</option>
        <option value="json">JSON</option>
      </select>
      <button
        type="button"
        data-testid="export-create"
        disabled={state.status === "exporting"}
        onClick={onCreate}
      >
        {state.status === "exporting" ? "Экспорт…" : "Скачать экспорт"}
      </button>
      {state.status === "done" && (
        <small className="muted" data-testid="export-status">
          Экспорт {state.artifact.id}: {state.artifact.content_digest.slice(0, 12)}…
        </small>
      )}
      {state.status === "error" && (
        <small className="muted" data-testid="export-error" role="alert">
          {state.message}
        </small>
      )}
    </div>
  );
}

export function ExportPanel({ productId, revisionId, devEmail }: Props) {
  const [format, setFormat] = useState<ExportFormat>("md");
  const [state, setState] = useState<ExportState>({ status: "idle" });

  async function createAndDownload(): Promise<void> {
    setState({ status: "exporting" });
    try {
      const created = await fetch(`${API}/products/${productId}/exports`, {
        method: "POST",
        headers: headers(devEmail, true),
        body: JSON.stringify({
          revision_id: revisionId,
          expected_revision_id: revisionId,
          format,
        }),
      });
      if (!created.ok) {
        setState({ status: "error", message: await failure(created) });
        return;
      }
      const artifact = (await created.json()) as ExportOut;
      const download = await fetch(
        `${API}/products/${productId}/export?export_id=${encodeURIComponent(artifact.id)}`,
        { headers: headers(devEmail) },
      );
      if (!download.ok) {
        setState({ status: "error", message: await failure(download) });
        return;
      }
      const blob = await download.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `product-${productId}-rev-${revisionId.slice(0, 8)}.${format}`;
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
      setState({ status: "done", artifact });
    } catch (cause: unknown) {
      setState({
        status: "error",
        message: cause instanceof Error ? cause.message : "Ошибка экспорта",
      });
    }
  }

  return (
    <ExportPanelView
      productId={productId}
      format={format}
      state={state}
      onFormatChange={setFormat}
      onCreate={() => {
        void createAndDownload();
      }}
    />
  );
}
