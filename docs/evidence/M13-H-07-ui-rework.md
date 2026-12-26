# M13 H-07 REWORK — P2-1 (русские подписи вердикта в `triage-status`) + 2 P3 (копия H-01 §3.3/§3.4)

- **Итог:** P2-1 и оба P3 исправлены строго в UI (`apps/analyst-web`), backend/contracts/`generated.ts`/e2e/CSS не тронуты. Unit-тесты обновлены (RED → GREEN). Ветка `m13-07-ui`, merge/push в `m13-integration`/`main` не выполнялись.
- **База:** `origin/m13-07-ui @ 5186e45e1fd57de7a2a7a70ac5e2290c4ae0da5b` (docs verify поверх `ac5d645`).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m13-07`.
- **Вход:** `docs/evidence/M13-07-ui-verify.md` (Verifier: BLOCKED, P0=0, P1=0, P2=1, P3=2 advisory) + H-01 §3.3–§3.5.

## 1. Что исправлено

| # | Файл | Было | Стало |
| --- | --- | --- | --- |
| P2-1 | `apps/analyst-web/src/features/products/DeliveryHistory.tsx` | `triageStatusText`: `TRIAGED · ${feedback.verdict ?? "—"} · …` (сырой код `USEFUL`/`NOT_USEFUL`/`NEEDS_FOLLOWUP`) | `VERDICT_LABELS`: `USEFUL → «Полезно»`, `NOT_USEFUL → «Бесполезно»`, `NEEDS_FOLLOWUP → «Нужно уточнить/продолжить»`, `null → «—»`; формат `TRIAGED · {подпись} · {дата/время triaged_at} · {triaged_by}` (H-01 §3.5). Тот же `VERDICT_LABELS` используют `<option>` селекта — единый источник подписей |
| P2-1 | `apps/analyst-web/src/features/products/DeliveryHistory.test.tsx` | ассерт `/TRIAGED · USEFUL · …/` | ожидает `TRIAGED · Полезно · …` + исключает `TRIAGED · USEFUL`; добавлены `it.each` на все три подписи (`Полезно`/`Бесполезно`/`Нужно уточнить/продолжить`, без сырого кода) и кейс `verdict=null → —` |
| P3-1 | `apps/analyst-web/src/pages/ReportsPage.tsx` | `EmptyState title="Отчётов и уведомлений пока нет"` | `title="Пока нет отчётов и уведомлений"` (дословно H-01 §3.3); `hint` уже про все три типа — проверяется тестом |
| P3-1 | `apps/analyst-web/src/pages/ReportsPage.test.tsx` | проверял старую формулировку | ожидает «Пока нет отчётов и уведомлений», исключает старую строку, проверяет подсказку про все три типа (гипотеза, уведомление из разведданных, хант с H3 ACCEPT) |
| P3-2 | `apps/analyst-web/src/features/products/ExportPanel.tsx` | `exportErrorMessage` → общий `formatApiFailure` («Недостаточно прав (FORBIDDEN)», «Не найдено (NOT_FOUND)», «Ревизия не утверждена человеком (NOT_APPROVED)») | `EXPORT_ERROR_LABELS` + `exportReason`: 403 → «Экспорт доступен только второму человеку (FORBIDDEN)» (в т.ч. без тела); 404 → «Продукт, ревизия или экспорт не найдены (NOT_FOUND)» (в т.ч. без тела); `NOT_APPROVED` → «Экспорт не одобрен (NOT_APPROVED)»; `PROVENANCE_MISMATCH` → «Провенанс не подтверждён (PROVENANCE_MISMATCH)»; `STALE_REVISION` → «Ревизия устарела (STALE_REVISION)». Прочие ответы — прежний `formatApiFailure` (fallback «Ошибка экспорта», message/code + статус), `correlation_id` дописывается через ` · ` |
| P3-2 | `apps/analyst-web/src/features/products/ExportPanel.test.tsx` | таблица под общие строки | точные строки H-01 §3.4 для 403/404/PROVENANCE_MISMATCH/NOT_APPROVED/STALE_REVISION + 403/404 без тела + `correlation_id` для 403 + неизменные fallback-кейсы 500 |

Общий `formatApiFailure`/`ERROR_LABELS` в `src/api/deliverables.ts` не менялись — тексты `triage-error`, `delivery-error`, `intel-notification-error` и их тесты (`deliverables.test.ts`, `IntelligencePage.test.tsx`) не затронуты. `data-testid`, API, CSS, `generated.ts`, `openapi.json`, backend, e2e — без изменений.

## 2. RED → GREEN (TDD)

| Шаг | Команда | Exit | Вывод |
| --- | --- | --- | --- |
| RED | `pnpm --dir apps/analyst-web test` (после обновления тестов, до фикса кода) | **1** | `Test Files 3 failed \| 22 passed (25)`, `Tests 10 failed \| 191 passed (201)` — падали ровно новые ожидания (`triage-status`, `export-error`, `empty-state`) |
| GREEN | `pnpm --dir apps/analyst-web test` (после фикса) | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)`, `Duration 1.62s` |

## 3. Проверки (exit codes)

| # | Команда | Exit | Вывод |
| --- | --- | --- | --- |
| L | `pnpm --dir apps/analyst-web lint` | **0** | `$ eslint .`, ошибок нет |
| T | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 25 passed (25)`, `Tests 201 passed (201)`, `Duration 1.62s` |
| B | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`: `✓ 207 modules transformed`, `dist/index.html 0.47 kB`, `dist/assets/index-CNxRgUHf.css 43.72 kB`, `dist/assets/index-DTbiCfqN.js 554.53 kB`, `✓ built in 456ms` (прежний warning про chunk >500 kB — не блокер) |
| F1 | `git diff --exit-code 59aac73 -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts backend` | **0** | 0 изменений: OpenAPI, `generated.ts`, backend не тронуты |
| F2 | `git diff --exit-code 59aac73 -- apps/analyst-web/e2e` | **0** | 0 изменений: e2e не тронут |
| F3 | `git diff --exit-code 5186e45 -- apps/analyst-web/src/styles.css` | **0** | 0 изменений от базы rework: CSS не тронут (стили H-07 из `f488c36` остались как были; `59aac73..HEAD` по `styles.css` ненулевой ожидаемо — это фича H-07) |
| W | `git diff --check` | **0** | whitespace-ошибок нет |
| S | `git status --porcelain=v1 -b` после коммита | **0** | worktree чист, `HEAD = origin/m13-07-ui` |

## 4. Диф кода (без тестов и evidence)

```diff
diff --git a/apps/analyst-web/src/features/products/DeliveryHistory.tsx b/apps/analyst-web/src/features/products/DeliveryHistory.tsx
@@ -39,6 +39,12 @@ export type TriageDraft = {
 
 const DEFAULT_TRIAGE_DRAFT: TriageDraft = { verdict: "USEFUL", note: "" };
 
+const VERDICT_LABELS: Record<TriageVerdict, string> = {
+  USEFUL: "Полезно",
+  NOT_USEFUL: "Бесполезно",
+  NEEDS_FOLLOWUP: "Нужно уточнить/продолжить",
+};
+
 export type TriageOutcome = {
@@ -106,7 +112,8 @@ export function buildDeliveryRequest(
 
 export function triageStatusText(feedback: FeedbackOut): string {
-  return `TRIAGED · ${feedback.verdict ?? "—"} · ${
+  const verdict = feedback.verdict ? VERDICT_LABELS[feedback.verdict] : "—";
+  return `TRIAGED · ${verdict} · ${
     feedback.triaged_at ? when(feedback.triaged_at) : "—"
   } · ${feedback.triaged_by ?? "—"}`;
 }
@@ -219,9 +226,9 @@ export function FeedbackTriageBlock({
-                <option value="USEFUL">Полезно</option>
-                <option value="NOT_USEFUL">Бесполезно</option>
-                <option value="NEEDS_FOLLOWUP">Нужно уточнить/продолжить</option>
+                <option value="USEFUL">{VERDICT_LABELS.USEFUL}</option>
+                <option value="NOT_USEFUL">{VERDICT_LABELS.NOT_USEFUL}</option>
+                <option value="NEEDS_FOLLOWUP">{VERDICT_LABELS.NEEDS_FOLLOWUP}</option>

diff --git a/apps/analyst-web/src/features/products/ExportPanel.tsx b/apps/analyst-web/src/features/products/ExportPanel.tsx
@@ -49,8 +49,27 @@ function headers(devEmail?: string, json = false): Record<string, string> {
+const EXPORT_ERROR_LABELS: Record<string, string> = {
+  PROVENANCE_MISMATCH: "Провенанс не подтверждён",
+  NOT_APPROVED: "Экспорт не одобрен",
+  STALE_REVISION: "Ревизия устарела",
+  FORBIDDEN: "Экспорт доступен только второму человеку",
+  NOT_FOUND: "Продукт, ревизия или экспорт не найдены",
+};
+
+function exportReason(status: number, body: ErrorBody | null): string | null {
+  if (status === 403) return "FORBIDDEN";
+  if (status === 404) return "NOT_FOUND";
+  if (body?.message && EXPORT_ERROR_LABELS[body.message]) return body.message;
+  if (body?.code && EXPORT_ERROR_LABELS[body.code]) return body.code;
+  return null;
+}
+
 export function exportErrorMessage(status: number, body: ErrorBody | null): string {
-  return formatApiFailure(status, body, "Ошибка экспорта");
+  const reason = exportReason(status, body);
+  if (!reason) return formatApiFailure(status, body, "Ошибка экспорта");
+  const text = `${EXPORT_ERROR_LABELS[reason]} (${reason})`;
+  return body?.correlation_id ? `${text} · ${body.correlation_id}` : text;
 }

diff --git a/apps/analyst-web/src/pages/ReportsPage.tsx b/apps/analyst-web/src/pages/ReportsPage.tsx
@@ -66,7 +66,7 @@ export function ReportsView({ items, error, devEmail }: ReportsViewProps) {
         <EmptyState
-          title="Отчётов и уведомлений пока нет"
+          title="Пока нет отчётов и уведомлений"
```

Полный диф: 6 файлов (3 исходника + 3 теста), `+96/−11`, плюс этот evidence-файл.

## 5. Что остаётся на следующие раунды

- **Verifier round 2:** целевая перепроверка P2-1 в runtime/Chromium (`USEFUL → «TRIAGED» + «Полезно»`, `NOT_USEFUL → «Бесполезно»`, 360px без горизонтального скролла — CSS `.triage-status` с `overflow-wrap` не менялся), P3-1/P3-2 по H-01 §3.3/§3.4; при желании — повторный полный гейт (`scripts\test.ps1 -DbTests -E2E`, ~1100s). В этом rework полный гейт не запускался (по решению Chief).
- **Не проверялось здесь:** живой backend+Vite runtime (только unit/SSR-тесты, lint, build); 360px скриншоты; e2e `m13-cti-loop.spec.ts` (H-08, ещё не написан).
- Merge в `m13-integration`/`main` и H-08 не выполнялись — ждут VERIFY round 2 → REVIEW → merge.
