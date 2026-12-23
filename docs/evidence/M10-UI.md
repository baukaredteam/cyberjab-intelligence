# M10-07 — UI: карточка гипотезы, очередь «На ревью», онбординг логов и профиль

- **Ветка:** `m10-07-ui` от `6eee3d7` (`docs(M10-06)`); `main` (`c16fe47`) и `m9-integration` (`4772030`) не тронуты; push, merge, deploy не выполнялись; живые Vault/LLM/Threadlinqs/QRadar не вызывались.
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-07`.
- **Коммит реализации:** `5da7bdf14a10a442edb674c044ebe509c410305d` (`feat(M10-07): hunt UI sheets, onboarding and profile; publish M10 contract`).
- **Коммит evidence:** docs-коммит поверх реализации (HEAD ветки).
- **Вход:** `M10-tickets.md` §M10-07; `M10-hunt-hypotheses-prototype-grill-spec.md` §1–§7; DTO M10-01…06 и `generated.ts`.

## 1. Что сделано

### Страницы и фичи

| Файл | Тип | Что |
| --- | --- | --- |
| `apps/analyst-web/src/pages/HuntHypothesisPage.tsx` | new | Лист «Карточка гипотезы»: очередь PROPOSED/IN_REVIEW слева, выбранная карточка справа; deep link `/hunt-hypotheses/:hypothesisId`. |
| `apps/analyst-web/src/pages/HuntReviewQueuePage.tsx` | new | Лист «Очередь на ревью»: accept/reject, заметка, привязка к клиенту и активу (`name`/`scope`), баннер результата, ссылка на карточку. |
| `src/features/hunt-hypotheses/HuntHypothesisCardView.tsx` | new | Формулировка, статус, ATT&CK, лог-источник, Admiralty (два кода + confidence), дословные цитаты с бейджем «Проверено кодом», AQL-черновик, static-check, таблица mapping (`DETERMINISTIC`/`LLM_PROPOSED`), итог ревью. |
| `src/features/hunt-hypotheses/HuntReviewDetail.tsx` | new | Чистая форма решения ревьюера: заметка, клиент, актив; кнопки заблокированы без роли `REVIEWER` и во время запроса. |
| `src/features/hunt-hypotheses/HuntLogOnboardingPanel.tsx`, `HuntLogOnboardingViews.tsx` | new | Онбординг логов QRadar: тип источника, ручная вставка лога (поле очищается до запроса), структура с EVENT NAME и `***`, подтверждение редакции ревьюером, предложение полей стюардом, preview ревизии, accept/reject ревьюером. |
| `src/features/hunt-hypotheses/OnboardingPage.tsx` | new | Маршрут `/onboarding`: хант-лист + существующий M7-B `FieldOnboardingPanel` (не сломан). |
| `src/features/hunt-hypotheses/{api,hooks,labels}.ts` | new | Единые типизированные вызовы M10 API, React Query hooks с инвалидацией, русские подписи статусов/уверенности. |
| `src/features/customers/{ImportDialog,ProfilePanel,profileFormat}.tsx` | edit (аддитивно) | Форма и панель профиля: `technologies` и `website` (известные поля, не «неизвестные ключи»), `sector`/`geo` уже были; значение уходит в `PATCH /profile`. |
| `src/App.tsx`, `src/workspace.tsx` | edit | Маршруты `/hunt-hypotheses`, `/hunt-hypotheses/:id`, `/hunt-reviews`; пункты навигации «Хант-гипотезы» и «Хант: ревью»; DEV-идентичность `steward` для онбординга/профиля. |
| `src/styles.css` | edit | Стили листов, таблиц, AQL-блока, форм; адаптив до 360px (одна колонка, wrap сайдбара/топаба, таблицы в `.table-scroll`). |
| `backend/app/interfaces/analyst_api/hunt_routes.py`, `router.py` | edit | Снят `include_in_schema=False` с 3 M10-06 роутов (очередь, карточка, решение); onboarding-роуты M10-02 уже были в схеме. |
| `backend/app/modules/hunting/review_service.py` | edit (аддитивно) | `HuntHypothesisView` = замороженная `HuntHypothesisCard` + `revisionId` (CAS-токен для UI); `queue_hypotheses`/`get_hunt_hypothesis` возвращают view; provenance-hook `record_generated_hypothesis_author` (идемпотентно вызывает `record_hypothesis_author`). Сама `HuntHypothesisCard` не изменена. |
| `contracts/analyst/openapi.json`, `apps/analyst-web/src/api/generated.ts` | regen | Аддитивно опубликованы M10-роуты и DTO. |
| `backend/tests/test_m10_review.py` | edit | Тест скрытости роутов обновлён на «опубликованы аддитивно» (M10-07). |
| `backend/tests/test_m10_ui_contract.py` | new | 4 теста: аддитивный контракт и совпадение со снапшотом, `HuntHypothesisView.revisionId` без расширения card DTO, provenance-hook, схемы queue/detail. |
| `apps/analyst-web/e2e/m10-hunt-ui.spec.ts` | new | 5 Playwright-сценариев: карточка, очередь accept/reject, онбординг лога, профиль, 360px. |
| Unit-тесты | new/edit | `HuntHypothesisCardView.test.tsx` (4), `HuntReviewDetail.test.tsx` (3), `HuntLogOnboardingViews.test.tsx` (5), дополнены `App.test.tsx`, `ImportDialog.test.tsx`, `ProfilePanel.test.tsx`. |

### Аддитивность OpenAPI

Сравнение `HEAD:contracts/analyst/openapi.json` (6eee3d7) с новым снапшотом:

- `paths_removed=0`, `paths_added=3` (`.../hunting/hypotheses/queue`, `.../hunting/hypotheses/{hypothesis_id}`, `.../decisions`);
- `operations_removed=0`, `operations_changed=0`;
- `schemas_removed=0`, `existing_schemas_changed=0`, `schemas_added=10` (`FewShotExample`, `HuntAdmiralty`, `HuntAqlDraft`, `HuntDecisionRequest`, `HuntEvidenceQuote`, `HuntFieldMapping`, `HuntHypothesisCard`, `HuntHypothesisView`, `HuntLinkedAsset`, `HuntReviewOut`);
- git diff по снапшоту — только добавления: `977 insertions(+)` (`git diff --minimal --numstat`), по `generated.ts` — `1493 insertions(+)`.
- `generated.ts` byte-stable: SHA256 до/после повторного `generate:api` совпал (`4D2FDC58…97A2F1`), `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` → exit 0.

### Сырые значения и ключи

- После загрузки лога поле ввода очищается **до** await запроса; структура в DOM содержит только EVENT NAME и примеры `***`.
- E2E проверяет `document.body.innerHTML + textarea.value/textContent`: canary IP `203.0.113.77`, username `canary.user.m10`, `sk-` отсутствуют в DOM; unit-тест карточки также проверяет отсутствие `vault://` и `sk-`.
- Ключи/Vault в UI M10 не отображаются и не запрашиваются; secure card ключа аналитика остаётся покрыт существующим M9-06 E2E (в полном прогоне зелёный).

### Provenance автора (из M10-06)

- Добавлен идемпотентный hook `record_generated_hypothesis_author(session, customer_id=..., hypothesis_id=..., author_id=...)`: если автор ещё не записан — вызывает `record_hypothesis_author(...)`; повторный вызов возвращает первого автора. Unit-тест `test_generation_hook_records_author_once` подтверждает вызов и идемпотентность.
- `generate_hunt_card_for_report` и `agents/*` по границе задачи не изменялись, поэтому live-генерация M10-08 должна вызвать hook сразу после генерации карточки (до коммита транзакции).
- В E2E карточки засеяны через 0044 definer `hunting.insert_hunt_hypothesis` + `insert_hunt_hypothesis_evidence` и append-only audit-событие `HUNT_HYPOTHESIS_PROPOSED` с `actor_id = analyst` (та же строка, которую пишет `record_hypothesis_author`); ревьюер отличен от автора, поэтому human gate проходит; feedback/audit проверяются SQL-артефактом (`accept_ok=1`, `reject_ok=1`, `accepted_audit=1`, `rejected_audit=1`).

## 2. TDD RED → GREEN

- **RED (backend):** `uv run --directory backend pytest -q tests/test_m10_ui_contract.py tests/test_m10_review.py::test_routes_are_published_additively_and_never_use_from_feed` → exit **2**, `ImportError: cannot import name 'HuntHypothesisView' from 'app.modules.hunting.review_service'` (контракт/тесты до кода).
- **RED (vitest):** `pnpm --dir apps/analyst-web exec vitest run src/features/hunt-hypotheses src/features/customers/ImportDialog.test.tsx src/features/customers/ProfilePanel.test.tsx src/App.test.tsx` → exit **1**, 6 files failed: 3 новых suite `Cannot find module`, 9 assertions (nav 11≠13, нет `hunt-log-onboarding`/`hunt-hypotheses`/`hunt-reviews`, нет `steward`, нет website/technologies).
- **RED (generated.ts):** первый `pnpm --dir apps/analyst-web generate:api` на базовом снапшоте изменил `generated.ts` на `+914` строк (M10-02 onboarding-пути были в OpenAPI, но не в TS) — diff непустой.
- **RED (E2E):** `pnpm --dir apps/analyst-web exec playwright test e2e/m10-hunt-ui.spec.ts` → exit **1**, `getByTestId('hunt-hypothesis-page')` не найден (страницы отсутствуют); seed-функция SQL отработала без ошибок.
- **GREEN:** контракт опубликован, `generated.ts` перегенерирован и byte-stable, страницы/фича/профиль реализованы; повторные прогоны зелёные (ниже).

### Покрытые RED-сценарии (сейчас зелёные)

1. **Карточка:** формулировка, статус, ATT&CK, лог-источник, Admiralty (`B`, `3`, «Низкая»/`LOW`), цитата + «Проверено кодом», AQL + static-check `PASS` + mapping с `DETERMINISTIC`/`LLM_PROPOSED`; нет `vault://`/`sk-`/сырых значений.
2. **Очередь:** только PROPOSED/IN_REVIEW; аналитик видит заблокированные кнопки и подсказку «Только роль REVIEWER»; ревьюер принимает первую карточку с заметкой, клиентом и активом (`dc-01` / `corp.example`), отклоняет вторую с заметкой; очередь пустеет; карточка после решения показывает «Принята», заметку и привязку; SQL: `accept_ok=1, reject_ok=1, accepted_audit=1, rejected_audit=1`.
3. **Онбординг лога:** EVENT NAME группы `User Login`/`Password Reset`, примеры `***`, поле очищено, canary IP/username отсутствуют в DOM; ревьюер подтверждает редакцию; стюард получает предложение и превью (`added`); ревьюер принимает — ревизия инвентаря создана (`inventory_before=0 → inventory_after=1`), legacy `field-onboarding-panel` на месте.
4. **Профиль:** стюард сохраняет ревизию через форму (`sector=aviation`, `geo=Kazakhstan, Uzbekistan`, `technologies=exchange, exim`, `website=https://northwind.example`), preview показывает diff (`website`, `technologies`), панель показывает значения и не считает их неизвестными ключами; ревьюер одобряет; SQL-артефакт `sql/m10-profile.txt`.
5. **360px:** `/hunt-hypotheses`, `/hunt-reviews`, `/onboarding`, `/organizations` — `scrollWidth <= innerWidth` для `documentElement` и `body`.

## 3. Гейты и exit codes

| # | Команда | Exit | Наблюдаемый результат |
| --- | --- | --- | --- |
| C1 | RED backend pytest (см. §2) | **2** | `ImportError: cannot import name 'HuntHypothesisView'` |
| C2 | RED vitest (см. §2) | **1** | `6 failed (6)`, `9 failed / 16 passed` |
| C3 | RED Playwright m10 spec | **1** | `hunt-hypothesis-page` не найден |
| C4 | `pnpm --dir apps/analyst-web lint` | **0** | `eslint .` без ошибок |
| C5 | `pnpm --dir apps/analyst-web test` | **0** | `Test Files 18 passed (18)`, `Tests 85 passed (85)` |
| C6 | `pnpm --dir apps/analyst-web build` | **0** | `tsc --noEmit && vite build`, `dist/assets/index-*.js 442.52 kB` |
| C7 | `pnpm --dir apps/analyst-web generate:api` + `git diff --exit-code -- apps/analyst-web/src/api/generated.ts` | **0** / **0** | повторная генерация не меняет файл (SHA256 `4D2FDC58…97A2F1`) |
| C8 | `uv run --directory backend python export_openapi.py` + `git diff --ignore-cr-at-eol --exit-code -- contracts/analyst/openapi.json` | **0** / **0** | снапшот аддитивен: REMOVED=0, ADDED paths=3/schemas=10 |
| C9 | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E` | **0** | prepare head `0044`; SQL-пробы 0027–0044 PASS (включая `ALL 0044 HUNT HYPOTHESIS CHECKS PASSED`); **1125 passed, 1 warning in 534.63s** (baseline 1121 на `6eee3d7` + 4 новых в `test_m10_ui_contract.py`); vitest `18 files / 85 tests passed`; Playwright **12 passed (1.6m)** (7 baseline + 5 новых); `All requested test suites passed.` |
| C10 | `uv run --directory backend ruff check .` | **0** | `All checks passed!` |
| C11 | `uv run --directory backend mypy app` | **0** | `Success: no issues found in 170 source files` |
| C12 | `uv run --directory backend lint-imports` | **0** | `Contracts: 2 kept, 0 broken.` |
| C13 | `node scripts/denylist-scan.mjs --require-all contracts/analyst/openapi.json contracts/operator/openapi.json apps/analyst-web/dist …` (3 локальных синтетических термина через `DENYLIST_TERMS`) | **0** | `DENYLIST PASS: 0 hits; 3 term(s) across 23 text file(s)` |
| C14 | `git diff --exit-code 6eee3d7 -- backend/alembic/versions/0044_m10_hunt_hypotheses.py backend/app/integrations/model_port/cloud_model_adapter.py backend/app/integrations/vault_writer.py backend/app/modules/agents` | **0** | замороженные файлы и `agents/*` не изменены |
| C15 | `git diff --minimal --numstat -- contracts/analyst/openapi.json apps/analyst-web/src/api/generated.ts` | **0** | `977 0` и `1493 0`: только добавления |

### Артефакты полного прогона C9

- **Каталог артефактов:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-07\test-results\m10-07-full-gate2`.
- **`summary.json`:** `verdict=PASS`, `steps=63`, `failed_steps=0`, `unexpected_errors=[]`, `console.errors=0`, `working_tree_dirty=false`, `commit_sha=5da7bdf14a10a442edb674c044ebe509c410305d`.
- **Скриншоты M10-07** (там же в `screenshots\`): `m10-07-card.png`, `m10-07-review-accept.png`, `m10-07-review-rejected.png`, `m10-07-card-accepted.png`, `m10-07-log-upload.png`, `m10-07-log-suggestion.png`, `m10-07-log-accepted.png`, `m10-07-profile-edited.png`, `m10-07-profile-approved.png`, `m10-07-360px.png`.
- **SQL-артефакты:** `sql\m10-review-feedback.txt` (`1|1|1|1`), `sql\m10-log-inventory.txt` (`inventory_before=0`, `inventory_after=1`), `sql\m10-profile.txt`.
- **Полный лог:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\m10-07-full-gate2.log`.

## 4. Допущения, ограничения, непроверенное

- **CAS-токен для UI:** замороженная `HuntHypothesisCard` не содержит `revision_id`, без которого `POST .../decisions` невозможен. Добавлен аддитивный DTO `HuntHypothesisView` (все поля карточки + `revisionId`), queue/detail возвращают его; `HuntHypothesisCard` и её тест «ровно 16 ключей» не изменены. Это меняет response-схему только у ранее скрытых (не публиковавшихся) M10-06 роутов — для снапшота это чистое добавление.
- **DEV-идентичность `steward`:** добавлена в DEV-переключатель, чтобы онбординг (роль `CUSTOMER_STEWARD` для предложения полей) и редактирование профиля работали в демо без route-хаков; prod-сборка `IDENTITIES` остаётся пустой. Существующие E2E m2/m7/m9 не сломаны (полный прогон 12 passed).
- **Навигация:** добавлены 2 пункта (`Хант-гипотезы`, `Хант: ревью`); `App.test.tsx` обновлён с 11 на 13 пунктов. Старые маршруты `/hypotheses` и `/reviews` и их страницы не изменены.
- **Онбординг:** `/onboarding` теперь показывает хант-лист QRadar и ниже существующий M7-B лист; `FieldOnboardingPanel` не изменялся.
- **E2E seed:** карточки создаются в БД через 0044 definer-функции и audit-событие автора (ASCII-строки из-за кодировки psql в Windows); HTTP-эндпоинта генерации M10-04 не существует (внутренний usecase), поэтому live-генерация и вызов `record_generated_hypothesis_author` остаются на M10-08.
- **Принятые допущения M10-02…06** (A-3, A-4, A-5, A-6, A-11) не пересматривались; живые Vault/LLM/Threadlinqs/QRadar не вызывались.
- **Denylist:** приватный `.denylist-terms` в worktree отсутствует; C13 прогнан с 3 локальными синтетическими терминами (значения не печатались).
- **Remote CI** не запускался (push не выполнялся); зелёные только локальные гейты C1–C15.

## 5. Воспроизведение

```powershell
$wt = "C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m10-07"
Set-Location $wt
$env:TEST_DATABASE_URL_MIGRATOR = "postgresql+psycopg://cyberjab_migrator@localhost:5432/cyberjab_test"
$env:TEST_DATABASE_URL = "postgresql+psycopg://cyberjab_app@localhost:5432/cyberjab_test"
pnpm --dir apps/analyst-web lint
pnpm --dir apps/analyst-web test
pnpm --dir apps/analyst-web build
pnpm --dir apps/analyst-web generate:api; git diff --exit-code -- apps/analyst-web/src/api/generated.ts
uv run --directory backend python export_openapi.py
git diff --ignore-cr-at-eol --exit-code -- contracts/analyst/openapi.json
uv run --directory backend ruff check .; uv run --directory backend mypy app; uv run --directory backend lint-imports
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1 -DbTests -E2E
```
