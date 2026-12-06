# ADR-008 — Relevance v2: reassessment и human override

- Статус: accepted (дефолты D-M2-04/D-M2-05/D-M2-07/D-M2-08 подтверждены owner 2026-12-05)
- Дата: 2026-12-06
- Реализация: M2-05 (reassessment), миграция `0016_relevance_v2`; M2-06 (human override)
- Инварианты: INV-18, AC-34, AC-40, AC-41, AC-46

## Контекст

M1 пересчитывал релевантность пакетно как migrator и не знал об одобренных
profile/PIR/inventory-ревизиях. В M2 контекст клиента стал версионированным и
требует независимого одобрения, поэтому лента не может незаметно меняться
после каждого одобрения: аналитик должен увидеть, что контекст изменился, и
запустить пересчёт явно.

## Решение

1. **Только явный endpoint.** `POST /matches/{match_id}/reassess` с
   `expected_revision` создаёт одну новую immutable системную ревизию
   `match_revisions` (`actor='system'`, `rule_version='relevance-v2'`). Никаких
   фоновых worker'ов, cron'ов и авто-пересчёта после одобрения. Лента и detail
   обновляются только после успешного вызова.

2. **CAS вместо CLI-блокировки.** Строка `matches` берётся `FOR UPDATE`, затем
   сравнивается `expected_revision` с номером головной ревизии. Несовпадение —
   `409`; повторный вызов с тем же ключом — no-op без новой ревизии.

3. **Ключ v2 (D-M2-07).**
   `report_revision_id + approved profile_revision_id + approved pir_revision_id
   + approved inventory_revision_id + rule_version`. Digest покрывает ключ,
   outcome, факторы и метаданные report-ревизии. Одобренной считается ревизия,
   у которой `APPROVED`-решение относится к текущей голове сущности (та же
   семантика, что в `approval_service`). Для неполного v2-контекста
   `profile_revision_id` может быть NULL: неодобренная ревизия не выдаётся за
   одобренную. PIR/inventory-колонки nullable: v1-строки не переписываются.

4. **Неполный контекст никогда не NO_MATCH (AC-40).** Если хотя бы одной
   одобренной ревизии нет, outcome принудительно `UNKNOWN`, все факторы
   переводятся в `UNKNOWN`, запись попадает в needs-context. Это продолжение
   трёхзначной логики M1.

5. **Effective revision.** `matches.effective_revision_id` — указатель на
   ревизию, которую читают лента и detail (`COALESCE(effective, current)`).
   M2-05 выставляет его на системную v2-ревизию; M2-06 будет держать human
   override, пока его входной контекст совпадает с текущим, и помечать stale
   при смене контекста.

6. **Human override — отдельный тикет (M2-06).** Схема `0016` уже содержит
   `pir_revision_id`, `inventory_revision_id`, `overrides_revision_id`
   (self-FK), `effective_revision_id` и CHECK `actor IN ('system','human')`.
   M2-05 не создаёт human-ревизий и не мутирует их.

7. **Порядок и digest.** Для inventory порядок секций не семантичен, поэтому
   digest считается по канонически упорядоченным `(name, scope)`; перестановка
   не создаёт ревизию, реальное изменение поля — создаёт. Списки ревизий и
   history читают только метаданные (без полного JSONB), ответы сжимаются gzip.

8. **Аудит.** Успешный reassessment пишет `MATCH_REASSESS` с `correlation_id`
   и автором запроса; no-op не пишет дубликат. `GET /matches/{match_id}/revisions`
   отдаёт полную историю match-ревизий (нужна M2-06).

## Последствия

- v1-ревизии остаются читаемыми и не переписываются. `downgrade -1` снимает
  новые колонки/CHECK/политики/гранты и восстанавливает feed-функцию. Схема v1
  не представляет v2-контекст, поэтому rollback **отказывается работать**, если
  в `match_revisions` есть `rule_version='relevance-v2'`: оператор сначала
  экспортирует/удаляет v2-ревизии и зависимые analyses. Immutable-строки не
  переписываются, PIR/inventory provenance не теряется молча.
- App-роль получает INSERT на match-таблицы и column-level UPDATE только на
  два указателя `matches`; UPDATE/DELETE immutable-ревизий остаются запрещены.
- Helper-функции `relevance.match_tenant(uuid)` и
  `intelligence.authorized_latest_report(uuid)` создаются миграцией `0017`,
  поэтому БД, уже стоящая на `0016`, получает их обычным `upgrade head`.
- Отказ rollback при наличии v2-данных — осознанное решение под AC-44; для
  production rollback нужен waiver owner и процедура архивации/очистки v2.
- Тесты обязаны покрывать no-op, stale CAS, cross-customer, audit correlation и
  независимость digest от порядка несемантичных элементов.
