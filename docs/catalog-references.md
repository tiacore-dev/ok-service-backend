# Компактные ссылки на каталог в ответах (OK-184)

Списки и карточки спецификаций, смен, норм и приёмок отдают краткие данные
связанных работ и материалов. Фронтенду не нужно грузить каталоги целиком
и держать карту `UUID → сущность`.

Все изменения аддитивные: старые поля и их типы не менялись. UUID-поля
(`work`, `material`, `project_work`, `project_material`, `work_id`)
остаются строками.

## Общие схемы

### `WorkInfo` / `MaterialInfo`

```json
{
  "id": "uuid",
  "name": "Текущее имя в каталоге",
  "measurement_unit": {"id": "uuid", "name": "м"},
  "category_path": [
    {"id": "uuid", "name": "Корневая категория"},
    {"id": "uuid", "name": "Дочерняя категория"}
  ]
}
```

- `measurement_unit` — `null`, если единица не задана. Поля `short_name`
  нет: в `measurement_units` его нет, есть только `name`.
- `category_path` — от корня к листу. Без категории — `[]`.
  Удалённые мягко категории остаются в пути. Цикл в данных не зацикливает
  запрос.
- Мягко удалённая работа или материал отдаётся как обычно: ссылка
  историческая. Флага `deleted` в ссылке нет.
- Цен, сумм, аудита (`created_by`, `created_at`) и других связей нет.

### `ProjectWorkInfo`

```json
{
  "project_work_id": "uuid",
  "project_work_name": "Имя работы в спецификации или null",
  "work": "uuid работы каталога",
  "work_info": { "...WorkInfo" }
}
```

### `ProjectMaterialInfo`

```json
{
  "project_material_id": "uuid",
  "project_material_name": "Имя материала в спецификации или null",
  "material": "uuid материала каталога",
  "planned_quantity": 7.0,
  "project_work": "uuid или null",
  "material_info": { "...MaterialInfo" }
}
```

`planned_quantity` — плановое количество строки спецификации. Это не расход
смены: фактический расход остаётся в `quantity` самой записи
`shift_report_materials`. Цены и суммы спецификации сюда не входят.

## Новые поля по эндпоинтам

| Эндпоинт | Новые поля |
|---|---|
| `GET /project_works/all`, `GET /project_works/{id}/view` | `work_info` |
| `GET /project_materials/all`, `GET /project_materials/{id}/view` | `material_info`, `project_work_info` |
| `GET /work_material_relations/all`, `GET /work_material_relations/{id}/view` | `work_info`, `material_info` |
| `GET /shift_report_details/all`, `POST /shift_report_details/all-by-reports`, `GET /shift_report_details/{id}/view` | `work_info` |
| `GET /shift_report_materials/all`, `GET /shift_report_materials/{id}/view` | `project_material_info` |
| `GET /work-acceptance-relations/all`, `GET /work-acceptance-relations/{id}/view` | `work_info` |

Карточки `/view` используют те же модели ответа, что и списки, поэтому поля
в них те же. Другие эндпоинты не менялись.

## Когда приходит `null`

- Ссылки нет: `project_work: null` даёт `project_work_info: null`.
- Записи нет. Внешние ключи не дают висячих ссылок, так что это
  теоретический случай. Сама строка ответа всё равно возвращается со всеми
  своими полями.
- Нет доступа у API-ключа. С JWT ссылки видны всем, кто вошёл в систему,
  как и сами каталоги. API-ключ видит ссылку, только если у него есть право
  на список нужного каталога:

| Поле | Право ключа |
|---|---|
| `work_info` (в том числе вложенный) | `GET /works/all` |
| `material_info` (в том числе вложенный) | `GET /materials/all` |
| `project_work_info` | `GET /project_works/all` |
| `project_material_info` | `GET /project_materials/all` |

Новых прав нет, назначения прав не менялись.

## Имена: каталог и спецификация

- `work_info.name` / `material_info.name` — **текущее** имя в каталоге.
  После переименования в каталоге там будет новое имя.
- `project_work_name`, `project_material_name`, `project_work.name` в
  деталях смены — свои имена строк спецификации. Каталог их не
  перезаписывает.
- Снимков истории нет: в старой смене каталожное имя показывается
  текущим, а не тем, что было на дату смены.
- Старые поля `material_name` и `measurement_unit` (строка) в
  `project_materials` остаются как были.

## Запросы

Ссылки собираются пакетно для всей страницы: не больше 6 запросов (7 с
API-ключом), сколько бы строк ни было: строки спецификации работ, строки
спецификации материалов, работы с единицами, путь категорий работ, материалы
с единицами, путь категорий материалов (каждый запрос — только если
нужен). Пагинация, фильтры, сортировка не менялись: ссылки добавляются уже
к выбранной странице.

## Пример

`GET /project_materials/all?project=…`

```json
{
  "msg": "Project materials found successfully",
  "project_materials": [
    {
      "project_material_id": "c41a…",
      "project_material_name": "Кабель по спецификации",
      "project": "…",
      "material": "5d0e…",
      "material_name": "Кабель ВВГнг 3x2.5",
      "measurement_unit": "м",
      "material_info": {
        "id": "5d0e…",
        "name": "Кабель ВВГнг 3x2.5",
        "measurement_unit": {"id": "…", "name": "м"},
        "category_path": [
          {"id": "…", "name": "Электрика"},
          {"id": "…", "name": "Кабели"}
        ]
      },
      "project_work": "7b21…",
      "project_work_info": {
        "project_work_id": "7b21…",
        "project_work_name": "Прокладка кабеля",
        "work": "a9f0…",
        "work_info": {
          "id": "a9f0…",
          "name": "Прокладка кабеля в лотке",
          "measurement_unit": {"id": "…", "name": "м"},
          "category_path": []
        }
      },
      "quantity": 7.0,
      "price": 120.0,
      "summ": 840.0,
      "created_by": "…",
      "created_at": 1765400000000
    }
  ]
}
```

`GET /shift_report_materials/all?shift_report=…`

```json
{
  "shift_report_material_id": "…",
  "shift_report": "…",
  "project_material": "c41a…",
  "project_material_info": {
    "project_material_id": "c41a…",
    "project_material_name": "Кабель по спецификации",
    "material": "5d0e…",
    "planned_quantity": 7.0,
    "project_work": "7b21…",
    "material_info": { "...MaterialInfo" }
  },
  "quantity": 1.5,
  "shift_report_detail": "…",
  "created_by": "…",
  "created_at": 1765400000000
}
```
