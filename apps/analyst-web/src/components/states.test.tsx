import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { EmptyState } from "./states";

const EMPTY_HINTS: readonly string[] = [
  "Опишите вопрос или откройте объект и нажмите „Спросить Copilot“.",
  "Выберите MATCH-отчёт и запустите проверку.",
  "Новые гипотезы появятся после генерации и проверки цитат.",
  "Утвердите гипотезу, создайте уведомление или завершите хант с H3 ACCEPT.",
  "Переданные на ревью ревизии появятся здесь.",
  "Новые гипотезы появятся после запуска генерации.",
  "Элементы появятся после синхронизации источника.",
  "Создайте первую версию определения.",
  "Запустите агента на вкладке «Агенты».",
  "Загрузите лог: PII маскируется кодом, ИИ видит только структуру.",
];

describe("EmptyState", () => {
  it("renders a short title, one hint and neutral hint chips", () => {
    const html = renderToStaticMarkup(
      <EmptyState
        title="Начните диалог"
        hint="Опишите вопрос или откройте объект и нажмите „Спросить Copilot“."
        chips={["relevance", "поля", "AQL", "гипотеза"]}
      />,
    );
    expect(html).toContain('data-testid="empty-state"');
    expect(html).toContain('class="state__title">Начните диалог<');
    expect(html).toContain("Опишите вопрос");
    expect(html).toContain('class="state__chips"');
    for (const chip of ["relevance", "поля", "AQL", "гипотеза"]) {
      expect(html).toContain(`<li>${chip}</li>`);
    }
  });

  it("keeps chips non-interactive", () => {
    const html = renderToStaticMarkup(
      <EmptyState title="Очередь пуста" chips={["проверка цитат", "ревью H1"]} />,
    );
    const chipsBlock = html.slice(html.indexOf("state__chips"), html.indexOf("</ul>"));
    expect(chipsBlock).not.toContain("<button");
    expect(chipsBlock).not.toContain('role="button"');
    expect(chipsBlock).not.toContain("<a ");
    expect(html).not.toContain("<button");
  });

  it("supports at most one optional action", () => {
    const linkHtml = renderToStaticMarkup(
      <EmptyState
        title="Сессия не найдена"
        action={{ label: "К списку диалогов", href: "/copilot" }}
      />,
    );
    expect(linkHtml).toContain('class="state__action" href="/copilot"');
    expect(linkHtml.match(/state__action/g)).toHaveLength(1);

    const buttonHtml = renderToStaticMarkup(
      <EmptyState
        title="Пусто"
        action={{ label: "Обновить", onClick: vi.fn() }}
      />,
    );
    expect(buttonHtml).toContain('type="button"');
    expect(buttonHtml).toContain("Обновить");
  });

  it("keeps every hit-list hint within 120 characters and short titles", () => {
    for (const hint of EMPTY_HINTS) {
      expect(hint.length, hint).toBeLessThanOrEqual(120);
    }
    for (const title of [
      "Начните диалог",
      "Запусков пока нет",
      "Очередь пуста",
      "Отчётов пока нет",
      "Предложений пока нет",
      "Агентов пока нет",
      "Сессий пока нет",
      "Диалогов пока нет",
    ]) {
      expect(title.length, title).toBeLessThanOrEqual(35);
    }
  });
});
