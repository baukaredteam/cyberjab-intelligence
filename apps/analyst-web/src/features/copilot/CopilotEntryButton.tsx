import { useState } from "react";
import { useNavigate } from "react-router";

import { ErrorBanner } from "../../components/states";
import { useWorkspace } from "../../workspace";
import {
  buildCopilotContext,
  copilotTitle,
  createCopilotSession,
  type CopilotEntryContext,
  type CopilotSessionCreateIn,
} from "./api";
import { hasCopilotChatRole } from "./labels";

export type CopilotEntryButtonProps = {
  readonly context: CopilotEntryContext | null;
  readonly contextKind?: CopilotEntryContext["kind"] | undefined;
  readonly resolveContext?: (() => Promise<CopilotEntryContext>) | undefined;
  readonly contextReady?: boolean | undefined;
  readonly title?: string | undefined;
  readonly label?: string | undefined;
  readonly wrapperTestId?: string | undefined;
};

export function CopilotEntryButton({
  context,
  contextKind,
  resolveContext,
  contextReady = true,
  title,
  label = "Спросить Copilot",
  wrapperTestId,
}: CopilotEntryButtonProps) {
  const navigate = useNavigate();
  const { customerId, devEmail, roles } = useWorkspace();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (!customerId || !hasCopilotChatRole(roles)) {
    return null;
  }

  const unavailable = !context && !resolveContext;
  const blocked = pending || !contextReady || unavailable;
  const kind = context?.kind ?? contextKind;
  const titleAttr = pending
    ? undefined
    : !contextReady
      ? "Данные объекта загружаются…"
      : unavailable
        ? "Контекст объекта недоступен"
        : "Открыть Copilot с запиненным контекстом объекта";

  const enter = async () => {
    if (!customerId || blocked) {
      return;
    }
    setPending(true);
    setError(null);
    try {
      const input = context ?? (await resolveContext!());
      const contextRef = await buildCopilotContext(input);
      const body: CopilotSessionCreateIn = { context: contextRef };
      if (title) {
        body.title = copilotTitle(title);
      }
      const created = await createCopilotSession(customerId, body, { devEmail });
      navigate(`/copilot/${created.id}`, { state: { autofocus: true } });
    } catch (cause) {
      setError(cause);
    } finally {
      setPending(false);
    }
  };

  return (
    <span className="copilot-entry-wrap" data-testid={wrapperTestId}>
      <button
        type="button"
        className="ghost copilot-entry"
        data-testid="copilot-ask"
        data-context={kind}
        disabled={blocked}
        aria-busy={pending}
        title={titleAttr}
        onClick={() => void enter()}
      >
        {pending ? "Открываю…" : label}
      </button>
      {error != null && <ErrorBanner error={error} />}
    </span>
  );
}
