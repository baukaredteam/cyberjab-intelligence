# ADR-007 — Customer context revisions and approvals

- Статус: accepted (defaults D-M2-02/D-M2-03/D-M2-11 подписаны owner'ом 2026-12-05)
- Дата: 2026-12-05
- Реализация: M2-01, миграция `0012_customer_knowledge_approvals`
- Связанные инварианты: INV-13…INV-17, INV-22, INV-23

## Контекст

M1 хранит `customers.profile_revisions` как immutable append-only ревизии, но не
умеет их одобрять и не различает «текущую» и «одобренную» ревизию. M2 добавляет
profile/PIR/inventory-контекст, который должен попадать в релевантность только
после независимого одобрения. Статус нельзя хранить в самой ревизии: UPDATE
запрещён триггером и грантами (INV-14). Продукт требует двух проекций одной
ревизии — формы и YAML — и явного различия «предложено» / «одобрено»
(D-M2-11).

## Решение

1. **Единая append-only таблица `customers.revision_approvals`.**
   Поля: `customer_id`, `entity_type ∈ {profile,pir,inventory}`, `revision_id`,
   `revision_no`, `content_digest`, `decision ∈ {APPROVED,REJECTED}`,
   `approver_id`, `rationale`, `correlation_id`, `occurred_at`.
   `UNIQUE(customer_id, entity_type, revision_id)` — на одну ревизию ровно одно
   решение, поэтому активное состояние выводится однозначно (AC-42).
   `revision_id` — полиморфная ссылка, проверяемая сервисом; DB-level FK
   появится только если типы ревизий будут сведены в одну таблицу.

2. **Активное одобрение выводится, а не хранится** (INV-16).
   Активное одобрение = `decision='APPROVED'` и `revision_no` совпадает с
   максимальным `revision_no` для `(customer_id, entity_type)`. Появление
   ревизии N+1 автоматически делает одобрение N неактивным без UPDATE.

3. **Автор ≠ approver.** M1-ревизии не имеют колонки автора. Автор берётся из
   append-only аудита (`PROFILE_IMPORT_COMMIT` / `PROFILE_FORM_COMMIT` /
   `PIR_COMMIT` / `INVENTORY_COMMIT`) по `revision_id`. Совпадение user ID на
   сервере даёт `403`; чужая организация — `404` без утечки существования.
   Одобрение устаревшей ревизии — `409` без записи.

4. **Роли.** `CUSTOMER_STEWARD` создаёт/редактирует customer context (M2-02+);
   `REVIEWER` одобряет; остальные роли читают. Проверка роли — на сервере, не в
   UI. Approval endpoint в M2-01 требует `REVIEWER`.

5. **RLS и гранты.** `customers.revision_approvals`: RLS ENABLE+FORCE, SELECT и
   INSERT — только через `app.current_customer_ids()`; app-роль получает
   `SELECT, INSERT`, но не `UPDATE/DELETE`; migrator — `ALL`; immutable trigger
   `app.forbid_mutation()`. Сериализация одобрений — transaction-scoped
   advisory lock по `(customer_id, entity_type)`, потому что `FOR UPDATE` на
   append-only ревизии потребовал бы запрещённого UPDATE-гранта.
   Отказ по чужой организации пишет `CUSTOMER_ACCESS_DENIED` в отдельной
   транзакции с `customer_id = NULL` и `attempted_customer_id`; tenant-read
   политика такую строку не видит, поэтому факт отказа не раскрывает
   существование организации.

6. **Две проекции одного digest.** Форма и YAML читают одну canonical content,
   digest = sha256 канонического JSON (`customers/importing.py`). Неизвестные
   ключи сохраняются дословно и показываются отдельным списком
   «сохранено, не интерпретируется»; они не расширяют права и не исполняются
   (INV-20, INV-24).

7. **Read-only по умолчанию.** `/organizations` показывает вкладки
   Обзор/Профиль/PIR/Источники и поля/История; без `CUSTOMER_STEWARD` — только
   чтение, без `REVIEWER` — без ApprovalBar. Неизвестные значения — «неизвестно».

## Последствия

- Одобрение — отдельная строка; история решений сохраняется навсегда.
- Ошибка audit-записи откатывает всю транзакцию одобрения (INV-23).
- M2-03/M2-04 регистрируют свои модели в `approval_service.ENTITY_MODELS` одной
  строкой и переиспользуют те же DTO/endpoint'ы.
- Отклонённая ревизия финальна для этой строки: новое решение требует новой
  ревизии. Это сохраняет однозначность активного состояния.
- Реальные клиентские данные, провайдер, внешний AI и egress остаются вне
  области (AC-48); тесты используют только синтетические фикстуры.

## Откат

`alembic downgrade -1` удаляет таблицу, trigger, политики и гранты, затем
удаляет роль `CUSTOMER_STEWARD` (сначала mapping в `identity.user_roles`).
Read endpoint'ы и `generated.ts` откатываются вместе с кодом M2-01;
`GET /customers/{id}/profile` исчезает из контракта.
