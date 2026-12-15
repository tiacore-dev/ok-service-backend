# Статистика выполнения работ по объекту

## API

`GET /objects/{object_id}/get-stat`

Метод возвращает `total` и сводные показатели по каждому неудалённому проекту.

Подробный вариант доступен через `GET /objects/{object_id}/get-stat-details`.
Он возвращает ту же структуру `total/projects`, но `stats` каждого проекта и
`total` представлены словарём с ключами `work_id` и детальными показателями,
как в `GET /projects/{project_id}/get-stat`.

Сводные и детальные ответы используют разные модели проектов:

| Маршрут | `total` | `projects[].stats` | Материалы |
| --- | --- | --- | --- |
| `/objects/{object_id}/get-stat` | Сводные показатели | Сводные показатели | `material_totals` — сводка; `projects[].material_stats` — словарь `material_id` |
| `/objects/{object_id}/get-stat-details` | Словарь `work_id` | Словарь `work_id` | `material_totals` и `projects[].material_stats` — словари `material_id` |
| `/project-leaders/{project_leader_id}/get-stat` | Сводные показатели | Сводные показатели | Как у сводки объекта |
| `/project-leaders/{project_leader_id}/get-stat-details` | Словарь `work_id` | Словарь `work_id` | Как у детализации объекта |

Детальные показатели работ содержат `project_work_name`, материалов —
`material_name`. Сериализация сохраняет ключи ID, нули и `null`, пустые
словари детализации возвращает как `{}`. В сводке без проектов пустой
`total` остаётся `{}`; `material_totals` содержит нулевые суммы.
Общее поле `NestedMap` сериализует словари локально для каждого вызова;
Swagger описывает их через `additionalProperties` со ссылкой на модель
элемента. Коллекционный `/objects/get-stat` сохраняет плоскую сводку
в `total`, `objects[].stats` и полях `material_totals`.

Метод доступен аутентифицированным пользователям, кроме роли `user`. В ответе
возвращаются общий итог по объекту и статистика каждого неудалённого проекта
объекта:

```json
{
  "msg": "Object stats fetched successfully",
  "stats": {
    "total": {"project_work_quantity": 100, "presented_quantity": 40},
    "projects": [
      {"project_id": "uuid", "name": "Проект 1", "stats": {}}
    ]
  }
}
```

## ФОТ уровня смены

Сводные показатели (`get-stat` объекта и прораба, коллекция объектов) и ключ
`payroll` в `GET /projects/{project_id}/get-stat` содержат
`shift_report_payroll_base_summ`, `shift_report_allowances_percentage_summ`,
`shift_report_allowances_fixed_summ`, `shift_report_allowances_summ`,
`shift_report_payroll_summ` по согласованным неудалённым сменам. В словарях
`work_id` этих полей нет: надбавки относятся к смене, не к работе.
Подробно: [allowances.md](./allowances.md#статистика-и-шаблоны).

## Показатели

Статистика проектного метода `GET /projects/{project_id}/get-stat` группируется
по `work_id` и дополнительно содержит:

- `presented_quantity`, `presented_summ` — сумма количества и стоимости всех
  существующих строк `work_acceptance_relations` проекта;
- `accepted_quantity`, `accepted_summ` — сумма количества и стоимости тех же
  связей для приемок со статусом `documents_signed`.

Стоимость каждой связи считается как `quantity × price` соответствующей строки
`project_works`, сопоставленной по `project_id` и `work_id`. Если цена не
задана, сумма получается `null` при отсутствии вычислимой суммы. Нулевые или
отсутствующие acceptance-показатели возвращаются как `null`.

Текущая версия учитывает все существующие приемки и связи: удалённые записи,
отменённые приемки и повторные приемки пока отдельно не исключаются. Это
временное правило и может быть изменено без изменения структуры ответа.

Показатели плана и сменных отчётов сохраняют прежние правила: план берётся из
`project_works`, а факт — из подписанных и неудалённых сменных отчётов.

Объектный метод исключает проекты с `deleted = true`. `total` является суммой
показателей всех включённых проектов; если ни один проект не имеет значения
показателя, в итоге возвращается `null`.

При изменении, создании или удалении приемки либо связи с работой кэш
статистики соответствующего проекта пересчитывается.

## Статистика по прорабу

## Коллекционная статистика

Для экранов со списком всех объектов и всех прорабов доступны:

- `GET /objects/get-stat`;
- `GET /project-leaders/get-stat`.

Оба метода доступны ролям `admin`, `manager` и `project-leader`. Для JWT и
API-key запросов используются отдельные права с точными маршрутами.

Поддерживаются параметры `offset` (по умолчанию `0`), `limit` (по умолчанию
`10`) и `search`. Поиск объектов выполняется по имени, поиск прорабов — по
`login` или `name`. В ответе `total` — итог по всем найденным сущностям,
`total_count` — их количество до пагинации.

Удалённые объекты не возвращаются. В список прорабов входят все неудалённые
пользователи с ролью `project-leader`, в том числе без назначенных проектов.
Для каждого прораба возвращаются `user_id`, `login`, `name` и список проектов.

Статистика коллекционного метода `GET /project-leaders/get-stat` является
отдельным фактическим агрегатором и не использует `work_acceptance_relations`.
Для каждого проекта возвращаются:

- `shift_report_details_quantity`;
- `shift_report_details_summ` — база ФОТ: все строки работ смен;
- `shift_report_details_summ_by_estimate`;
- `shift_report_allowances_percentage_summ`, `shift_report_allowances_fixed_summ`,
  `shift_report_allowances_summ` — надбавки уровня смены (только у смен со
  строками работ), месяц — по `date` смены;
- `shift_report_payroll_summ` = `shift_report_details_summ` +
  `shift_report_allowances_summ`.

В расчёт входят только детали сменных отчётов, для которых
`shift_reports.deleted = false` и `shift_reports.signed = true`. Параметры
`date_from` и `date_to` фильтруют `shift_reports.date` включительно и задаются
в Unix milliseconds. Параметр `project_leader_ids` можно передавать несколько
раз для выборки конкретных прорабов. Фактические данные группируются по
календарным месяцам в часовом поясе `Asia/Novosibirsk`; `date_from` и `date_to`
ограничивают набор учитываемых
сменных отчётов. Ключ месяца имеет формат `YYYY-MM`, например `2025-01`.

Помесячные словари возвращаются в `total`, `project_leaders[].stats` и
`project_leaders[].projects[].stats`. Каждый месяц содержит все показатели
фактической статистики. Для диапазона с 01.01.2025 по 31.12.2025 в ответе будут
все месяцы с `2025-01` по `2025-12`, включая месяцы с нулевыми значениями.

Материалы также возвращаются помесячно: `material_totals`,
`project_leaders[].material_stats` и
`project_leaders[].projects[].material_stats` содержат словари `YYYY-MM` с
полями `shift_report_material_quantity` и
`shift_report_material_summ_by_estimate`. Если расчёт не содержит месяцев,
помесячный словарь возвращается как `{}`. Модели ответа сохраняют уровень
месяца и нулевые значения при сериализации.
В Swagger словарь месяцев описывается как `type: object` с
`additionalProperties`, ссылающимся на модель показателей одного месяца;
буквального свойства `*` нет. Обход месяцев при сериализации использует
только локальное состояние вызова, в том числе при одновременных запросах.

Пример фрагмента ответа:

```json
{
  "total": {
    "2025-01": {
      "shift_report_details_quantity": 10,
      "shift_report_details_summ": 1000,
      "shift_report_details_summ_by_estimate": 1200
    }
  },
  "project_leaders": [
    {
      "user_id": "uuid",
      "login": "leader",
      "name": "Прораб",
      "stats": {"2025-01": {
        "shift_report_details_quantity": 10,
        "shift_report_details_summ": 1000,
        "shift_report_details_summ_by_estimate": 1200
      }},
      "projects": [
        {"project_id": "uuid", "name": "Проект 1", "stats": {"2025-01": {
          "shift_report_details_quantity": 10,
          "shift_report_details_summ": 1000,
          "shift_report_details_summ_by_estimate": 1200
        }}}
      ]
    }
  ]
}
```

Для статистики по прорабу используются отдельные маршруты:

- `GET /project-leaders/{project_leader_id}/get-stat` — общий итог и сводка по
  каждому неудалённому проекту прораба;
- `GET /project-leaders/{project_leader_id}/get-stat-details` — общий итог и
  проекты с детализацией по `work_id`.

Прораб определяется значением `projects.project_leader`. Один проект может быть
назначен только одному прорабу. Если у пользователя нет проектов, методы
возвращают пустые `total` и `projects` без ошибки.

`admin` и `manager` могут запрашивать статистику любого прораба. Роль
`project-leader` может запрашивать только собственную статистику; остальные
роли получают `403`.
