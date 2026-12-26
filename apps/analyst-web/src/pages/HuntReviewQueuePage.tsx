import { useMemo, useState } from "react";
import { Link } from "react-router";

import { useMe } from "../api/hooks";
import { CopyValue } from "../components/CopyValue";
import { StatusBadge } from "../components/StatusBadge";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { EmptyState, ErrorBanner, LoadingState } from "../components/states";
import { huntStatus } from "../components/status";
import type { H1DecisionRequest } from "../features/harness/api";
import {
  useDecideHarnessH1,
  useHarnessRuns,
  useHarnessTimelines,
} from "../features/harness/hooks";
import {
  HarnessReviewPanels,
  HarnessTimelineError,
} from "../features/harness/HarnessReviewPanels";
import { buildCardBindings, shortId } from "../features/harness/mappers";
import type { HuntDecisionRequest } from "../features/hunt-hypotheses/api";
import { HuntReviewDetail } from "../features/hunt-hypotheses/HuntReviewDetail";
import {
  useDecideHuntHypothesis,
  useHuntQueue,
} from "../features/hunt-hypotheses/hooks";
import { CONFIDENCE_LABELS } from "../features/hunt-hypotheses/labels";
import { useWorkspace } from "../workspace";

type ReviewTab = "h1" | "h2" | "h3";

const REVIEW_TABS: readonly { key: ReviewTab; label: string; testId: string }[] = [
  { key: "h1", label: "Гипотезы · H1", testId: "harness-review-tab-h1" },
  { key: "h2", label: "Итоги охоты · H2", testId: "harness-review-tab-h2" },
  { key: "h3", label: "Черновик отчёта · H3", testId: "harness-review-tab-h3" },
];

export function huntReviewControls({
  binding,
  harnessSettled,
  canDecide,
  pending,
}: {
  readonly binding: boolean;
  readonly harnessSettled: boolean;
  readonly canDecide: boolean;
  readonly pending: boolean;
}): { canDecide: boolean; busy: boolean } {
  const harnessBlocks = !binding && !harnessSettled;
  return {
    canDecide: canDecide && !harnessBlocks,
    busy: pending || harnessBlocks,
  };
}

export function HuntReviewQueuePage() {
  const { customerId, identity, devEmail, roles, customers } = useWorkspace();
  const context = { identity, devEmail };
  const queue = useHuntQueue(customerId, context);
  const decide = useDecideHuntHypothesis(context);
  const decideH1 = useDecideHarnessH1(context);
  const harnessRunsQuery = useHarnessRuns(customerId, context);
  const harnessRuns = harnessRunsQuery.data ?? [];
  const runIds = useMemo(() => harnessRuns.map((run) => run.id), [harnessRuns]);
  const {
    timelines,
    pendingRunIds,
    failedRunIds,
    retry: retryTimelines,
  } = useHarnessTimelines(customerId, runIds, context);
  const bindings = useMemo(
    () => buildCardBindings(harnessRuns, timelines),
    [harnessRuns, timelines],
  );
  const meQuery = useMe(context);
  const currentUserId = meQuery.data?.id ?? null;
  const harnessSettled =
    harnessRunsQuery.status !== "pending" && pendingRunIds.length === 0;
  const harnessFailed =
    harnessRunsQuery.status === "error" || failedRunIds.length > 0;
  const retryHarness = () => {
    if (harnessRunsQuery.status === "error") {
      void harnessRunsQuery.refetch();
    }
    retryTimelines();
  };

  const [tab, setTab] = useState<ReviewTab>("h1");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [linkedCustomerId, setLinkedCustomerId] = useState(customerId ?? "");
  const [assetName, setAssetName] = useState("");
  const [assetScope, setAssetScope] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  const rows = queue.data ?? [];
  const selected = rows.find((row) => row.id === selectedId) ?? null;
  const binding = selected ? (bindings.get(selected.id) ?? null) : null;
  const canDecide = roles.includes("REVIEWER");
  const busy = binding ? decideH1.isPending : decide.isPending;
  const controls = huntReviewControls({
    binding: binding !== null,
    harnessSettled,
    canDecide,
    pending: busy,
  });

  const select = (id: string) => {
    setSelectedId(id);
    setNote("");
    setAssetName("");
    setAssetScope("");
    setLinkedCustomerId(customerId ?? "");
    setNotice(null);
    setFormError(null);
    decide.reset();
    decideH1.reset();
  };

  const clearSelection = () => {
    setSelectedId(null);
    setNote("");
    setAssetName("");
    setAssetScope("");
  };

  const submit = (decision: "ACCEPT" | "REJECT" | "REQUEST_CHANGES") => {
    if (!selected || !customerId) {
      return;
    }
    setFormError(null);
    setNotice(null);
    const hasAssetName = assetName.trim() !== "";
    const hasAssetScope = assetScope.trim() !== "";
    if (hasAssetName !== hasAssetScope) {
      setFormError("Укажите и имя актива, и его область — или оставьте оба поля пустыми.");
      return;
    }
    const linkedAsset =
      hasAssetName && hasAssetScope
        ? { name: assetName.trim(), scope: assetScope.trim() }
        : null;

    if (binding) {
      if (decision === "REQUEST_CHANGES" && note.trim() === "") {
        setFormError("REQUEST_CHANGES требует заметку ревьюера.");
        return;
      }
      const body: H1DecisionRequest = {
        artifactId: binding.artifactId,
        expectedArtifactDigest: binding.artifactDigest,
        hypothesisId: selected.id,
        expectedRevisionId: selected.revisionId,
        decision,
      };
      if (note.trim() !== "") {
        body.note = note.trim();
      }
      if (linkedCustomerId !== "") {
        body.linkedCustomerId = linkedCustomerId;
      }
      if (linkedAsset) {
        body.linkedAsset = linkedAsset;
      }
      decideH1.mutate(
        { customerId, runId: binding.runId, hypothesisId: selected.id, body },
        {
          onSuccess: (out) => {
            setNotice(
              decision === "ACCEPT"
                ? `Хант-гипотеза принята к охоте (${out.hypothesisStatus}). H1 ${out.decision} · раунд ${out.round}.`
                : decision === "REJECT"
                  ? `Хант-гипотеза отклонена (${out.hypothesisStatus}). H1 ${out.decision} · раунд ${out.round}.`
                  : `Хант-гипотеза отправлена на доработку. H1 ${out.decision} · раунд ${out.round}.`,
            );
            clearSelection();
          },
          onError: (cause) => {
            setFormError(cause.message);
          },
        },
      );
      return;
    }

    if (decision === "REQUEST_CHANGES") {
      return;
    }
    const body: HuntDecisionRequest = {
      expectedRevisionId: selected.revisionId,
      decision,
      note: note.trim() === "" ? null : note.trim(),
      linkedCustomerId: linkedCustomerId === "" ? null : linkedCustomerId,
      linkedAsset,
    };
    decide.mutate(
      { customerId, hypothesisId: selected.id, body },
      {
        onSuccess: (out) => {
          setNotice(
            out.decision === "ACCEPT"
              ? `Гипотеза принята. Few-shot: ${out.fewShotExample?.sector ?? "сектор"} · ${out.fewShotExample?.techniqueId ?? out.card.techniqueId}.`
              : "Гипотеза отклонена. Заметка и решение записаны в аудит.",
          );
          clearSelection();
        },
        onError: (cause) => {
          setFormError(cause.message);
        },
      },
    );
  };

  return (
    <div className="page harness-review-page" data-testid="hunt-review-queue-page">
      <header className="page-head">
        <div>
          <p className="eyebrow">Единая очередь ревью · M10 + M11 harness</p>
          <h1>Очередь на ревью</h1>
          <p className="muted">
            Человек принимает или отклоняет карточку, добавляет заметку и привязку к
            клиенту/активу. Автор не может ревьюировать свою гипотезу; harness-карточки
            решаются через H1, итоги охоты — через H2, черновик отчёта — через H3.
          </p>
        </div>
      </header>

      <div className="tabs" role="tablist" aria-label="Гейты ревью">
        {REVIEW_TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={tab === item.key}
            data-testid={item.testId}
            className={tab === item.key ? "tab tab--active" : "tab"}
            onClick={() => {
              setTab(item.key);
              setFormError(null);
              setNotice(null);
            }}
          >
            {item.label}
          </button>
        ))}
      </div>

      {notice ? (
        <p className="notice" data-testid="hunt-review-notice" role="status">
          {notice}
        </p>
      ) : null}
      {formError ? <ErrorBanner error={new Error(formError)} /> : null}
      {decide.error && !formError ? <ErrorBanner error={decide.error} /> : null}
      {decideH1.error && !formError ? <ErrorBanner error={decideH1.error} /> : null}

      {tab === "h1" && harnessFailed ? <HarnessTimelineError onRetry={retryHarness} /> : null}

      {tab === "h1" ? (
        <div
          className="harness-layout"
          role="tabpanel"
          id="harness-review-panel-h1"
          aria-label="H1 гипотезы"
        >
          <aside className="hunt-queue-panel" aria-label="Гипотезы на ревью">
            <div className="hunt-queue-panel__head">
              <h2>На ревью</h2>
              <small className="muted">PROPOSED / IN_REVIEW · {rows.length}</small>
            </div>
            {queue.status === "pending" ? <LoadingState label="Загрузка очереди…" /> : null}
            {queue.status === "error" ? <ErrorBanner error={queue.error} /> : null}
            {queue.status === "success" && rows.length === 0 ? (
              <div data-testid="hunt-review-empty">
                <EmptyState
                  title="Очередь пуста"
                  hint="Новые гипотезы появятся здесь после генерации и проверки цитат."
                />
              </div>
            ) : null}
            {rows.length > 0 ? (
              <ul className="hunt-queue-list" data-testid="hunt-review-queue">
                {rows.map((row) => {
                  const cardBinding = bindings.get(row.id);
                  return (
                    <li key={row.id}>
                      <button
                        type="button"
                        data-testid="hunt-review-item"
                        className={
                          row.id === selectedId
                            ? "hunt-list-item hunt-list-item--active"
                            : "hunt-list-item"
                        }
                        aria-pressed={row.id === selectedId}
                        onClick={() => select(row.id)}
                      >
                        <span className="hunt-list-item__top">
                          <span className="mono">{row.techniqueId}</span>
                          <StatusBadge spec={huntStatus(row.status)} />
                        </span>
                        <strong>{row.statement}</strong>
                        <small className="muted">
                          {row.logSourceType} · уверенность{" "}
                          {CONFIDENCE_LABELS[row.admiralty.confidence]}
                          {cardBinding ? " · harness H1" : " · M10"}
                        </small>
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : null}
          </aside>

          <section className="hunt-sheet" aria-label="Решение ревью">
            {selected ? (
              <>
                <div className="row spread">
                  <small className="muted">
                    Карточка гипотезы целиком — на отдельном листе.
                  </small>
                  <Link
                    to={`/hunt-hypotheses/${selected.id}`}
                    className="button-link"
                    data-testid="hunt-review-open-card"
                  >
                    Открыть карточку
                  </Link>
                </div>
                {binding ? (
                  <div className="harness-origin-note" data-testid="harness-origin-note">
                    <p className="harness-origin-note__summary">
                      <strong>Источник:</strong> Run охоты · H1 · гипотеза ·{" "}
                      <Link
                        to={`/run?run=${binding.runId}`}
                        data-testid="harness-origin-run-link"
                      >
                        открыть run
                      </Link>
                    </p>
                    <p className="muted">
                      Автор не может ревьюировать свою гипотезу.
                    </p>
                    <TechnicalDetails summary="Автор, ревьюер и digest">
                      <span>
                        Артефакт:{" "}
                        <CopyValue
                          value={binding.artifactId}
                          label="ID артефакта"
                          display={`artifact ${shortId(binding.artifactId)}`}
                        />
                      </span>
                      <span>
                        Digest:{" "}
                        <CopyValue
                          value={binding.artifactDigest}
                          label="digest артефакта"
                          display={`digest ${shortId(binding.artifactDigest)}`}
                        />
                      </span>
                      <span className="harness-origin-note__people">
                        <span>
                          Автор артефакта:{" "}
                          <code data-testid="harness-origin-author">
                            {binding.authorId ?? "—"}
                          </code>
                        </span>
                        <span>
                          Ревьюер сейчас:{" "}
                          <code data-testid="harness-origin-reviewer">
                            {currentUserId ?? "—"}
                          </code>
                        </span>
                      </span>
                      <p className="muted">
                        Автор ≠ ревьюер: self-review запрещён, сервер вернёт 403, и это
                        покажется как ошибка, а не как успех. Решение H1 привязано к
                        artifact id/digest и ревизии гипотезы.
                      </p>
                    </TechnicalDetails>
                    {binding.artifactStatus !== "PROPOSED" ? (
                      <p className="harness-warning">
                        Последняя карточка H1 имеет статус {binding.artifactStatus}:
                        повторное решение вернёт 409. Дождитесь перегенерации после
                        REQUEST_CHANGES.
                      </p>
                    ) : null}
                  </div>
                ) : null}
                <HuntReviewDetail
                  card={selected}
                  note={note}
                  onNoteChange={setNote}
                  linkedCustomerId={linkedCustomerId}
                  customers={customers}
                  onLinkedCustomerChange={setLinkedCustomerId}
                  assetName={assetName}
                  onAssetNameChange={setAssetName}
                  assetScope={assetScope}
                  onAssetScopeChange={setAssetScope}
                  canDecide={controls.canDecide}
                  busy={controls.busy}
                  onDecide={submit}
                  showRequestChanges={Boolean(binding)}
                  onRequestChanges={
                    binding ? () => submit("REQUEST_CHANGES") : undefined
                  }
                />
              </>
            ) : (
              <EmptyState
                title="Выберите гипотезу из очереди"
                hint="Слева — карточки, ожидающие решения ревьюера."
              />
            )}
          </section>
        </div>
      ) : null}

      {tab === "h2" ? (
        <div
          className="harness-review-tab-panel"
          role="tabpanel"
          id="harness-review-panel-h2"
          aria-label="H2 итоги охоты"
        >
          {harnessRunsQuery.status === "error" ? (
            <ErrorBanner error={harnessRunsQuery.error} />
          ) : null}
          <HarnessReviewPanels
            tab="h2"
            customerId={customerId ?? ""}
            context={context}
            runs={harnessRuns}
            timelines={timelines}
            currentUserId={currentUserId}
            canReview={canDecide}
            pendingRunIds={pendingRunIds}
            failedRunIds={failedRunIds}
            onRetry={retryHarness}
            onNotice={(message: string) => {
              setNotice(message);
            }}
          />
        </div>
      ) : null}

      {tab === "h3" ? (
        <div
          className="harness-review-tab-panel"
          role="tabpanel"
          id="harness-review-panel-h3"
          aria-label="H3 черновик отчёта"
        >
          {harnessRunsQuery.status === "error" ? (
            <ErrorBanner error={harnessRunsQuery.error} />
          ) : null}
          <HarnessReviewPanels
            tab="h3"
            customerId={customerId ?? ""}
            context={context}
            runs={harnessRuns}
            timelines={timelines}
            currentUserId={currentUserId}
            canReview={canDecide}
            pendingRunIds={pendingRunIds}
            failedRunIds={failedRunIds}
            onRetry={retryHarness}
            onNotice={(message: string) => {
              setNotice(message);
            }}
          />
        </div>
      ) : null}
    </div>
  );
}
