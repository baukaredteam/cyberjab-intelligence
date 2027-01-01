# Agent department — справочник ролей и пайплайна

Статус: reference для вех **M15** и **M16**. Все агентные работы M15/M16 следуют этому
справочнику; новые роли не придумывать. Источник: фактический состав команды (General) и
SOUL Chief of Staff. Замена/уточнение — отдельным docs-only коммитом.

## 1. Назначение

Один отдел (General) с Chief of Staff во главе. Chief — единственная точка контакта с
владельцем: принимает GO, режет работу, раздаёт её специалистам, собирает единый ответ.
Специалисты не общаются с владельцем напрямую и не меняют scope сами.

## 2. Роли

| Роль | Бот | Ответственность | Основные скиллы |
|---|---|---|---|
| Orchestrator | Chief of Staff | Приём GO, /grill-with-docs, нарезка, диспетчеризация, merge/PR только по отдельному GO | poteto-mode, swarm, grill-with-docs, to-tickets |
| System Architect | Architect | /grill-with-docs, /to-tickets, tracer-bullet тикеты, контракты, doc-sync | to-tickets, grill-with-docs |
| Lead Implementation | Engineer | Реализация по TDD, минимальные диффы, изолированные worktree | poteto-mode, implement, tdd, correct |
| Implementation (budget) | Engineer Budget | Кредитный/бюджетный слой, Threadlinqs credits, экономика вызовов | poteto-mode, implement, correct, diagnosing-bugs |
| Code Hygiene | Comment Cleaner | /unslop: AI-слоп, лишние комментарии, мёртвый код | poteto-mode, unslop |
| Runtime Verifier | Verifier | Playwright/E2E, runtime-пробы, воспроизведение багов, реальные exit codes | diagnosing-bugs |
| Two-axis Reviewer | Reviewer | /code-review (корректность+архитектура / безопасность+производительность) и /interrogate | code-review, interrogate |
| Refactor & PR | Refactor Specialist | /arena, структурная полировка, /pr — сборка PR-пакета | poteto-mode, arena, pr |

Правило: один Engineer на файл и на worktree; один владелец цепочки миграций.

## 3. Пайплайн (Michelin kitchen, цель < 0.5% ревертов)

1. **SPEC & TICKETS** — Architect (/grill-with-docs → /to-tickets, tracer-bullet).
2. **IMPLEMENT** — Engineer (/implement, /tdd, /correct) в изолированном worktree.
3. **CLEAN** — Comment Cleaner (/unslop).
4. **VERIFY** — Verifier (runtime, E2E, реальные exit codes и счётчики).
5. **REVIEW** — Reviewer (/code-review 2-axis + /interrogate).
6. **REFACTOR / PR** — Refactor Specialist (/arena, /pr).

Каждый шаг оставляет evidence в `docs/evidence/`. Хендофф без проверяемого
test/runtime-evidence не принимается.

## 4. Роли в тикетах M15 / M16

- **M15**: 02c → Engineer Budget; 02d/02e → Engineer (+Engineer Budget для 02e);
  04a/05a → Engineer (+Refactor локально для 04a); 05b → Engineer (db-delegation);
  SVC-01 → Engineer (db-delegation); 06a → Engineer; DEMO-01 → Verifier + Engineer;
  03a → Engineer.
- **M16**: спека и тикеты — Architect; реализация — Engineer; schema/RLS/миграции —
  Engineer (db-delegation); runtime/E2E — Verifier; двухосевой ревью — Reviewer;
  deslop — Comment Cleaner; PR — Refactor Specialist.

В каждом тикете M16-tickets.md указывается роль-владелец из этой таблицы.

## 5. Жёсткие правила (для всех агентных работ)

- Никогда не merge/deploy/push в main без отдельного письменного GO владельца.
- Только точечные диффы; без переписывания и больших рефакторингов.
- Frozen: `harness/contracts.py`, сигнатуры `hypothesis_evaluation.py`, правила
  contentDigest, `gates.py`, `human_gates.py`, `cloud_model_adapter.py`,
  `vault_writer.py` — не трогать без явного amendment.
- Расширение scope — только пофайловый amendment в `<milestone>-tickets.md` §6.
- Миграции 0001–0049 не редактировать; новые — аддитивные линейные 0050+.
- Тесты без сети (socket_guard).
- H1 выдаёт только человек. Tenant — только из session/job, никогда из аргументов LLM.
- Демо — dev-CLI; LLM вне критического пути (за флагом, default off).
