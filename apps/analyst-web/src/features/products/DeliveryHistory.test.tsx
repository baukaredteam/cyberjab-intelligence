import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { DeliveryHistory } from "./DeliveryHistory";

const PRODUCT_ID = "00000000-0000-4000-8000-000000000001";
const REVISION_ID = "00000000-0000-4000-8000-000000000002";

function render(): string {
  return renderToStaticMarkup(
    <DeliveryHistory productId={PRODUCT_ID} revisionId={REVISION_ID} />,
  );
}

describe("DeliveryHistory", () => {
  it("shows the human delivery history entry point and DRAFT wording", () => {
    const html = render();
    expect(html).toContain('data-testid="delivery-history"');
    expect(html).toContain("История доставки");
    expect(html).toContain("DRAFT");
    expect(html).toContain("Показать историю");
  });

  it("offers no send, notify or transport control", () => {
    const html = render();
    expect(html).not.toMatch(/отправ|send|notify|smtp|webhook/i);
  });
});
