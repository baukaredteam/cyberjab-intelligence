import { useEffect, useState } from "react";

import { postJson, type RequestContext } from "../../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../../components/states";

type EntityType = "REPORT" | "CLAIM" | "PRODUCT" | "MEMORY_RECORD";

type SourceRef = {
  readonly entity: string;
  readonly revision_id: string;
  readonly digest: string;
};

type SearchHit = {
  readonly entity_type: EntityType;
  readonly entity_id: string;
  readonly revision_id: string;
  readonly content_digest: string;
  readonly title: string;
  readonly snippet: string;
  readonly position: number;
  readonly source_refs: readonly SourceRef[];
};

type SearchResult = {
  readonly hits: readonly SearchHit[];
  readonly total: number;
  readonly limit: number;
  readonly offset: number;
};

const SEARCH_PATH = "/api/analyst/v1/search";
const PAGE_SIZE = 20;

export type SearchPanelProps = {
  readonly context: RequestContext;
  readonly customerId?: string | null | undefined;
};

function shortId(value: string): string {
  return value.slice(0, 8);
}

export function SearchPanel({ context, customerId }: SearchPanelProps) {
  const [query, setQuery] = useState("");
  const [result, setResult] = useState<SearchResult | null>(null);
  const [status, setStatus] = useState<"idle" | "loading" | "error">("idle");
  const [error, setError] = useState<unknown>(null);
  const [searchedFor, setSearchedFor] = useState("");

  useEffect(() => {
    setResult(null);
    setStatus("idle");
    setError(null);
    setSearchedFor("");
  }, [customerId]);

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = query.trim();
    if (trimmed.length === 0) {
      return;
    }
    setStatus("loading");
    setError(null);
    try {
      const page = await postJson<SearchResult>(SEARCH_PATH, context, {
        query: trimmed,
        limit: PAGE_SIZE,
        offset: 0,
        ...(customerId ? { scope_key: customerId } : {}),
      });
      setResult(page);
      setSearchedFor(trimmed);
      setStatus("idle");
    } catch (cause) {
      setError(cause);
      setResult(null);
      setStatus("error");
    }
  };

  return (
    <section className="search-panel" data-testid="search-panel" aria-label="Полнотекстовый поиск">
      <form className="row search-panel__form" onSubmit={submit} role="search">
        <input
          type="search"
          data-testid="search-query"
          value={query}
          maxLength={200}
          placeholder="Поиск по утверждённым ревизиям…"
          aria-label="Поисковый запрос"
          onChange={(event) => setQuery(event.target.value)}
        />
        <button
          type="submit"
          className="primary"
          data-testid="search-submit"
          disabled={status === "loading" || query.trim().length === 0}
        >
          {status === "loading" ? "Поиск…" : "Найти"}
        </button>
      </form>
      {status === "error" && <ErrorBanner error={error} />}
      {status === "loading" && <LoadingState label="Поиск по авторизованным ревизиям…" />}
      {result && result.hits.length === 0 && (
        <EmptyState
          title="Ничего не найдено"
          hint="Совпадений в ревизиях, доступных вашей организации, нет."
        />
      )}
      {result && result.hits.length > 0 && (
        <>
          <p className="muted" data-testid="search-total">
            Показано {result.hits.length} из {result.total} совпадений по запросу «{searchedFor}».
          </p>
          <ul className="search-panel__results">
            {result.hits.map((hit) => (
              <li key={`${hit.entity_type}-${hit.entity_id}-${hit.revision_id}`} data-testid="search-hit">
                <span className="pill pill--match">{hit.entity_type}</span>
                <strong>{hit.title}</strong>
                <p>{hit.snippet}</p>
                <small className="mono">
                  ревизия {shortId(hit.revision_id)} · digest {shortId(hit.content_digest)} ·{" "}
                  {hit.source_refs.length} source_ref
                </small>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
