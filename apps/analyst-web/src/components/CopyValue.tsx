import { useEffect, useRef, useState } from "react";

type CopyState = "idle" | "copied" | "error";

type ClipboardLike = {
  writeText?: (text: string) => Promise<void>;
};

type LegacyDoc = {
  activeElement?: { focus?: () => void } | null;
  body?: { appendChild?: (node: unknown) => void; removeChild?: (node: unknown) => void };
  createElement?: (tag: string) => {
    value: string;
    style: Record<string, string>;
    setAttribute?: (name: string, value: string) => void;
    focus?: () => void;
    select?: () => void;
    setSelectionRange?: (start: number, end: number) => void;
  };
  execCommand?: (command: string) => boolean;
};

function globals(): { clipboard: ClipboardLike | undefined; document: LegacyDoc | undefined } {
  const scope = globalThis as unknown as {
    navigator?: { clipboard?: ClipboardLike };
    document?: LegacyDoc;
  };
  return { clipboard: scope.navigator?.clipboard, document: scope.document };
}

/** Copies text through the Clipboard API, then falls back to a hidden textarea. */
export async function copyTextToClipboard(text: string): Promise<void> {
  const { clipboard, document } = globals();
  const writeText = clipboard?.writeText;
  if (writeText) {
    try {
      await writeText.call(clipboard, text);
      return;
    } catch {
      // Permission denied or insecure context: try the legacy selection path.
    }
  }
  const createElement = document?.createElement;
  const body = document?.body;
  const execCommand = document?.execCommand;
  const appendChild = body?.appendChild;
  const removeChild = body?.removeChild;
  if (
    !document ||
    !createElement ||
    !body ||
    !appendChild ||
    !removeChild ||
    typeof execCommand !== "function"
  ) {
    throw new Error("clipboard unavailable");
  }
  const previousFocus = document.activeElement;
  const textarea = createElement("textarea");
  textarea.value = text;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  textarea.style.pointerEvents = "none";
  textarea.setAttribute?.("readonly", "");
  appendChild.call(body, textarea);
  let copied = false;
  try {
    textarea.focus?.();
    textarea.select?.();
    textarea.setSelectionRange?.(0, text.length);
    copied = execCommand.call(document, "copy") === true;
  } catch {
    // A refused legacy copy is reported below.
  } finally {
    removeChild.call(body, textarea);
    previousFocus?.focus?.();
  }
  if (!copied) {
    throw new Error("copy failed");
  }
}

export type CopyValueProps = {
  readonly value: string;
  readonly label: string;
  readonly display?: string | undefined;
  readonly testId?: string | undefined;
  readonly className?: string | undefined;
};

export function CopyValue({ value, label, display, testId, className }: CopyValueProps) {
  const [state, setState] = useState<CopyState>("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current !== null) {
        clearTimeout(timer.current);
      }
    },
    [],
  );

  const copy = () => {
    if (timer.current !== null) {
      clearTimeout(timer.current);
    }
    void copyTextToClipboard(value)
      .then(() => {
        setState("copied");
      })
      .catch(() => {
        setState("error");
      })
      .finally(() => {
        if (timer.current !== null) {
          clearTimeout(timer.current);
        }
        timer.current = setTimeout(() => setState("idle"), 1800);
      });
  };

  return (
    <span
      className={className ? `copy-value ${className}` : "copy-value"}
      data-testid={testId}
    >
      <span className="copy-value__text" title={value}>
        {display ?? value}
      </span>
      <button
        type="button"
        className="copy-value__button"
        aria-label={`Скопировать ${label}`}
        onClick={copy}
      >
        Копировать
      </button>
      <span
        className={
          state === "error"
            ? "copy-value__status copy-value__status--error"
            : "copy-value__status"
        }
        role="status"
        aria-live="polite"
      >
        {state === "copied" ? "Скопировано" : state === "error" ? "Не удалось скопировать" : ""}
      </span>
    </span>
  );
}
