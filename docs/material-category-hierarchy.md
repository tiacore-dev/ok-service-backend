# Иерархия категорий материалов (OK-164)

Категории материалов образуют дерево через самоссылку
`material_categories.parent_id`. Материал может относиться к одной категории
или ни к одной (`materials.category_id`). Реализация повторяет
[иерархию категорий работ](./work-category-hierarchy.md), но без её
ограничения на конкурентные переносы (см. «Конкурентность»).

## Модель данных

`material_categories`:

| Поле | Тип | Описание |
|---|---|---|
| `material_category_id` | UUID, PK | |
| `name` | строка, NOT NULL | без пробелов по краям, не пустая |
| `created_at` | bigint | Unix ms (UTC) |
| `created_by` | UUID, FK `users` | автор |
| `deleted` | bool | мягкое удаление |
| `parent_id` | UUID, FK на себя, NULL | `NULL` — корень; индекс `ix_material_categories_parent_id` |

`materials.category_id` — UUID, NULL, FK на `material_categories`, индекс
`ix_materials_category_id`.

- Глубина не ограничена.
- Оба FK без `ON DELETE`: удаление категории никогда не каскадируется ни на
  дочерние категории, ни на материалы.
- Путь категории не хранится: он строится при чтении, поэтому переименование
  и перенос сразу видны во всех путях потомков и материалов.

## Миграция

Ревизия `20261209120000` (после `20261208120000`, OK-156):

- создаёт `material_categories`, индекс `parent_id`;
- добавляет `materials.category_id` с FK и индексом; существующие материалы
  остаются без категории (`NULL`), их ID, единицы измерения и связи не
  меняются;
- регистрирует шесть типов прав API-ключей (`ON CONFLICT DO NOTHING`), никому
  их не выдавая.

Downgrade удаляет типы прав (и их выдачи ключам), колонку
`materials.category_id` и таблицу категорий — назначения категорий теряются,
сами материалы сохраняются.

## API категорий

Все ответы в формате `/work_categories`. Чтение — любой аутентифицированный
пользователь; изменение — только администратор (`admin_required`), как у
категорий работ.

| Метод и путь | Тело / параметры | Ответ |
|---|---|---|
| `POST /material_categories/add` | `name`, `parent_id?` | `{msg, material_category_id}` |
| `GET /material_categories/{id}/view` | | `{msg, material_category}` |
| `GET /material_categories/all` | `offset`, `limit` (1000), `sort_by` (`created_at`), `sort_order` (`desc`), `name` (подстрока, без учёта регистра), `deleted` | `{msg, material_categories: [...]}` |
| `PATCH /material_categories/{id}/edit` | `name?`, `parent_id?` | `{msg, material_category_id}` |
| `PATCH /material_categories/{id}/delete/soft` | | `{msg, material_category_id}` |
| `DELETE /material_categories/{id}/delete/hard` | | `{msg, material_category_id}` |

Список отдаёт плоский массив; дерево фронтенд строит по `parent_id`.

### Создание

```http
POST /material_categories/add
{"name": "Электрика"}
→ 200 {"msg": "New material category added successfully",
       "material_category_id": "6f1c0a52-7a4e-4c39-9f7e-0b8c5a2d1e10"}

POST /material_categories/add
{"name": "Кабель", "parent_id": "6f1c0a52-7a4e-4c39-9f7e-0b8c5a2d1e10"}
```

`parent_id` отсутствует или `null` — корневая категория.

### Просмотр

```http
GET /material_categories/9d2b.../view
→ 200 {"msg": "Material category found successfully",
       "material_category": {
         "material_category_id": "9d2b...",
         "name": "Кабель",
         "parent_id": "6f1c0a52-7a4e-4c39-9f7e-0b8c5a2d1e10",
         "created_by": "a1e3...",
         "created_at": 1765190400000,
         "deleted": false}}
```

### Переименование и перенос (`PATCH .../edit`)

| `parent_id` в теле | Поведение |
|---|---|
| ключа нет | родитель не меняется |
| `null` | перенос в корень |
| UUID | перенос под указанную категорию |

```http
PATCH /material_categories/9d2b.../edit
{"name": "Кабель и провод"}            // только переименование
{"parent_id": "0c77..."}                // только перенос ветки
{"parent_id": null}                     // в корень
{"name": "Провод", "parent_id": null}   // оба сразу
→ 200 {"msg": "Material category edited successfully", "material_category_id": "9d2b..."}
```

Перенос сдвигает всю ветку: потомки и материалы остаются привязаны к своим
категориям, меняются только их пути. Пустое тело или пустой `name` — `400`.
Восстановление удалённой категории и поле `deleted` в `edit` не поддерживаются.

## Валидация и ошибки

| Ситуация | Код | `msg` |
|---|---|---|
| категория — родитель самой себя | 400 | `Material category cannot be its own parent.` |
| родитель — потомок категории (прямой или косвенный цикл) | 400 | `Parent assignment would create a circular reference.` |
| родитель не существует | 400 | `Parent material category not found.` |
| родитель мягко удалён | 400 | `Parent material category is deleted.` |
| пустое или пробельное `name` | 400 | `Material category name must be a non-empty string.` / `Bad request, invalid data.` |
| некорректный UUID в пути | 400 | `Invalid UUID format` |
| некорректный UUID в теле | 400 | `{"error": {"parent_id": ["Not a valid UUID."]}}` |
| категория не найдена | 404 | `Material category not found` |
| удаление непустой категории | 409 | `Material category is not empty: it has child categories and materials. Move them to another category first.` |
| не администратор | 403 | `Forbidden` |

## Удаление

Категорию можно удалить (мягко или жёстко), только если она пуста:

- нет дочерних категорий, **включая мягко удалённые**;
- нет материалов, **включая мягко удалённые**.

Мягко удалённые записи по-прежнему ссылаются на категорию (исторические
ссылки сохраняются), поэтому считаются содержимым. Ничего не удаляется,
не переносится в корень и не отвязывается автоматически: сначала явно
перенесите дочерние категории (`PATCH .../edit`) и материалы
(`PATCH /materials/{id}/edit` с `category_id`), затем удаляйте. В категорию,
которая мягко удалена, нельзя ни добавить подкатегорию, ни назначить материал.

## Материалы

### Назначение категории

`POST /materials/add` и `PATCH /materials/{id}/edit` принимают `category_id`:

| `category_id` в `edit` | Поведение |
|---|---|
| ключа нет | категория не меняется |
| `null` | категория снимается |
| UUID | назначается указанная категория (любого уровня) |

```http
POST /materials/add
{"name": "ВВГнг 3x2.5", "measurement_unit": "b0c4...", "category_id": "9d2b..."}

PATCH /materials/5e10.../edit
{"category_id": "0c77..."}   // перенос
{"category_id": null}        // снять категорию
{"name": "ВВГнг-LS 3x2.5"}   // категория сохраняется
```

Несуществующая или мягко удалённая категория — `400`
(`Material category not found.` / `Material category is deleted.`),
некорректный UUID — `400`. ID материала, единица измерения, цены и связи
со спецификациями, работами и сменами не меняются.

### Ответ: `category_id` и `category_path`

`GET /materials/{id}/view` и `GET /materials/all` возвращают у каждого
материала два новых поля:

```json
{
  "material_id": "5e10...",
  "name": "ВВГнг 3x2.5",
  "measurement_unit": {"measurement_unit_id": "b0c4...", "name": "м"},
  "created_by": "a1e3...",
  "created_at": 1765190400000,
  "deleted": false,
  "category_id": "9d2b...",
  "category_path": [
    {"id": "6f1c...", "name": "Электрика"},
    {"id": "0c77...", "name": "Кабельная продукция"},
    {"id": "9d2b...", "name": "Кабель"}
  ]
}
```

- `category_path` упорядочен от корня к назначенной категории; последний
  элемент — сама категория материала.
- Без категории: `"category_id": null, "category_path": []`.
- Мягко удалённой категории в пути быть не может: удалить можно только
  пустую категорию, а назначить материал или подкатегорию в удалённую нельзя.

### Поиск и фильтрация

`GET /materials/all` — прежние параметры без изменений (`name` — подстрока без
учёта регистра, `measurement_unit`, `deleted`, `offset`, `limit`, `sort_by`,
`sort_order`) плюс:

- `category_id` — материалы, **непосредственно** назначенные этой категории
  (без подкатегорий). Некорректный UUID — `400`.

```http
GET /materials/all?name=кабель&category_id=9d2b...&offset=0&limit=50
```

Фильтр применяется в SQL до пагинации. Пути всех материалов страницы
строятся одним рекурсивным запросом (без N+1): на страницу приходится ровно
два запроса к материалам и категориям независимо от числа материалов и
глубины дерева.

## Алгоритм иерархии

Пути и цепочка предков читаются одним рекурсивным CTE
(`material_category_paths`). Каждая ветка CTE хранит массив посещённых ID
и не заходит в уже посещённую категорию, поэтому запрос завершается даже на
повреждённых данных с циклом.

Проверка родителя (`ensure_valid_parent`): сам себе родитель → родитель
существует → родитель не удалён → категории нет в цепочке
«родитель и его предки».

## Конкурентность

Все изменения дерева (создание, переименование, перенос, мягкое и жёсткое
удаление) и любое изменение `materials.category_id` берут транзакционную
advisory-блокировку `material_categories:tree`
(`pg_advisory_xact_lock(hashtextextended(...))`). Проверка и запись идут в
одной транзакции под этой блокировкой, освобождение — при commit/rollback.
Поэтому:

- встречные переносы (A под B и B под A) выполняются по очереди: второй
  видит результат первого и получает `400`;
- удаление и одновременное назначение материала или создание подкатегории
  выполняются по очереди: либо удаление проходит, и второй запрос получает
  `400`, либо назначение/создание проходит, и удаление получает `409`.

Блокировка глобальная для каталога материалов; операции администраторские и
редкие, поэтому сериализация допустима. Изменения материала без смены
категории её не берут.

## Права API-ключей

Новые типы прав (выдаются ключам только явно, существующим ключам не
назначаются ни миграцией, ни бутстрапом):

| Код | Описание |
|---|---|
| `material-categories-create` | `POST /material_categories/add` |
| `material-categories-list` | `GET /material_categories/all` |
| `material-categories-view` | `GET /material_categories/{material_category_id}/view` |
| `material-categories-edit` | `PATCH /material_categories/{material_category_id}/edit` |
| `material-categories-delete-soft` | `PATCH /material_categories/{material_category_id}/delete/soft` |
| `material-categories-delete-hard` | `DELETE /material_categories/{material_category_id}/delete/hard` |

Назначение категории материалу идёт через существующие права
`materials-create` / `materials-edit`.

## Обратная совместимость

- Запросы к `/materials/*` без `category_id` работают как раньше.
- В ответы материалов добавлены поля `category_id` и `category_path`;
  существующие поля не менялись.
- `PATCH /materials/{id}/edit` без `category_id` не трогает категорию.
