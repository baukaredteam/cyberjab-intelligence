import type { ReactNode } from "react";

import { ApprovalRequest, type ApprovalStatus } from "../../components/uistacks/approval-request";
import { Badge } from "../../components/uistacks/badge";
import { StatusIcon } from "../../components/uistacks/status-icon";
import { Textarea } from "../../components/ui/textarea";
import { huntStatus } from "../../components/status";
import type { HuntHypothesisCard } from "./api";
import { CONFIDENCE_LABELS } from "./labels";

export type CustomerOption = {
  readonly id: string;
  readonly name: string;
};

export type HuntReviewDetailProps = {
  readonly card: HuntHypothesisCard;
  readonly note: string;
  readonly onNoteChange: (value: string) => void;
  readonly linkedCustomerId: string;
  readonly customers: readonly CustomerOption[];
  readonly onLinkedCustomerChange: (value: string) => void;
  readonly assetName: string;
  readonly onAssetNameChange: (value: string) => void;
  readonly assetScope: string;
  readonly onAssetScopeChange: (value: string) => void;
  readonly canDecide: boolean;
  readonly busy: boolean;
  readonly onDecide: (decision: "ACCEPT" | "REJECT") => void;
  readonly showRequestChanges?: boolean | undefined;
  readonly onRequestChanges?: (() => void) | undefined;
  readonly decisionStatus?: ApprovalStatus | undefined;
  readonly assessmentSlot?: ReactNode | undefined;
  readonly v1AssessmentNote?: boolean | undefined;
  readonly assessmentFallbackNote?: string | undefined;
};

const fieldClass =
  "h-9 w-full rounded-[12px] border border-[var(--line-strong)] bg-bg px-2.5 text-[13px] text-fg outline-none focus-visible:border-[var(--select)] focus-visible:ring-2 focus-visible:ring-[var(--accent-soft)]";

/**
 * H1 decision panel: installed UI Stacks ApprovalRequest (MIT, locally extended)
 * plus a visible shadcn Textarea for the reviewer note. The note is required for
 * REQUEST_CHANGES, so Rework stays disabled while the note is empty.
 */
export function HuntReviewDetail({
  card,
  note,
  onNoteChange,
  linkedCustomerId,
  customers,
  onLinkedCustomerChange,
  assetName,
  onAssetNameChange,
  assetScope,
  onAssetScopeChange,
  canDecide,
  busy,
  onDecide,
  showRequestChanges = false,
  onRequestChanges,
  decisionStatus,
  assessmentSlot,
  v1AssessmentNote = false,
  assessmentFallbackNote,
}: HuntReviewDetailProps) {
  const disabled = !canDecide || busy;
  const statusSpec = huntStatus(card.status);
  const confidence = CONFIDENCE_LABELS[card.admiralty.confidence];
  const quote = card.evidence[0]?.quote ?? "—";
  const reworkDisabled = disabled || note.trim() === "";

  return (
    <div className="w-full min-w-0" data-testid="hunt-review-detail">
      <ApprovalRequest
        allowAlways={false}
        risk="low"
        riskLabelLow="Низкий риск"
        overline="H1 · Гипотеза на ревью"
        title={card.statement}
        description={`${card.techniqueId} · ${card.logSourceType} · уверенность ${confidence} · цитат: ${card.evidence.length}`}
        details={[
          { label: "Техника", value: card.techniqueId, mono: true },
          { label: "Лог-источник", value: card.logSourceType },
          { label: "Уверенность", value: `${confidence} (${card.admiralty.confidence})` },
          { label: "Цитата", value: quote },
        ]}
        approveLabel={busy ? "Сохранение…" : "Принять"}
        denyLabel="Отклонить"
        reworkLabel="На доработку"
        reworkDisabled={reworkDisabled}
        busy={busy}
        disabled={!canDecide}
        {...(decisionStatus ? { status: decisionStatus } : {})}
        onApprove={() => onDecide("ACCEPT")}
        onDeny={() => onDecide("REJECT")}
        {...(showRequestChanges && onRequestChanges ? { onRework: onRequestChanges } : {})}
        resultLabels={{ approved: "Принято", denied: "Отклонено", rework: "На доработке" }}
        testIds={{
          approve: "hunt-review-accept",
          deny: "hunt-review-reject",
          rework: "hunt-review-request-changes",
        }}
        className="max-w-none"
      >
        {assessmentSlot ? (
          <div className="m14-assessment-slot" data-testid="m14-assessment-slot">
            {assessmentSlot}
          </div>
        ) : null}
        {v1AssessmentNote || assessmentFallbackNote ? (
          <p className="m14-v1-note" data-testid="m14-v1-note">
            {assessmentFallbackNote ?? "Карточка v1 · оценка недоступна"}
          </p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone="neutral" variant="soft" size="md" data-testid="hunt-review-status">
            {statusSpec.label}
          </Badge>
          <StatusIcon status="in-review" size={16} label={statusSpec.label} />
          <span className="text-[12px] text-fg-subtle">статус гипотезы</span>
        </div>

        <label
          className="mt-1.5 block text-[13px] font-medium text-fg"
          htmlFor="hunt-review-note"
        >
          Заметка ревьюера
        </label>
        <Textarea
          id="hunt-review-note"
          data-testid="hunt-review-note"
          value={note}
          maxLength={4000}
          rows={2}
          placeholder="Что проверено и почему решение такое"
          onChange={(event) => onNoteChange(event.target.value)}
          className="mt-1 min-h-[64px] rounded-[14px] border-[var(--line-strong)] bg-bg px-3 py-2 text-[13px] leading-5 text-fg placeholder:text-fg-subtle focus-visible:border-[var(--select)] focus-visible:ring-[var(--accent-soft)]"
        />
        <p className="mt-1 text-[12px] text-fg-muted">
          {showRequestChanges
            ? "Для «На доработку» заметка обязательна: пустая заметка оставляет кнопку неактивной."
            : "Заметка и решение записываются в аудит."}
        </p>

        <details
          className="mt-2 rounded-[14px] border border-[var(--line)] bg-bg px-3 py-1.5"
          data-testid="hunt-review-note-details"
        >
          <summary className="cursor-pointer select-none text-[13px] font-medium text-fg-muted">
            Привязка к клиенту и активу
          </summary>
          <div className="mt-2.5 grid gap-2.5 sm:grid-cols-2">
            <label
              className="flex flex-col gap-1 text-[12px] font-medium text-fg-muted sm:col-span-2"
              htmlFor="hunt-review-linked-customer"
            >
              Привязка к клиенту
              <select
                id="hunt-review-linked-customer"
                data-testid="hunt-review-linked-customer"
                className={fieldClass}
                value={linkedCustomerId}
                onChange={(event) => onLinkedCustomerChange(event.target.value)}
              >
                <option value="">Без привязки</option>
                {customers.map((customer) => (
                  <option key={customer.id} value={customer.id}>
                    {customer.name}
                  </option>
                ))}
              </select>
            </label>
            <label
              className="flex flex-col gap-1 text-[12px] font-medium text-fg-muted"
              htmlFor="hunt-review-asset-name"
            >
              Актив (имя)
              <input
                id="hunt-review-asset-name"
                data-testid="hunt-review-asset-name"
                type="text"
                className={fieldClass}
                value={assetName}
                maxLength={200}
                placeholder="например, dc-01"
                onChange={(event) => onAssetNameChange(event.target.value)}
              />
            </label>
            <label
              className="flex flex-col gap-1 text-[12px] font-medium text-fg-muted"
              htmlFor="hunt-review-asset-scope"
            >
              Актив (область)
              <input
                id="hunt-review-asset-scope"
                data-testid="hunt-review-asset-scope"
                type="text"
                className={fieldClass}
                value={assetScope}
                maxLength={300}
                placeholder="например, corp.example"
                onChange={(event) => onAssetScopeChange(event.target.value)}
              />
            </label>
            <p className="m-0 text-[12px] text-fg-muted sm:col-span-2">
              Проверено цитат: {card.evidence.length} · уверенность {confidence} (
              {card.admiralty.confidence})
            </p>
          </div>
        </details>

        {!canDecide ? (
          <p
            className="mt-2.5 text-[13px] text-fg-muted"
            data-testid="hunt-review-role-hint"
          >
            Только роль REVIEWER принимает решение. Автор гипотезы не может ревьюировать свою
            карточку.
          </p>
        ) : null}
      </ApprovalRequest>
    </div>
  );
}
