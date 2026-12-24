import { useEffect, useMemo, useState } from "react";

import { ErrorBanner } from "../../components/states";
import type { RunView } from "./api";
import type { HarnessQueryContext } from "./hooks";
import { useRecordHarnessOutcome } from "./hooks";
import {
  HIT_DISPOSITIONS,
  HIT_DISPOSITION_LABELS,
  MVP_TYPED_OUTCOMES,
  TYPED_OUTCOME_LABELS,
} from "./labels";
import {
  latestArtifact,
  parseHuntPlan,
  parseQueryBatch,
  sortArtifacts,
  type HarnessCardBinding,
} from "./mappers";
import type { HuntOutcomeIntake, RunTimelineView } from "./api";

type HitRow = {
  enabled: boolean;
  disposition: "" | (typeof HIT_DISPOSITIONS)[number];
  note: string;
};

function splitList(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim())
    .filter((item) => item.length > 0);
}

async function copyToClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const helper = document.createElement("textarea");
      helper.value = text;
      helper.setAttribute("readonly", "");
      helper.style.position = "fixed";
      helper.style.opacity = "0";
      document.body.appendChild(helper);
      helper.select();
      const ok = document.execCommand("copy");
      helper.remove();
      return ok;
    } catch {
      return false;
    }
  }
}

export function HarnessOutcomeForm({
  customerId,
  context,
  run,
  timeline,
  cardBinding,
}: {
  readonly customerId: string;
  readonly context: HarnessQueryContext;
  readonly run: RunView;
  readonly timeline: RunTimelineView;
  readonly cardBinding: HarnessCardBinding | null;
}) {
  const planArtifact = latestArtifact(timeline.artifacts, "HUNT_PLAN", "S3");
  const queryArtifact = latestArtifact(timeline.artifacts, "QUERY_DRAFT", "S4");
  const plan = parseHuntPlan(planArtifact);
  const queryBatch = parseQueryBatch(queryArtifact);
  const acceptedCard = useMemo(() => {
    const cards = sortArtifacts(timeline.artifacts).filter(
      (artifact) =>
        artifact.artifactType === "HUNT_HYPOTHESIS_CARD_VIEW" &&
        artifact.stage === "S4_VIEW" &&
        artifact.status === "ACCEPTED",
    );
    return cards[0] ?? null;
  }, [timeline.artifacts]);

  const storyIds = useMemo(
    () => (plan ? plan.stories.map((story) => story.id) : []),
    [plan],
  );
  const [queriesRun, setQueriesRun] = useState<string[]>(storyIds);
  const [windowStart, setWindowStart] = useState(plan?.window.start ?? "");
  const [windowEnd, setWindowEnd] = useState(plan?.window.end ?? "");
  const [coverage, setCoverage] = useState(true);
  const [dataQueried, setDataQueried] = useState("");
  const [exclusions, setExclusions] = useState("");
  const [notes, setNotes] = useState("");
  const [typedOutcomes, setTypedOutcomes] = useState<string[]>([]);
  const [hitRows, setHitRows] = useState<Record<string, HitRow>>({});
  const [copiedStory, setCopiedStory] = useState<string | null>(null);
  const [copyError, setCopyError] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);

  useEffect(() => {
    if (!plan || !planArtifact) {
      return;
    }
    const ids = plan.stories.map((story) => story.id);
    setQueriesRun(ids);
    setWindowStart(plan.window.start);
    setWindowEnd(plan.window.end);
    setCoverage(true);
    const available = plan.requirements
      .filter((item) => item.available)
      .map((item) => item.dataComponent);
    setDataQueried(available.join(", "));
    setExclusions("");
    setNotes("");
    setTypedOutcomes([]);
    setCopiedStory(null);
    setCopyError(null);
    setFormError(null);
    setHitRows(
      Object.fromEntries(
        ids.map((id) => [
          id,
          { enabled: false, disposition: "", note: "" } satisfies HitRow,
        ]),
      ),
    );
  }, [plan, planArtifact]);

  const record = useRecordHarnessOutcome(context);
  const draftsByStory = useMemo(
    () => new Map((queryBatch?.drafts ?? []).map((draft) => [draft.storyId, draft])),
    [queryBatch],
  );

  if (!plan || !queryBatch || !planArtifact || !queryArtifact) {
    return (
      <section className="harness-panel" data-testid="harness-outcome-form">
        <h3>Форма итогов охоты S6</h3>
        <p className="muted">
          Нет пинованного плана или AQL-черновиков: завершите S3 и S4.
        </p>
      </section>
    );
  }

  const toggleStory = (storyId: string, checked: boolean) => {
    setQueriesRun((current) =>
      checked ? [...new Set([...current, storyId])] : current.filter((id) => id !== storyId),
    );
  };

  const updateHit = (storyId: string, patch: Partial<HitRow>) => {
    setHitRows((current) => ({
      ...current,
      [storyId]: {
        enabled: current[storyId]?.enabled ?? false,
        disposition: current[storyId]?.disposition ?? "",
        note: current[storyId]?.note ?? "",
        ...patch,
      },
    }));
  };

  const toggleTyped = (value: string, checked: boolean) => {
    setTypedOutcomes((current) =>
      checked ? [...new Set([...current, value])] : current.filter((item) => item !== value),
    );
  };

  const submit = () => {
    setFormError(null);
    if (!acceptedCard) {
      setFormError("Нет принятой хант-гипотезы (H1 ACCEPT) для привязки итогов.");
      return;
    }
    if (queriesRun.length === 0) {
      setFormError("Отметьте хотя бы один выполненный запрос.");
      return;
    }
    const hits: HuntOutcomeIntake["hits"] = storyIds.flatMap((storyId) => {
      const row = hitRows[storyId];
      if (!row?.enabled) {
        return [];
      }
      return [
        {
          queryId: storyId,
          disposition: row.disposition === "" ? null : row.disposition,
          note: row.note.trim() === "" ? null : row.note.trim(),
        },
      ];
    });
    const body: HuntOutcomeIntake = {
      hypothesisRef: plan.hypothesisRef,
      cardDigest: acceptedCard.digest,
      queriesRun: storyIds.filter((storyId) => queriesRun.includes(storyId)),
      window: { start: windowStart.trim(), end: windowEnd.trim() },
      dataActuallyQueried: splitList(dataQueried),
      coverageConfirmed: coverage,
      hits,
      exclusions: splitList(exclusions),
      notes: notes.trim() === "" ? null : notes.trim(),
      typedOutcomes: typedOutcomes as HuntOutcomeIntake["typedOutcomes"],
    };
    record.mutate(
      { customerId, runId: run.id, body },
      {
        onSuccess: () => {
          setCopiedStory(null);
          setFormError(null);
        },
        onError: (cause) => {
          setFormError(cause.message);
        },
      },
    );
  };

  return (
    <section className="harness-panel harness-outcome-form" data-testid="harness-outcome-form">
      <div className="harness-panel__head">
        <div>
          <p className="eyebrow">S6 · ручной ввод ANALYST</p>
          <h3>Итоги охоты</h3>
        </div>
        <span className="pill pill--unknown">без исполнения в SIEM</span>
      </div>
      <p className="muted">
        Скопируйте AQL-черновик и выполните его вручную в своём процессе. Запросы, окно,
        покрытие и hits вводятся сюда; вердикт и эскалацию вычислит код.
      </p>

      <div className="harness-query-list">
        {plan.stories.map((story) => {
          const draft = draftsByStory.get(story.id);
          const query = draft?.query ?? "";
          return (
            <article key={story.id} className="harness-query-card" data-testid="harness-query-row">
              <div className="harness-query-card__head">
                <div>
                  <strong>{story.id}</strong>{" "}
                  <code>{story.techniqueId}</code>
                  <small className="muted"> · {draft?.dialect ?? "AQL"}</small>
                </div>
                <span
                  className={
                    draft?.staticCheck === "PASS" ? "pill pill--match" : "pill pill--no_match"
                  }
                >
                  static-check {draft?.staticCheck ?? "—"}
                </span>
              </div>
              <pre className="harness-aql">{query || "AQL-черновик отсутствует"}</pre>
              <div className="harness-query-actions">
                <button
                  type="button"
                  className="button-link"
                  data-testid="harness-copy-aql"
                  disabled={!query}
                  onClick={() => {
                    setCopyError(null);
                    void copyToClipboard(query).then((ok) => {
                      if (ok) {
                        setCopiedStory(story.id);
                      } else {
                        setCopyError("Браузер не разрешил копирование AQL.");
                      }
                    });
                  }}
                >
                  Копировать AQL
                </button>
                <span className="muted" data-testid="harness-copy-status" aria-live="polite">
                  {copiedStory === story.id ? "Скопировано в буфер" : ""}
                </span>
              </div>
              <label className="harness-check">
                <input
                  type="checkbox"
                  data-testid="harness-run-story"
                  checked={queriesRun.includes(story.id)}
                  onChange={(event) => toggleStory(story.id, event.target.checked)}
                />
                <span>
                  Запрос по <code>{story.id}</code> выполнен
                </span>
              </label>
            </article>
          );
        })}
      </div>

      <div className="harness-form-grid">
        <label className="field" htmlFor="harness-window-start">
          Начало окна (ISO 8601, TZ обязательна)
          <input
            id="harness-window-start"
            data-testid="harness-window-start"
            type="text"
            value={windowStart}
            onChange={(event) => setWindowStart(event.target.value)}
          />
        </label>
        <label className="field" htmlFor="harness-window-end">
          Конец окна (ISO 8601, TZ обязательна)
          <input
            id="harness-window-end"
            data-testid="harness-window-end"
            type="text"
            value={windowEnd}
            onChange={(event) => setWindowEnd(event.target.value)}
          />
        </label>
        <label className="field" htmlFor="harness-data-queried">
          Что реально запрошено (через запятую)
          <input
            id="harness-data-queried"
            data-testid="harness-data-queried"
            type="text"
            value={dataQueried}
            onChange={(event) => setDataQueried(event.target.value)}
          />
        </label>
        <label className="field" htmlFor="harness-exclusions">
          Исключения (через запятую, необязательно)
          <input
            id="harness-exclusions"
            data-testid="harness-exclusions"
            type="text"
            value={exclusions}
            onChange={(event) => setExclusions(event.target.value)}
          />
        </label>
      </div>

      <label className="harness-check">
        <input
          type="checkbox"
          data-testid="harness-coverage-confirmed"
          checked={coverage}
          onChange={(event) => setCoverage(event.target.checked)}
        />
        <span>Покрытие подтверждено: план и окно охвата проверены</span>
      </label>

      <section className="harness-hit-list" aria-label="Hits и диспозиции">
        <h4>Hits / диспозиции</h4>
        <p className="muted">
          Пустая диспозиция у включённого hit нормализуется в UNDETERMINED и вызывает
          эскалацию. Без галочки hit не отправляется.
        </p>
        {plan.stories.map((story) => {
          const row = hitRows[story.id] ?? { enabled: false, disposition: "", note: "" };
          return (
            <div key={story.id} className="harness-hit-row" data-testid="harness-hit-row">
              <div className="harness-hit-row__head">
                <label className="harness-check">
                  <input
                    type="checkbox"
                    data-testid="harness-hit-enabled"
                    checked={row.enabled}
                    onChange={(event) => updateHit(story.id, { enabled: event.target.checked })}
                  />
                  <span>
                    Hit по <code>{story.id}</code>
                  </span>
                </label>
              </div>
              <div className="harness-hit-row__fields">
                <label className="field" htmlFor={`harness-hit-disposition-${story.id}`}>
                  Диспозиция {story.id}
                  <select
                    id={`harness-hit-disposition-${story.id}`}
                    data-testid="harness-hit-disposition"
                    value={row.disposition}
                    disabled={!row.enabled}
                    onChange={(event) =>
                      updateHit(story.id, {
                        disposition: event.target.value as HitRow["disposition"],
                      })
                    }
                  >
                    <option value="">Не размечено (UNDETERMINED)</option>
                    {HIT_DISPOSITIONS.map((value) => (
                      <option key={value} value={value}>
                        {HIT_DISPOSITION_LABELS[value]}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field" htmlFor={`harness-hit-note-${story.id}`}>
                  Заметка к hit {story.id} (в отчёт идёт только digest)
                  <input
                    id={`harness-hit-note-${story.id}`}
                    data-testid="harness-hit-note"
                    type="text"
                    value={row.note}
                    disabled={!row.enabled}
                    maxLength={2000}
                    onChange={(event) => updateHit(story.id, { note: event.target.value })}
                  />
                </label>
              </div>
            </div>
          );
        })}
      </section>

      <fieldset className="harness-fieldset">
        <legend>Typed outcomes (4 MVP)</legend>
        <div className="harness-check-grid">
          {MVP_TYPED_OUTCOMES.map((value) => (
            <label key={value} className="harness-check">
              <input
                type="checkbox"
                data-testid={`harness-typed-outcome-${value}`}
                checked={typedOutcomes.includes(value)}
                onChange={(event) => toggleTyped(value, event.target.checked)}
              />
              <span>
                <code>{value}</code> · {TYPED_OUTCOME_LABELS[value]}
              </span>
            </label>
          ))}
        </div>
        <p className="muted">
          При TP/UNDETERMINED сервер сам добавляет SUSPICIOUS_SECURITY_EVENT первой
          строкой.
        </p>
      </fieldset>

      <label className="field" htmlFor="harness-outcome-notes">
        Заметка аналитика (в артефакт идёт только digest)
        <textarea
          id="harness-outcome-notes"
          data-testid="harness-outcome-notes"
          value={notes}
          maxLength={4000}
          onChange={(event) => setNotes(event.target.value)}
        />
      </label>

      {plan.hypothesisRef ? (
        <details className="harness-pins">
          <summary>Пины формы</summary>
          <small className="mono harness-wrap">
            hypothesis artifact {plan.hypothesisRef.artifactId} · digest{" "}
            {plan.hypothesisRef.digest}
          </small>
          <small className="mono harness-wrap">
            accepted card {acceptedCard ? `${acceptedCard.id} · digest ${acceptedCard.digest}` : "—"}
          </small>
          {cardBinding ? (
            <small className="mono harness-wrap">run {cardBinding.runId}</small>
          ) : null}
        </details>
      ) : null}

      {copyError ? <ErrorBanner error={new Error(copyError)} /> : null}
      {formError ? <ErrorBanner error={new Error(formError)} /> : null}
      {record.error && !formError ? <ErrorBanner error={record.error} /> : null}
      {record.isSuccess ? (
        <p className="notice" data-testid="harness-outcome-notice" role="status">
          Итоги охоты записаны. Проверьте вердикт и эскалацию ниже.
        </p>
      ) : null}

      <div className="row">
        <button
          type="button"
          className="primary"
          data-testid="harness-outcome-submit"
          disabled={record.isPending || !acceptedCard}
          onClick={submit}
        >
          {record.isPending ? "Сохранение…" : "Внести итоги охоты (S6)"}
        </button>
      </div>
    </section>
  );
}
