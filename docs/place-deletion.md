# Удаление мест работ (OK-132)

Права не менялись: оба эндпоинта только для `admin`.

## `PATCH /places/{place_id}/delete/soft`

Ставит `deleted = true`. Если место есть в `project_place_relations` или
`shift_place_relations` — `409`, `{"msg": "Place is used by a project or shift"}`.
Вложения места мягкому удалению не мешают.

## `DELETE /places/{place_id}/delete/hard`

Удаляет строку `places`. Каскада нет: ссылки на место из
`project_place_relations`, `shift_place_relations` и `place_attachments`
(внешние ключи без `ON DELETE`) не удаляются.

| Ситуация | Ответ |
|---|---|
| место без ссылок | `200`, место удалено |
| есть хотя бы одна ссылка | `409`, `{"msg": "Cannot delete place: dependent data exists."}` |
| места нет | `404` |

При `409` транзакция откатывается, место и все связанные строки остаются без
изменений, следующие запросы работают как обычно. Нарушение внешнего ключа
ловится как `IntegrityError` и переводится в `409`, поэтому гонка с
параллельным созданием связи тоже даёт `409`, а не `500`.

Тесты: `tests/test_place_hard_delete_postgres.py` (PostgreSQL).
