import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import type { ImportPreview, RevisionDetailOut } from "../../api/client";
import {
  EMPTY_FORM_VALUES,
  ImportDialog,
  contentFromFormValues,
  draftYaml,
  formValuesFromContent,
} from "./ImportDialog";

const CURRENT = {
  id: "00000000-0000-0000-0000-000000000003",
  customer_id: "00000000-0000-0000-0000-000000000001",
  entity_type: "profile",
  revision_no: 3,
  content_digest: "a".repeat(64),
  created_at: "2026-12-05T10:00:00Z",
  actor_email: "steward@cyberjab.local",
  approval: {
    decision: "APPROVED",
    approver_email: "reviewer@cyberjab.local",
    active: true,
  },
  content: {
    schema: "organization-context/v1",
    company: "Northwind Aviation",
    sector: "aviation",
    geo: ["Kazakhstan"],
    custom_extension: { retention_days: 30 },
  },
} as unknown as RevisionDetailOut;

const PREVIEW = {
  accepted: true,
  issues: [],
  normalized: CURRENT.content,
  diff: {
    customer_id: CURRENT.customer_id,
    entity_type: "profile",
    from_revision_id: CURRENT.id,
    to_revision_id: null,
    from_digest: CURRENT.content_digest,
    to_digest: "b".repeat(64),
    entries: [
      { field: "sector", op: "changed", before: "aviation", after: "finance" },
    ],
    unknown_keys: ["custom_extension"],
  },
} as unknown as ImportPreview;

function render(overrides: Partial<Parameters<typeof ImportDialog>[0]> = {}): string {
  return renderToStaticMarkup(
    <ImportDialog
      mode="yaml"
      yaml={"profile:\n  company: Northwind Aviation"}
      values={EMPTY_FORM_VALUES}
      currentRevision={CURRENT}
      preview={undefined}
      previewing={false}
      committing={false}
      onPreview={() => undefined}
      onCommit={() => undefined}
      onCancel={() => undefined}
      {...overrides}
    />,
  );
}

describe("ImportDialog", () => {
  it("shows the approved and proposed projections before confirmation", () => {
    const html = render({ preview: PREVIEW });
    expect(html).toContain("Текущая одобренная");
    expect(html).toContain("ревизия №3");
    expect(html).toContain("Предложенная");
    expect(html).toContain("1 изменений");
    expect(html).toContain("Проблем не найдено");
    expect(html).toContain("Неизвестные ключи сохранены");
    expect(html).toContain("custom_extension");
    expect(html).toContain("sector");
    expect(html).toContain("aviation");
    expect(html).toContain("finance");
    expect(html).toContain("Подтвердить импорт");
    expect(html).not.toContain('disabled=""');
  });

  it("blocks confirmation when validation reports an issue", () => {
    const rejected = {
      ...PREVIEW,
      accepted: false,
      issues: [
        {
          field: "company",
          code: "PROFILE_COMPANY_REQUIRED",
          message: "profile.company must be a non-empty string",
        },
      ],
    } as unknown as ImportPreview;
    const html = render({ preview: rejected });
    expect(html).toContain("Проблемы проверки");
    expect(html).toContain("PROFILE_COMPANY_REQUIRED");
    expect(html).toContain("commit заблокирован");
    expect(html).toContain('disabled=""');
  });

  it("does not allow confirmation before a preview", () => {
    const html = render();
    expect(html).toContain("Сначала выполните проверку");
    expect(html).toContain('disabled=""');
    expect(html).not.toContain("Неизвестные ключи сохранены");
  });

  it("renders the form projection with preserved unknown keys", () => {
    const html = render({
      mode: "form",
      values: formValuesFromContent(CURRENT.content),
    });
    expect(html).toContain("Редактор формы");
    expect(html).toContain('value="Northwind Aviation"');
    expect(html).toContain('value="aviation"');
    expect(html).toContain('value="Kazakhstan"');
    expect(html).toContain("Технологии / вендоры");
    expect(html).toContain("Сайт");
    expect(html).toContain("Сохранить ревизию");
  });
});

describe("import form projections", () => {
  it("keeps unknown keys when the form is saved", () => {
    const content = contentFromFormValues(CURRENT.content, {
      company: "Northwind Aviation",
      sector: "finance",
      siem: " splunk ",
      updated: "",
      geo: "Kazakhstan, Uzbekistan",
      platforms: "windows",
      technologies: " exchange, exim ",
      website: " https://northwind.example ",
    });
    expect(content.sector).toBe("finance");
    expect(content.siem).toBe("splunk");
    expect(content.geo).toEqual(["Kazakhstan", "Uzbekistan"]);
    expect(content.platforms).toEqual(["windows"]);
    expect(content.technologies).toEqual(["exchange", "exim"]);
    expect(content.website).toBe("https://northwind.example");
    expect(content.custom_extension).toEqual({ retention_days: 30 });
    expect(content.schema).toBe("organization-context/v1");
  });

  it("round-trips website and technologies between content and form values", () => {
    const values = formValuesFromContent({
      ...CURRENT.content,
      website: "https://northwind.example",
      technologies: ["exchange", "exim"],
    });
    expect(values.website).toBe("https://northwind.example");
    expect(values.technologies).toBe("exchange, exim");
    const content = contentFromFormValues(CURRENT.content, values);
    expect(content.website).toBe("https://northwind.example");
    expect(content.technologies).toEqual(["exchange", "exim"]);
  });

  it("drafts YAML from the full content, unknown keys included", () => {
    const draft = draftYaml(CURRENT.content, "Northwind Aviation");
    expect(draft).toContain('"profile"');
    expect(draft).toContain("custom_extension");
    expect(draft).toContain("Northwind Aviation");
  });
});
