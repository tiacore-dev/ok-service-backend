# ok-service-backend

Этот репозиторий использует документированную архитектуру и план перехода на чистую архитектуру.

## Документация

- [ARCHITECTURE.md](./ARCHITECTURE.md) - правила слоёв, зависимости и границы ответственности.
- [docs/clean-architecture-transition.md](./docs/clean-architecture-transition.md) - поэтапный план переезда.
- [docs/type-system-guidelines.md](./docs/type-system-guidelines.md) - правила типизации, чтобы не размазывать `cast` и `None`-проверки по коду.
- [docs/model-and-swagger-rules.md](./docs/model-and-swagger-rules.md) - правила построения request/response/filter моделей и swagger-контрактов.
- [docs/access-control-rules.md](./docs/access-control-rules.md) - правила прав доступа, ownership и тестового gate перед следующими срезами миграции.
- [docs/shift-report-bulk-create.md](./docs/shift-report-bulk-create.md) - транзакционное создание смен (одиночное и массовое), места работ `places` и `Idempotency-Key`.
- [docs/shift-report-browser-audit.md](./docs/shift-report-browser-audit.md) - идентификаторы браузера начала, завершения и редактирования смены.
- [docs/shift-report-import.md](./docs/shift-report-import.md) - `POST /shift_reports/import`: заполнение существующей смены работами и фактическим расходом в одной транзакции, ручной расход при правке, `Idempotency-Key` (OK-178/OK-180).
- [docs/shift-report-details-rules.md](./docs/shift-report-details-rules.md) - правила расчёта статистики и статуса `project_work` в ответах `shift_report_details`.
- [docs/shift-report-materials-rules.md](./docs/shift-report-materials-rules.md) - связь расхода с материалами спецификации, миграция и синхронизация.
- [docs/project-material-work-link.md](./docs/project-material-work-link.md) - связь материала спецификации с работой: PATCH-семантика `project_work`, запрет удаления связанной работы (`409`), конкурентность.
- [docs/project-work-statistics-cache.md](./docs/project-work-statistics-cache.md) - проектирование Redis-кэша агрегированной статистики по работам проекта.
- [docs/project-material-statistics-cache.md](./docs/project-material-statistics-cache.md) - Redis-кэш и контракт агрегированной статистики по материалам проекта.
- [docs/object-statistics.md](./docs/object-statistics.md) - контракт статистики приемок и выполнения работ по объекту.
- [docs/time-contract.md](./docs/time-contract.md) - единый контракт Unix timestamp в миллисекундах.
- [docs/attachments.md](./docs/attachments.md) - хранение, API, права и валидация вложений.
- [docs/templates.md](./docs/templates.md) - загрузка, CRUD и скачивание шаблонов из S3, типы и правила шаблона по умолчанию.
- [docs/template-data-contracts.md](./docs/template-data-contracts.md) - схемы печатных данных пяти типов, параметры периода и правила зарплатной ведомости и отчёта по объектам.
- [docs/template-generation-design.md](./docs/template-generation-design.md) - проект механизма генерации и справочника параметров по референсу другого сервиса; отличия от текущего API и вопросы до реализации.
- [docs/acceptances.md](./docs/acceptances.md) - сущности приёмок, связи с работами, CRUD API и права доступа.
- [docs/report-comments.md](./docs/report-comments.md) - ленты комментариев смен и приёмок, разрешения и вложения.
- [docs/project-status-rules.md](./docs/project-status-rules.md) - статусы спецификаций, переходы и ограничения смен/объектов.
- [docs/object-status-rules.md](./docs/object-status-rules.md) - значения статусов объектов и правило завершения объекта.
- [docs/place-deletion.md](./docs/place-deletion.md) - мягкое и жёсткое удаление мест работ, `409` при связанных данных, без каскада (OK-132).
- [docs/object-list-filters.md](./docs/object-list-filters.md) - фильтры `GET /objects/all`, включая множественный фильтр по прорабам `project_leader_ids`.
- [docs/project-specification-ai-parsing.md](./docs/project-specification-ai-parsing.md) - Kimi-парсинг документов спецификации, контракт JSON и план импорта.
- [docs/notification-api.md](./docs/notification-api.md) - HTTP API уведомлений, устройств и разрешений.
- [docs/notifications-data-model.md](./docs/notifications-data-model.md) - сохраняемые уведомления и персональное состояние просмотра.
- [docs/push-notifications.md](./docs/push-notifications.md) - целевая схема push-уведомлений через Firebase Cloud Messaging, фоновой доставки и хранения секретов.
- [docs/jwt-lifecycle.md](./docs/jwt-lifecycle.md) - серверные JWT-сессии, refresh rotation и требования к клиентам.
- [docs/api-keys.md](./docs/api-keys.md) - хранение API-ключей в виде хэшей, выпуск, аутентификация и миграция.

- [docs/leaves.md](./docs/leaves.md) - отсутствия: миллисекунды в аудите, отмена неначатых смен и мягкое удаление (OK-155).
- [docs/shift-standards.md](./docs/shift-standards.md) - поля стандарта смены, валидация, PATCH и миграция.
- [docs/work-category-hierarchy.md](./docs/work-category-hierarchy.md) - иерархия категорий работ через `parent_id`, защита от циклов и миграция.
- [docs/catalog-pagination.md](./docs/catalog-pagination.md) - пагинация, поиск и фильтр по категории в `GET /materials/all` и `GET /works/all`, поле `total`, имя материала каталога `material_name` в спецификации (OK-174).
- [docs/catalog-references.md](./docs/catalog-references.md) - компактные ссылки `work_info` / `material_info` / `project_work_info` / `project_material_info` в списках спецификаций, смен, норм и приёмок, права API-ключей и семантика имён (OK-184).
- [docs/material-category-hierarchy.md](./docs/material-category-hierarchy.md) - дерево категорий материалов, назначение категории материалу, `category_path` в поиске, правила удаления, блокировки и права API-ключей.
- [docs/work-price-consistency.md](./docs/work-price-consistency.md) - запрет новых активных дублей цен (`409`), разрешение действующей цены, конфликт цен в начислениях, аудит пересчёта и будущая миграция.
- [docs/work-price-availability.md](./docs/work-price-availability.md) - допустимые цены работ (`>= 0` и `-1`), запрет недоступных работ для категории исполнителя смены и поля доступности в API выбора работ.
- [docs/allowances.md](./docs/allowances.md) - справочник надбавок к ФОТ (OK-161), доступность по спецификациям, снимки в сменах, формулы, переход от `night_shift`/`extreme_conditions`; надбавки сотрудникам на период и автоматическое применение (OK-162).
- [docs/migration-testing.md](./docs/migration-testing.md) - политика тестов миграций Alembic: общий набор, когда нужен отдельный тест данных, необратимые downgrade.
- [docs/release-process.md](./docs/release-process.md) - автоматические production-релизы: SemVer из Conventional Commits, теги `vX.Y.Z`, GitHub Releases, первый релиз `1.0.0`, повторы и восстановление.

## Наблюдаемость

Прикладной логгер использует уровень `INFO` по умолчанию. Для временной
диагностики можно задать `LOG_LEVEL=DEBUG`; в production этот уровень не
рекомендуется, поскольку он включает технические детали.

Метрика `app_info{version=...}` показывает версию production-релиза
(`APP_VERSION` из образа `master`); локально и на dev/stage — `dev`.

Трассы передаются в Jaeger по OTLP/HTTP. При запуске сервисов в общей сети
`ok_network` дополнительные переменные не нужны: используется
`http://jaeger:4318/v1/traces`. При необходимости можно переопределить
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, `OTEL_SERVICE_NAME` и
`OTEL_EXPORTER_OTLP_TIMEOUT`.
