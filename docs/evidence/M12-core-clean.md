# M12 H-03 — CLEAN (`/unslop`)

- **Ветка:** `m12-03-core`, коммит CLEAN поверх `2c71ec3`; база дельты `f58331e` (`m12-integration`).
- **Worktree:** `C:\Users\b.tole\AppData\Local\Temp\2\opencode\wt-m12-03`.
- `main` и `m12-integration` не тронуты; merge не выполнялся. `docs/evidence/M12-core.md` не переписывался.

## Diffstat чистки (`2c71ec3..CLEAN`)

| Файл | +/- |
|---|---|
| `backend/app/modules/copilot/contracts.py` | +0 / −21 |
| `backend/app/modules/copilot/retention.py` | +0 / −1 |
| `backend/tests/test_m12_core.py` | +0 / −54 |
| `docs/evidence/M12-core-clean.md` | новый |

## Что удалено

- `backend/app/modules/copilot/contracts.py`:
  - 4 секционных баннера `# --- Context ref / Request DTOs / Response DTOs / Closed target_ref / body schemas ---` — навигационный шум, не несущий контрактной информации (в остальном репозитории такие баннеры почти не используются).
  - Докстринг `_bounded_result_ref`: `Validate that a resultRef stays a small plain JSON object.` — дублирует имя и приватный валидатор.
- `backend/app/modules/copilot/retention.py`:
  - Докстринг `expires_at`: `Return the retention deadline for a session's last message time.` — пересказ тела `last_message_at + MESSAGE_RETENTION`.
- `backend/tests/test_m12_core.py`:
  - 11 секционных баннеров (`errors`, `contracts: ...`, `policy`, `intents`, `redaction`, `templates`, `agents`, `retention`, `egress / static invariants`) — тот же навигационный шум.

Других пересказов кода, нумерованных секций, исторических нарративов, мёртвого кода и неиспользуемых импортов в дельте `f58331e..2c71ec3` не найдено: 9 исходных модулей и тест компактны, `ruff` не находил неиспользуемых импортов/переменных.

## Что сохранено намеренно

- **Модульные докстринги-контракты:** `contracts.py` (замкнутые схемы, `extra="forbid"`, границы JSONB, ссылка на H-01 §2.2/§5.1), `policy.py` (default-deny, запретные классы без ветки исполнения, только дайджесты), `intents.py` (текст — данные, паттерны фиксированы, ноль вызовов модели), `redaction.py` (переиспользование helper'ов, идемпотентность), `errors.py`, `agents.py`, `templates.py`, `retention.py` (180 дней), `__init__.py`.
- **Why-комментарии:**
  - `redaction.contains_secret` — почему изменение текста после онбординг-редактора означает секретную пару и отказ.
  - `intents._RULES` — порядок приоритетов = порядок H-01 §4.
  - `policy.CopilotPolicyDecision`, `CopilotPolicy`, `decision_payload`, `CopilotMessageBudget` — security-инварианты (только дайджесты/скаляры, fail-closed, бюджет).
  - `contracts.suggestion_content_digest` — формула канонического JSON для sha256; `CopilotContextRef`, `CopilotSessionOut`, `agents.list_copilot_agents`, `redaction.screen_content`, `intents.classify` — краткие описания контракта поведения.
  - `tests/test_m12_core.py`: `# ruff: noqa: RUF001 ...`; `# Even a mismatched class cannot smuggle a forbidden tool through.` (security-инвариант); `# d2 was disabled; d7 stayed PROPOSED ...` (смысл фикстуры); `# type: ignore[...]`.
  - `# ruff: noqa: RUF001 ...` в `intents.py` и `templates.py` (кириллица намеренна).
- **Функциональный код не менялся:** дублирование `BUILTIN_AGENT` и `_builtin_agent()` оставлено (публичная константа + свежий экземпляр на вызов); локальный импорт `COPILOT_ROLE_TOOLSETS` в `policy.authorize` оставлен (разрыв циклического импорта `agents -> policy`); повторная проверка `MAX_RESULT_REF_NODES` в конце `walk` оставлена (защитная, поведение не трогалось).

## Проверки (exit codes)

| Проверка | Результат |
|---|---|
| AST Python `2c71ec3` vs рабочее дерево, все 10 `.py` из дельты (`ast.dump` полностью) | **exit 0**; `True` для 8 файлов (только комментарии/баннеры), `False` для `contracts.py` и `retention.py` (удалены 2 докстринга) |
| AST Python без docstring-узлов (`ast.dump` после удаления первых string-Expr у module/class/function) | **exit 0**; `ALL_AST_EQ_NO_DOCSTRINGS: True` для всех 10 файлов |
| `git diff --check` | **exit 0** |
| `uv run --directory backend pytest -q tests/test_m12_core.py` | **exit 0** — `149 passed, 1 warning in 0.77s` |
| `uv run --directory backend ruff check .` | **exit 0** — `All checks passed!` |
| `uv run --directory backend mypy app` | **exit 0** — `Success: no issues found in 202 source files` |
| `uv run --directory backend lint-imports` | **exit 0** — `Contracts: 2 kept, 0 broken.` |
| `rg -n 'httpx\|requests\|urllib\|aiohttp\|socket\|cloud_model_adapter' backend/app/modules/copilot` | **exit 1** (совпадений 0 — ожидаемо) |

## Примечания и риски

- Менялись только комментарии и два докстринга (внешний код не тронут); полный гейт `scripts/test.ps1 -DbTests -E2E` не запускался по регламенту.
- Единственное наблюдаемое отличие — `__doc__` у `_bounded_result_ref` и `expires_at` теперь `None`; вызовы, сигнатуры, коды ошибок, константы, лимиты, allowlist'ы и тексты шаблонов не менялись. Риск регресса — минимальный (AST без докстрингов идентичен, 149 тестов зелёные).
