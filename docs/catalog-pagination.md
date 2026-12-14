# Пагинация каталогов материалов и работ (OK-174)

## Эндпоинты

| Эндпоинт | Параметры запроса |
|---|---|
| `GET /materials/all` | `offset`, `limit`, `name`, `category_id`, `measurement_unit`, `deleted`, `sort_by`, `sort_order` |
| `GET /works/all` | `offset`, `limit`, `name`, `category`, `measurement_unit`, `deleted`, `shift_report`, `sort_by`, `sort_order` |

- `offset` — целое `>= 0`, по умолчанию `0`.
- `limit` — целое `>= 1`, по умолчанию `1000` (как и раньше).
- `name` — поиск подстроки без учёта регистра (`ILIKE '%name%'`).
  Для работ раньше было точное совпадение.
- `category_id` (материалы) / `category` (работы) — UUID категории,
  назначенной **напрямую**. Дочерние категории не включаются.
  Строка `null` (ровно так, OK-188) — только записи без категории
  (`IS NULL`). Без параметра — фильтра по категории нет.
- `deleted` — `true`/`false`; без параметра — все записи.
- `sort_by` — поле модели (`created_at` по умолчанию, `name` и др.);
  `sort_order` — `asc`/`desc` (по умолчанию: материалы `desc`, работы `asc`).
- Неверные значения (`limit=0`, `offset=-1`, нечисло, не-UUID и не `null`) — `400`.

## Правила

1. Все фильтры и поиск применяются в SQL **до** `offset`/`limit`, по всему каталогу.
2. Порядок детерминирован: после `sort_by` всегда идёт первичный ключ
   (`material_id` / `work_id`). Страницы не теряют и не повторяют записи
   при равных именах или датах, пока каталог не меняется.
3. `total` — число записей под теми же фильтрами без `offset`/`limit`.
   Следующая страница есть, пока `offset + limit < total`.
4. Запрос без параметров работает как раньше: до 1000 записей; `total`
   показывает, есть ли ещё.

## Ответ

`GET /materials/all?category_id=6f1c…&name=труба&limit=10&offset=10`

```json
{
  "msg": "Materials found successfully",
  "total": 12,
  "materials": [
    {
      "material_id": "0b7e…",
      "name": "Труба ПНД 32",
      "measurement_unit": {"measurement_unit_id": "…", "name": "м"},
      "created_at": 1765400000000,
      "created_by": "…",
      "deleted": false,
      "category_id": "6f1c…",
      "category_path": [{"id": "6f1c…", "name": "Трубы"}]
    }
  ]
}
```

`GET /works/all?category=9a2d…&limit=10&offset=0` — так же, ключ `works`
и поле `total`.

## Имя материала в спецификации

`GET /project_materials/all` и `GET /project_materials/{id}/view` отдают
`material_name` — имя материала из каталога. Фронтенду не нужно загружать
каталог для подписи.

- `material` — UUID материала каталога (как раньше).
- `material_name` — имя в каталоге. Мягко удалённый материал тоже отдаёт имя:
  ссылка историческая. Жёсткое удаление материала удаляет и строки
  спецификации (`ON DELETE CASCADE`), поэтому висячих ссылок нет; `null`
  возможен только теоретически.
- `project_material_name` — своё имя строки в спецификации, может быть `null`.

```json
{
  "project_material_id": "c41a…",
  "project_material_name": "Кабель по спецификации",
  "project": "…",
  "material": "5d0e…",
  "material_name": "Кабель ВВГнг 3x2.5",
  "quantity": 3.0,
  "price": 10.0,
  "summ": null,
  "project_work": null,
  "created_by": "…",
  "created_at": 1765400000000
}
```

Имена берутся одним `IN`-запросом на страницу спецификации (без N+1).

## Известные ограничения

- `GET /measurement_units/all` пагинирует по `offset`/`limit` (по умолчанию
  1000, сортировка по `name`), но не отдаёт `total`. Порядок теперь тоже
  стабилен. Справочник маленький; `total` не добавлен в рамках OK-174.
