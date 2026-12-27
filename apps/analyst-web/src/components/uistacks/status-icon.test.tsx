import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

const reducedMotion = vi.hoisted(() => ({ value: false }));

vi.mock("react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react")>();
  return {
    ...actual,
    useSyncExternalStore: (_subscribe: unknown, getSnapshot: () => unknown) =>
      getSnapshot(),
  };
});

vi.mock("motion/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("motion/react")>();
  return {
    ...actual,
    useReducedMotion: () => reducedMotion.value,
    useReducedMotionConfig: () => false,
  };
});

import { StatusIcon } from "./status-icon";

const FALLBACK_SECTOR = 'd="M8 8V4A4 4 0 0 1 12 8Z"';

describe("StatusIcon in-progress", () => {
  it("renders the quarter-sector path instead of the sweep circle with prefers-reduced-motion: reduce", () => {
    reducedMotion.value = true;
    const html = renderToStaticMarkup(<StatusIcon status="in-progress" />);

    expect(html).toContain('data-status="in-progress"');
    expect(html).toContain('r="6.4"');
    expect(html).toContain(FALLBACK_SECTOR);
    expect(html).not.toMatch(/<circle[^>]*r="2"/);
  });

  it("renders the animated sweep circle in normal motion mode", () => {
    reducedMotion.value = false;
    const html = renderToStaticMarkup(<StatusIcon status="in-progress" />);

    expect(html).toContain('data-status="in-progress"');
    expect(html).toMatch(/<circle[^>]*r="2"/);
    expect(html).not.toContain(FALLBACK_SECTOR);
  });
});
