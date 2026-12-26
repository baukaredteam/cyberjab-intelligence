import { useState } from "react";

import { CopyValue } from "../../components/CopyValue";
import { StatusBadge } from "../../components/StatusBadge";
import { TechnicalDetails } from "../../components/TechnicalDetails";
import { ErrorBanner } from "../../components/states";
import type { H3DecisionOut, RunTimelineView, RunView } from "./api";
import type { HarnessQueryContext } from "./hooks";
import { useDecideHarnessH3 } from "./hooks";
import { HarnessH3Result } from "./HarnessH3Result";
import { h3PanelNotice } from "./h3Notices";
import { VERDICT_LABELS } from "./labels";
import {
  latestArtifact,
  parseCandidateBatch,
  parseReportDraft,
  sortedGates,
} from "./mappers";

export function HarnessReportDraftPanel({
  customerId,
  context,
  run,
  timeline,
  currentUserId,
  canReview,
  onDecided,
  primaryAction = true,
}: {
  readonly customerId: string;
  readonly context: HarnessQueryContext;
  readonly run: RunView;
  readonly timeline: RunTimelineView;
  readonly currentUserId: string | null;
  readonly canReview: boolean;
  readonly onDecided?: (out: H3DecisionOut) => void;
  /** False when the panel is embedded on the Run page, where "Перейти к ревью" is the primary action. */
  readonly primaryAction?: boolean | undefined;
}) {
  const reportArtifact = latestArtifact(timeline.artifacts, "HUNT_REPORT_DRAFT", "S7");
  const candidateArtifact = latestArtifact(timeline.artifacts, "MEMORY_CANDIDATE", "S7");
  const report = parseReportDraft(reportArtifact);
  const candidates = parseCandidateBatch(candidateArtifact);
  const [note, setNote] = useState("");
  const [memoryRevisionId, setMemoryRevisionId] = useState("");
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const decide = useDecideHarnessH3(context);

  if (!reportArtifact || !report) {
    return null;
  }
  const authorId = reportArtifact.createdBy;
  const selfReview = authorId !== null && currentUserId !== null && authorId === currentUserId;
  const pending =
    run.status === "WAITING_HUMAN" &&
    run.currentStage === "H3" &&
    reportArtifact.status === "PROPOSED";
  const busy = decide.isPending;
  const result = decide.data;
  const h3Gates = sortedGates(timeline.gateResults).filter((gate) => gate.gate === "H3");
  const lastH3Gate = h3Gates.length > 0 ? h3Gates[h3Gates.length - 1] : null;
  const rejected = reportArtifact.status === "REJECTED";

  const submit = (decision: "ACCEPT" | "REJECT") => {
    setFormError(null);
    setNotice(null);
    decide.reset();
    if (!canReview) {
      setFormError("Только REVIEWER принимает решение H3.");
      return;
    }
    const body = {
      artifactId: reportArtifact.id,
      expectedArtifactDigest: reportArtifact.digest,
      decision,
      ...(note.trim() === "" ? {} : { note: note.trim() }),
      ...(memoryRevisionId.trim() === ""
        ? {}
        : { memoryRevisionId: memoryRevisionId.trim() }),
    };
    decide.mutate(
      { customerId, runId: run.id, body },
      {
        onSuccess: (out) => {
          setNotice(h3PanelNotice(out));
          setNote("");
          onDecided?.(out);
        },
        onError: (cause) => {
          setFormError(cause.message);
        },
      },
    );
  };

  if (rejected) {
    return (
      <article className="harness-panel harness-report" data-testid="harness-report-draft">
        <header className="harness-report__head">
          <div>
            <p className="eyebrow">S7 · отчёт охоты</p>
            <h3>{report.title}</h3>
          </div>
          <div className="harness-report__pills">
            <StatusBadge
              spec={{ code: "REJECTED", label: "REJECTED · 0 доставок", tone: "danger" }}
              testId="harness-report-draft-label"
              showCode={false}
            />
            <span className="status-code">{reportArtifact.status}</span>
          </div>
        </header>
        <p className="notice" data-testid="harness-h3-status">
          H3 REJECT: продукт не публиковался, память не записывалась, 0 доставок. Run:{" "}
          {run.status} / {run.currentStage}
          {lastH3Gate
            ? ` · гейт H3 ${lastH3Gate.outcome} / ${lastH3Gate.reasonCode ?? "—"}`
            : ""}
          .
        </p>
        {result ? <HarnessH3Result result={result} /> : null}
      </article>
    );
  }

  return (
    <article className="harness-panel harness-report" data-testid="harness-report-draft">
      <header className="harness-report__head">
        <div>
          <p className="eyebrow">S7 · черновик отчёта охоты</p>
          <h3>{report.title}</h3>
        </div>
        <div className="harness-report__pills">
          <StatusBadge
            spec={{ code: "DRAFT", label: "Черновик · 0 доставок", tone: "wait" }}
            testId="harness-report-draft-label"
            showCode={false}
          />
          <span className="status-code">{reportArtifact.status}</span>
        </div>
      </header>

      <p className="harness-policy-note" data-testid="harness-report-memory-policy">
        Память — только после ручного H3. До решения ревьюера кандидаты памяти не записаны.
        Авто-доставка и уведомления отсутствуют (0 доставок).
      </p>

      <div className="harness-meta-grid">
        <div>
          <span className="harness-meta-label">Вердикт</span>
          <strong>{VERDICT_LABELS[report.verdict] ?? report.verdict}</strong>
        </div>
        <div>
          <span className="harness-meta-label">Эскалация</span>
          <strong>{report.escalation ? "да · первой строкой" : "нет"}</strong>
        </div>
        <div>
          <span className="harness-meta-label">Окно охоты</span>
          <code className="harness-wrap">
            {report.coverage.windowStart} — {report.coverage.windowEnd}
          </code>
        </div>
        <div>
          <span className="harness-meta-label">Покрытие</span>
          <span>
            подтверждено: {report.coverage.coverageConfirmed ? "да" : "нет"} · план:{" "}
            {report.coverage.plannedWindowCovered ? "да" : "нет"} · истории:{" "}
            {report.coverage.allStoriesExecuted ? "все" : "не все"}
          </span>
        </div>
      </div>

      <div className="harness-disclaimer" data-testid="harness-report-disclaimer">
        <strong>Дисклеймер:</strong> {report.disclaimer}
      </div>

      <section aria-labelledby="harness-report-sections-title">
        <h4 id="harness-report-sections-title">Тезисы и artifactRefs</h4>
        <div className="harness-report-sections">
          {report.sections.map((section, index) => (
            <section
              key={`${section.heading}:${index}`}
              className="harness-report-section"
              data-testid="harness-report-section"
            >
              <h5>{section.heading}</h5>
              <p className="harness-report-body">{section.body}</p>
              <TechnicalDetails
                summary={`Ссылки на артефакты · ${section.artifactRefs.length}`}
              >
                <div className="harness-ref-list" aria-label="artifactRefs тезиса">
                  {section.artifactRefs.map((ref) => (
                    <code
                      key={`${ref.artifactId}:${ref.digest}`}
                      className="harness-ref harness-wrap"
                      data-testid="harness-report-ref"
                    >
                      artifactRef {ref.artifactId} · digest {ref.digest}
                    </code>
                  ))}
                </div>
              </TechnicalDetails>
            </section>
          ))}
        </div>
      </section>

      {report.typedOutcomes.length > 0 ? (
        <section>
          <h4>Typed outcomes</h4>
          <ol className="harness-typed-outcomes">
            {report.typedOutcomes.map((item) => (
              <li key={item}>
                <code>{item}</code>
              </li>
            ))}
          </ol>
        </section>
      ) : null}

      {report.openQuestions.length > 0 ? (
        <section>
          <h4>Открытые вопросы</h4>
          <ul className="harness-plain-list">
            {report.openQuestions.map((question) => (
              <li key={question}>{question}</li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="harness-candidates" aria-labelledby="harness-candidates-title">
        <div className="harness-panel__head">
          <h4 id="harness-candidates-title">MemoryCandidate[]</h4>
          <small className="muted">{candidates?.candidates.length ?? 0} кандидатов · не записаны</small>
        </div>
        {candidates && candidates.candidates.length > 0 ? (
          <div className="harness-candidate-list" data-testid="harness-memory-candidates">
            {candidates.candidates.map((candidate, index) => (
              <article
                key={`${candidate.statement}:${index}`}
                className="harness-candidate"
                data-testid="harness-memory-candidate"
              >
                <div className="harness-candidate__head">
                  <span className="pill pill--unknown">{candidate.entityType}</span>
                  <span className="pill pill--not_applicable">{candidate.epistemicClass}</span>
                  <span className="muted">уверенность {candidate.uncertainty}</span>
                  <span className="muted">retention {candidate.retentionDays} дн.</span>
                </div>
                <p>{candidate.statement}</p>
                <TechnicalDetails
                  summary={`Источники кандидата · ${candidate.sourceRefs.length}`}
                >
                  <div className="harness-ref-list">
                    {candidate.sourceRefs.map((ref) => (
                      <code
                        key={`${ref.artifactId}:${ref.digest}`}
                        className="harness-ref harness-wrap"
                      >
                        sourceRef {ref.artifactId} · {ref.digest}
                      </code>
                    ))}
                  </div>
                </TechnicalDetails>
                {candidate.linkCandidates.length > 0 ? (
                  <small className="muted">
                    link candidates: {candidate.linkCandidates.map((link) => link.type).join(", ")}
                  </small>
                ) : null}
              </article>
            ))}
          </div>
        ) : (
          <p className="muted">Кандидаты памяти для этого run не сформированы.</p>
        )}
      </section>

      <TechnicalDetails summary="Автор, ревьюер и digest">
        <dl className="harness-review-meta">
          <div>
            <dt>Автор артефакта S7</dt>
            <dd>
              <code data-testid="harness-h3-author">{authorId ?? "—"}</code>
            </dd>
          </div>
          <div>
            <dt>Текущий пользователь</dt>
            <dd>
              <code data-testid="harness-h3-reviewer">{currentUserId ?? "—"}</code>
            </dd>
          </div>
          <div>
            <dt>Артефакт отчёта</dt>
            <dd>
              <code className="harness-wrap">{reportArtifact.id}</code>
              <br />
              <CopyValue
                value={reportArtifact.digest}
                label="digest артефакта отчёта"
                display={`digest ${reportArtifact.digest.slice(0, 12)}…`}
              />
            </dd>
          </div>
          <div>
            <dt>Кандидаты памяти</dt>
            <dd>
              <code className="harness-wrap">{candidateArtifact?.id ?? "—"}</code>
              <br />
              <code className="harness-wrap">{candidateArtifact?.digest ?? "—"}</code>
            </dd>
          </div>
        </dl>
      </TechnicalDetails>

      {reportArtifact.status !== "PROPOSED" ? (
        <p className="notice" data-testid="harness-h3-status">
          Решение H3: {reportArtifact.status}. Продукт HUNT_REPORT остаётся DRAFT, 0 доставок.
        </p>
      ) : null}

      {pending ? (
        <section className="harness-review-form" data-testid="harness-h3-form">
          <h4>H3 · публикация отчёта</h4>
          {selfReview ? (
            <p className="harness-warning" data-testid="harness-h3-self-review-hint">
              Вы автор отчёта: self-review запрещён, сервер вернёт 403 и это будет ошибка.
            </p>
          ) : (
            <p className="muted">
              REVIEWER проверяет тезисы, artifactRefs, дисклеймер и кандидатов памяти.
              Решение привязано к artifact id и digest; автор не может ревьюировать сам.
            </p>
          )}
          <label className="field" htmlFor={`harness-h3-note-${run.id}`}>
            Заметка H3 (≤500 символов)
            <textarea
              id={`harness-h3-note-${run.id}`}
              data-testid="harness-h3-note"
              value={note}
              maxLength={500}
              disabled={!canReview || busy}
              onChange={(event) => setNote(event.target.value)}
            />
          </label>
          <label className="field" htmlFor={`harness-h3-memory-${run.id}`}>
            Ручная memoryRevisionId (необязательно)
            <input
              id={`harness-h3-memory-${run.id}`}
              data-testid="harness-h3-memory-revision"
              type="text"
              value={memoryRevisionId}
              disabled={!canReview || busy}
              placeholder="UUID ревизии analysis.hypothesis_revisions"
              onChange={(event) => setMemoryRevisionId(event.target.value)}
            />
            <small className="muted">
              Без ревизии gate запишет MEMORY_CANDIDATE_DEFERRED; memory.accept выполняется
              только по существующей вручную промоушенной ревизии.
            </small>
          </label>
          {!canReview ? (
            <p className="muted" data-testid="harness-h3-role-hint">
              Только REVIEWER принимает решение H3. Автор отчёта не может принять
              собственный черновик.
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
              className={primaryAction ? "primary" : "secondary"}
              data-testid="harness-h3-accept"
              disabled={!canReview || busy}
              onClick={() => submit("ACCEPT")}
            >
              {busy ? "Сохранение…" : "Принять отчёт (H3 ACCEPT)"}
            </button>
            <button
              type="button"
              className="danger"
              data-testid="harness-h3-reject"
              disabled={!canReview || busy}
              onClick={() => submit("REJECT")}
            >
              Отклонить отчёт (H3 REJECT)
            </button>
          </div>
        </section>
      ) : null}

      {result ? <HarnessH3Result result={result} /> : null}
    </article>
  );
}
