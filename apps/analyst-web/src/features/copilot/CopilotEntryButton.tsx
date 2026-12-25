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
  readonly title?: string | undefined;
  readonly label?: string | undefined;
  readonly wrapperTestId?: string | undefined;
};

export function CopilotEntryButton({
  context,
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

  const enter = async () => {
    if (!customerId || !context || pending) {
      return;
    }
    setPending(true);
    setError(null);
    try {
      const contextRef = await buildCopilotContext(context);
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
        data-context={context?.kind ?? "CLIENT"}
        disabled={pending || !context}
        aria-busy={pending}
        title={
          context
            ? "Открыть Copilot с запиненным контекстом объекта"
            : "Контекст объекта загружается…"
        }
        onClick={() => void enter()}
      >
        {pending ? "Открываю…" : label}
      </button>
      {error != null && <ErrorBanner error={error} />}
    </span>
  );
}
