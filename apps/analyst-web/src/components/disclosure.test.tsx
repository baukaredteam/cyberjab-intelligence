import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CopyValue, copyTextToClipboard } from "./CopyValue";
import { TechnicalDetails } from "./TechnicalDetails";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("TechnicalDetails", () => {
  it("is closed by default, accessible and keeps its content in the DOM", () => {
    const html = renderToStaticMarkup(
      <TechnicalDetails summary="Технические детали" testId="tech">
        <code>11111111-1111-4111-8111-111111111111</code>
      </TechnicalDetails>,
    );
    expect(html).toContain('<details class="tech-details" data-testid="tech"');
    expect(html).not.toContain(" open=");
    expect(html).toContain("<summary>Технические детали</summary>");
    expect(html).toContain("11111111-1111-4111-8111-111111111111");
  });

  it("opens when requested explicitly", () => {
    const html = renderToStaticMarkup(
      <TechnicalDetails summary="Детали" defaultOpen>
        <span>body</span>
      </TechnicalDetails>,
    );
    expect(html).toContain(' open=""');
  });
});

describe("CopyValue", () => {
  it("renders a labelled copy button, compact display and aria-live status", () => {
    const html = renderToStaticMarkup(
      <CopyValue
        value={"a".repeat(64)}
        label="digest"
        display="digest aaaaaaaa…"
        testId="copy-digest"
      />,
    );
    expect(html).toContain('data-testid="copy-digest"');
    expect(html).toContain('aria-label="Скопировать digest"');
    expect(html).toContain('type="button"');
    expect(html).toContain('role="status"');
    expect(html).toContain('aria-live="polite"');
    expect(html).toContain("digest aaaaaaaa…");
    expect(html).toContain(`title="${"a".repeat(64)}"`);
  });

  it("copies the full value through navigator.clipboard.writeText", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    await copyTextToClipboard("full-value");
    expect(writeText).toHaveBeenCalledWith("full-value");
  });

  it("falls back to a hidden textarea when clipboard is unavailable", async () => {
    const created: { value: string; style: Record<string, string>; focused: boolean; selected: boolean; range: number[] }[] = [];
    const execCommand = vi.fn().mockReturnValue(true);
    const appendChild = vi.fn();
    const removeChild = vi.fn();
    const focus = vi.fn();
    vi.stubGlobal("navigator", {});
    vi.stubGlobal("document", {
      activeElement: { focus },
      body: { appendChild, removeChild },
      createElement: () => {
        const node = {
          value: "",
          style: {} as Record<string, string>,
          focused: false,
          selected: false,
          range: [] as number[],
          setAttribute: vi.fn(),
          focus: vi.fn(() => {
            node.focused = true;
          }),
          select: vi.fn(() => {
            node.selected = true;
          }),
          setSelectionRange: vi.fn((start: number, end: number) => {
            node.range = [start, end];
          }),
        };
        created.push(node);
        return node;
      },
      execCommand,
    });
    await copyTextToClipboard("fallback-value");
    expect(execCommand).toHaveBeenCalledWith("copy");
    expect(created[0]?.value).toBe("fallback-value");
    expect(created[0]?.focused).toBe(true);
    expect(created[0]?.selected).toBe(true);
    expect(created[0]?.range).toEqual([0, "fallback-value".length]);
    expect(appendChild).toHaveBeenCalledTimes(1);
    expect(removeChild).toHaveBeenCalledTimes(1);
    expect(focus).toHaveBeenCalledTimes(1);
  });

  it("falls back when clipboard.writeText rejects", async () => {
    const execCommand = vi.fn().mockReturnValue(true);
    vi.stubGlobal("navigator", {
      clipboard: { writeText: vi.fn().mockRejectedValue(new Error("denied")) },
    });
    vi.stubGlobal("document", {
      body: { appendChild: vi.fn(), removeChild: vi.fn() },
      createElement: () => ({ value: "", style: {} }),
      execCommand,
    });
    await copyTextToClipboard("retry-value");
    expect(execCommand).toHaveBeenCalledWith("copy");
  });

  it("rejects without throwing synchronously when both clipboard paths fail", async () => {
    vi.stubGlobal("navigator", {});
    vi.stubGlobal("document", undefined);
    await expect(copyTextToClipboard("x")).rejects.toThrow("clipboard unavailable");

    vi.stubGlobal("navigator", {});
    vi.stubGlobal("document", {
      body: { appendChild: vi.fn(), removeChild: vi.fn() },
      createElement: () => ({ value: "", style: {} }),
      execCommand: vi.fn().mockReturnValue(false),
    });
    await expect(copyTextToClipboard("x")).rejects.toThrow("copy failed");
  });
});
