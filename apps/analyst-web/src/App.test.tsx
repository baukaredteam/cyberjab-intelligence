import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { App, NAV_ITEMS } from "./App";

describe("App shell", () => {
  it("shows all seven reference navigation items and marks the non-M1 ones", () => {
    const html = renderToStaticMarkup(<App />);
    expect(NAV_ITEMS).toHaveLength(7);
    for (const item of NAV_ITEMS) {
      expect(html).toContain(item.label);
    }
    expect(html.match(/nav-badge/g)).toHaveLength(3);
  });
});
