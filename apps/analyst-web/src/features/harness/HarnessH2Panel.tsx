import { useState } from "react";

import { TechnicalDetails } from "../../components/TechnicalDetails";
import { ErrorBanner } from "../../components/states";
import type { H2DecisionOut, RunTimelineView, RunView } from "./api";
import type { HarnessQueryContext } from "./hooks";
import { useDecideHarnessH2 } from "./hooks";
import { HarnessOutcomeResult } from "./HarnessOutcomeResult";
import { latestArtifact, parseHuntOutcome } from "./mappers";

export function HarnessH2Panel({
  customerId,
  context,
  run,
  timeline,
  currentUserId,
  canReview,
  onDecided,
}: {
  readonly customerId: string;
  readonly context: HarnessQueryContext;
  readonly run: RunView;
  readonly timeline: RunTimelineView;
  readonly currentUserId: string | null;
  readonly canReview: boolean;
  readonly onDecided?: (out: H2DecisionOut) => void;
}) {
  const artifact = latestArtifact(timeline.artifacts, "HUNT_OUTCOME", "S6", "PROPOSED");
  const outcome = parseHuntOutcome(artifact);
  const [note, setNote] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const decide = useDecideHarnessH2(context);

  if (!artifact || !outcome) {
    return null;
  }
  const authorId = artifact.createdBy;
  const selfReview = authorId !== null && currentUserId !== null && authorId === currentUserId;
  const busy = decide.isPending;

  const submit = (decision: "ACCEPT" | "REJECT" | "REQUEST_CHANGES") => {
    setFormError(null);
    setNotice(null);
    decide.reset();
    if (!canReview) {
      setFormError("Только REVIEWER принимает решение H2.");
      return;
    }
    if (decision === "REQUEST_CHANGES" && note.trim() === "") {
      setFormError("REQUEST_CHANGES требует заметку ревьюера.");
      return;
    }
    decide.mutate(
      {
        customerId,
        runId: run.id,
        body: {
          artifactId: artifact.id,
          expectedArtifactDigest: artifact.digest,
          decision,
          ...(note.trim() === "" ? {} : { note: note.trim() }),
        },
      },
      {
        onSuccess: (out) => {
          setNotice(
            `H2 ${out.decision} · run ${out.run.currentStage} (${out.run.status}) · вердикт ${out.verdict}.`,
          );
          setNote("");
          onDecided?.(out);
        },
        onError: (cause) => {
          setFormError(cause.message);
        },
      },
    );
  };

  return (
    <article className="harness-panel" data-testid="harness-h2-panel" data-run-id={run.id}>
      <div className="harness-panel__head">
        <div>
          <p className="eyebrow">H2 · решение человека</p>
          <h3>Итоги охоты</h3>
        </div>
        <span className="secondary-chip">REVIEWER ≠ автор</span>
      </div>
      <TechnicalDetails summary="Автор, ревьюер и digest">
        <dl className="harness-review-meta">
          <div>
            <dt>Автор ввода</dt>
            <dd>
              <code data-testid="harness-h2-author">{authorId ?? "—"}</code>
            </dd>
          </div>
          <div>
            <dt>Текущий ревьюер</dt>
            <dd>
              <code data-testid="harness-h2-reviewer">{currentUserId ?? "—"}</code>
            </dd>
          </div>
          <div>
            <dt>Артефакт</dt>
            <dd>
              <code className="harness-wrap">{artifact.id}</code>
              <br />
              <code className="harness-wrap">{artifact.digest}</code>
            </dd>
          </div>
        </dl>
      </TechnicalDetails>
      {selfReview ? (
        <p className="harness-warning" data-testid="harness-h2-self-review-hint">
          Вы автор этого итога: self-review запрещён, сервер вернёт 403 — это будет
          показано как ошибка, не как успех.
        </p>
      ) : (
        <p className="muted">
          Решение принимает REVIEWER, не являющийся автором ввода. Self-review вернёт
          403 и покажется как ошибка.
        </p>
      )}

      <HarnessOutcomeResult outcome={outcome} />

      <div className="harness-review-form">
        <label className="field" htmlFor={`harness-h2-note-${run.id}`}>
          Заметка H2 (обязательна для REQUEST_CHANGES)
          <textarea
            id={`harness-h2-note-${run.id}`}
            data-testid="harness-h2-note"
            value={note}
            maxLength={4000}
            disabled={!canReview || busy}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        {!canReview ? (
          <p className="muted" data-testid="harness-h2-role-hint">
            Только роль REVIEWER принимает решение H2. Автор ввода не может принять
            собственные итоги.
          </p>
        ) : null}
        {formError ? <ErrorBanner error={new Error(formError)} /> : null}
        {decide.error && !formError ? <ErrorBanner error={decide.error} /> : null}
        {notice ? (
          <p className="notice" data-testid="harness-review-notice" role="status">
            {notice}
          </p>
        ) : null}
        <div className="harness-review-actions">
          <button
            type="button"
            className="primary"
            data-testid="harness-h2-accept"
            disabled={!canReview || busy}
            onClick={() => submit("ACCEPT")}
          >
            {busy ? "Сохранение…" : "Принять итоги (H2 ACCEPT)"}
          </button>
          <button
            type="button"
            data-testid="harness-h2-request-changes"
            disabled={!canReview || busy}
            onClick={() => submit("REQUEST_CHANGES")}
          >
            На доработку (REQUEST_CHANGES)
          </button>
          <button
            type="button"
            className="danger"
            data-testid="harness-h2-reject"
            disabled={!canReview || busy}
            onClick={() => submit("REJECT")}
          >
            Отклонить (H2 REJECT)
          </button>
        </div>
      </div>
    </article>
  );
}
