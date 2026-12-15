import logging
from decimal import Decimal

from sqlalchemy import bindparam, inspect, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm.attributes import flag_modified

from app.database.managers.abstract_manager import BaseDBManager
from app.database.managers.project_material_matching import validate_shift_material_record
from app.database.models import (
    Acceptances,
    AcceptanceStatusHistory,
    MaterialCategories,
    Materials,
    MeasurementUnits,
    Objects,
    ProjectMaterials,
    Projects,
    ProjectWorks,
    ShiftReportMaterials,
    WorkAcceptanceRelations,
    WorkMaterialRelations,
    Works,
)
from app.domain.project_materials.policies import (
    ensure_project_material_identity_unchanged,
    ensure_project_work_in_project,
)
from app.domain.material_categories import (
    MaterialCategoryNotEmptyError,
    ensure_valid_parent,
)
from app.domain.materials import MaterialValidationError
from app.domain.work_acceptance_relations import WorkAcceptanceQuantityExceededError

logger = logging.getLogger("ok_service")

# Root-first path of every requested category. The ``visited`` array stops the
# walk on a repeated id, so corrupted cyclic data still terminates.
def _category_paths_sql(table, pk):
    # table/pk are module constants, never user input.
    return text(
        f"""
        WITH RECURSIVE lineage(start_id, category_id, name, parent_id, depth, visited) AS (
            SELECT c.{pk}, c.{pk}, c.name, c.parent_id, 0, ARRAY[c.{pk}]
            FROM {table} c
            WHERE c.{pk} = ANY(:ids)
            UNION ALL
            SELECT l.start_id, p.{pk}, p.name, p.parent_id, l.depth + 1,
                   l.visited || p.{pk}
            FROM lineage l
            JOIN {table} p ON p.{pk} = l.parent_id
            WHERE p.{pk} <> ALL(l.visited)
        )
        SELECT start_id, category_id, name FROM lineage ORDER BY start_id, depth DESC
        """
    ).bindparams(bindparam("ids", type_=ARRAY(UUID(as_uuid=True))))


_CATEGORY_PATHS_SQL = _category_paths_sql("material_categories", "material_category_id")
_WORK_CATEGORY_PATHS_SQL = _category_paths_sql("work_categories", "work_category_id")


def _category_paths(session, sql, category_ids):
    ids = list({item for item in category_ids if item is not None})
    if not ids:
        return {}
    paths = {}
    for start_id, category_id, name in session.execute(sql, {"ids": ids}):
        paths.setdefault(start_id, []).append((category_id, name))
    return paths


def material_category_paths(session, category_ids):
    """Map each category id to its root-first ``[(id, name), ...]`` path in one query."""
    return _category_paths(session, _CATEGORY_PATHS_SQL, category_ids)


def work_category_paths(session, category_ids):
    """Same as ``material_category_paths`` for the work category tree."""
    return _category_paths(session, _WORK_CATEGORY_PATHS_SQL, category_ids)


def lock_material_category_tree(session):
    """Serialize every check-then-write on the category tree and on material
    assignment, so opposing moves and delete-vs-assign races cannot interleave.
    Released at commit/rollback."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": "material_categories:tree"},
    )


def _ensure_assignable_category(session, category_id):
    if category_id is None:
        return
    lock_material_category_tree(session)
    deleted = (
        session.query(MaterialCategories.deleted)
        .filter(MaterialCategories.material_category_id == category_id)
        .scalar()
    )
    if deleted is None:
        raise MaterialValidationError("Material category not found.")
    if deleted:
        raise MaterialValidationError("Material category is deleted.")


class MaterialsManager(BaseDBManager):
    @property
    def model(self):
        return Materials

    def _sort_column(self, sort_by):
        if sort_by != "measurement_unit":
            return super()._sort_column(sort_by)
        # Sort by unit name, not FK id; no unit gives NULL (PostgreSQL: last asc, first desc).
        return (
            select(MeasurementUnits.name)
            .where(MeasurementUnits.measurement_unit_id == Materials.measurement_unit)
            .scalar_subquery()
        )

    def add(self, **kwargs):
        with self.session_scope() as session:
            _ensure_assignable_category(session, kwargs.get("category_id"))
            record = Materials(**kwargs)
            session.add(record)
            session.flush()
            return record.to_dict()

    def update(self, record_id, **kwargs):
        # category_id=None means "unassign"; other None values mean "keep".
        fields = {
            key: value
            for key, value in kwargs.items()
            if value is not None or key == "category_id"
        }
        with self.session_scope() as session:
            record = session.get(Materials, record_id)
            if record is None:
                return None
            if fields.get("category_id") not in (None, record.category_id):
                _ensure_assignable_category(session, fields["category_id"])
            for key, value in fields.items():
                setattr(record, key, value)
            session.flush()
            return record.to_dict()

    def get_names_and_units(self, material_ids):
        """Map catalog material id to (name, unit name) in one query, soft-deleted included."""
        ids = list(set(material_ids))
        if not ids:
            return {}
        with self.session_scope() as session:
            rows = (
                session.query(Materials.material_id, Materials.name, MeasurementUnits.name)
                .outerjoin(
                    MeasurementUnits,
                    MeasurementUnits.measurement_unit_id == Materials.measurement_unit,
                )
                .filter(Materials.material_id.in_(ids))
                .all()
            )
            return {material_id: (name, unit) for material_id, name, unit in rows}


class MaterialCategoriesManager(BaseDBManager):
    @property
    def model(self):
        return MaterialCategories

    def get_paths(self, category_ids):
        with self.session_scope() as session:
            return material_category_paths(session, category_ids)

    @staticmethod
    def _check_parent(session, category_id, parent_id):
        parent_deleted = (
            session.query(MaterialCategories.deleted)
            .filter(MaterialCategories.material_category_id == parent_id)
            .scalar()
        )
        lineage = material_category_paths(session, [parent_id]).get(parent_id, [])
        ensure_valid_parent(
            category_id, parent_id, parent_deleted, [item for item, _ in lineage]
        )

    def add_category(self, **kwargs):
        with self.session_scope() as session:
            lock_material_category_tree(session)
            if kwargs.get("parent_id") is not None:
                self._check_parent(
                    session, kwargs["material_category_id"], kwargs["parent_id"]
                )
            record = MaterialCategories(**kwargs)
            session.add(record)
            session.flush()
            return record.to_dict()

    def update_category(self, record_id, *, name=None, parent_id=None, move=False):
        """Rename and/or move; ``move`` with ``parent_id=None`` moves to the root."""
        with self.session_scope() as session:
            lock_material_category_tree(session)
            record = session.get(MaterialCategories, record_id)
            if record is None:
                return None
            if move and parent_id is not None and parent_id != record.parent_id:
                self._check_parent(session, record_id, parent_id)
            if name is not None:
                record.name = name
            if move:
                record.parent_id = parent_id
            session.flush()
            return record.to_dict()

    def delete_category(self, record_id, *, hard):
        """Soft or hard delete an empty category; soft-deleted children and
        materials still count, because they keep referencing the category."""
        with self.session_scope() as session:
            lock_material_category_tree(session)
            record = session.get(MaterialCategories, record_id)
            if record is None:
                return None
            blockers = []
            if session.query(
                session.query(MaterialCategories)
                .filter(MaterialCategories.parent_id == record_id)
                .exists()
            ).scalar():
                blockers.append("child categories")
            if session.query(
                session.query(Materials).filter(Materials.category_id == record_id).exists()
            ).scalar():
                blockers.append("materials")
            if blockers:
                raise MaterialCategoryNotEmptyError(
                    f"Material category is not empty: it has {' and '.join(blockers)}. "
                    "Move them to another category first."
                )
            result = record.to_dict()
            if hard:
                session.delete(record)
            else:
                record.deleted = True
                result["deleted"] = True
            session.flush()
            return result


class WorkMaterialRelationsManager(BaseDBManager):
    @property
    def model(self):
        return WorkMaterialRelations


def _lock_linked_project_work(session, project, project_work, *, lock=True):
    """FOR SHARE makes a concurrent work delete wait, or see this link."""
    if project_work is None:
        return
    query = session.query(ProjectWorks.project).filter(
        ProjectWorks.project_work_id == project_work
    )
    owner = (query.with_for_update(read=True) if lock else query).scalar()
    ensure_project_work_in_project(owner, project)


class ProjectMaterialsManager(BaseDBManager):
    @property
    def model(self):
        return ProjectMaterials

    def add(self, **kwargs):
        with self.session_scope() as session:
            _lock_linked_project_work(
                session, kwargs.get("project"), kwargs.get("project_work")
            )
            record = ProjectMaterials(**kwargs)
            session.add(record)
            session.flush()
            return record.to_dict()

    def delete(self, record_id):
        # Preserve the original IntegrityError for the web layer's 409 mapping.
        with self.session_scope() as session:
            record = session.get(ProjectMaterials, record_id)
            if record is None:
                return None
            result = record.to_dict()
            session.delete(record)
            session.flush()
            return result

    def update(self, record_id, **kwargs):
        """Update project materials while preserving explicit nullable values."""
        filtered_kwargs = {
            key: value
            for key, value in kwargs.items()
            if value is not None
            or key in {"price", "summ", "project_work", "project_material_name"}
        }
        if not filtered_kwargs:
            return None

        with self.session_scope() as session:
            primary_key = inspect(self.model).primary_key[0].name
            record = (
                session.query(self.model)
                .filter(getattr(self.model, primary_key) == record_id)
                .with_for_update()
                .first()
            )
            if record is None:
                return None
            current_identity = (record.project, record.material, record.project_work)
            target_identity = (
                filtered_kwargs.get("project", record.project),
                filtered_kwargs.get("material", record.material),
                filtered_kwargs.get("project_work", record.project_work),
            )
            used = session.query(ShiftReportMaterials.shift_report_material_id).filter(
                ShiftReportMaterials.project_material == record.project_material_id
            ).first() is not None
            ensure_project_material_identity_unchanged(
                used=used, current_identity=current_identity, target_identity=target_identity
            )
            target_project, _, target_work = target_identity
            # Compare as text: record holds UUIDs, callers may pass strings.
            if str(record.project_work) != str(target_work):
                _lock_linked_project_work(session, target_project, target_work)
            elif str(record.project) != str(target_project):
                # Same work, already linked: delete sees the link, and the work's
                # material sync waits on this row. FOR SHARE here would invert the
                # work -> material lock order and deadlock with that sync.
                _lock_linked_project_work(
                    session, target_project, target_work, lock=False
                )
            for key, value in filtered_kwargs.items():
                setattr(record, key, value)
                flag_modified(record, key)
            return record.to_dict()


class ShiftReportMaterialsManager(BaseDBManager):
    @property
    def model(self):
        return ShiftReportMaterials

    def add(self, **kwargs):
        with self.session_scope() as session:
            record = ShiftReportMaterials(**kwargs)
            validate_shift_material_record(session, record)
            session.add(record)
            session.flush()
            return record.to_dict()

    def update(self, record_id, **kwargs):
        with self.session_scope() as session:
            record = session.get(ShiftReportMaterials, record_id)
            if record is None:
                return None
            for key, value in kwargs.items():
                if value is not None:
                    setattr(record, key, value)
            validate_shift_material_record(session, record)
            session.flush()
            return record.to_dict()


class AcceptancesManager(BaseDBManager):
    @property
    def model(self):
        return Acceptances

    def update_with_status_history(
        self,
        acceptance_id,
        *,
        date,
        project_id,
        status,
        comment,
        history_id,
        changed_at,
        changed_by,
        from_status,
        to_status,
    ):
        with self.session_scope() as session:
            record = (
                session.query(self.model).filter(self.model.id == acceptance_id).first()
            )
            if record is None:
                return None
            self._ensure_project_object_not_waiting(session, project_id)
            record.date = date
            record.project_id = project_id
            record.status = status
            record.comment = comment
            session.add(
                AcceptanceStatusHistory(
                    id=history_id,
                    acceptance_id=acceptance_id,
                    changed_at=changed_at,
                    changed_by=changed_by,
                    from_status=from_status,
                    to_status=to_status,
                )
            )
            session.flush()
            return record.to_dict()

    @staticmethod
    def _ensure_project_object_not_waiting(session, project_id):
        object_status = (
            session.query(Objects.status)
            .join(Projects, Projects.object == Objects.object_id)
            .filter(Projects.project_id == project_id, Projects.deleted.is_(False))
            .scalar()
        )
        if object_status == "waiting":
            raise ValueError(
                "Acceptances cannot be created or edited while the object is waiting"
            )

    def get_project_object_status(self, project_id):
        with self.session_scope() as session:
            return (
                session.query(Objects.status)
                .join(Projects, Projects.object == Objects.object_id)
                .filter(Projects.project_id == project_id, Projects.deleted.is_(False))
                .scalar()
            )

    def get_project_leader_id(self, project_id):
        with self.session_scope() as session:
            return (
                session.query(Projects.project_leader)
                .join(Acceptances, Acceptances.project_id == Projects.project_id)
                .filter(Projects.project_id == project_id)
                .scalar()
            )

    def get_all_filtered(
        self,
        *,
        offset=0,
        limit=None,
        project_id=None,
        status=None,
        project_leader_id=None,
        **filters,
    ):
        with self.session_scope() as session:
            query = session.query(self.model)
            if project_leader_id is not None:
                query = query.join(
                    Projects, self.model.project_id == Projects.project_id
                )
                query = query.filter(Projects.project_leader == project_leader_id)
            if project_id is not None:
                query = query.filter(self.model.project_id == project_id)
            if status is not None:
                query = query.filter(self.model.status == status)
            query = query.offset(offset)
            if limit is not None:
                query = query.limit(limit)
            return [record.to_dict() for record in query.all()]

    def add(self, **kwargs):
        with self.session_scope() as session:
            self._ensure_project_object_not_waiting(session, kwargs["project_id"])
            new_record = self.model(**kwargs)
            session.add(new_record)
            session.flush()
            return new_record.to_dict()

    def update(self, record_id, **kwargs):
        filtered_kwargs = {
            key: value
            for key, value in kwargs.items()
            if value is not None or key == "comment"
        }
        if not filtered_kwargs:
            return None
        with self.session_scope() as session:
            record = (
                session.query(self.model).filter(self.model.id == record_id).first()
            )
            if record is None:
                return None
            self._ensure_project_object_not_waiting(
                session, filtered_kwargs.get("project_id", record.project_id)
            )
            for field, value in filtered_kwargs.items():
                setattr(record, field, value)
            session.flush()
            return record.to_dict()

    def get_status_history(self, acceptance_id, *, offset=0, limit=1000):
        with self.session_scope() as session:
            records = (
                session.query(AcceptanceStatusHistory)
                .filter(AcceptanceStatusHistory.acceptance_id == acceptance_id)
                .order_by(AcceptanceStatusHistory.changed_at.desc())
                .offset(offset)
                .limit(limit)
                .all()
            )
            return [record.to_dict() for record in records]

    def get_project_id(self, acceptance_id):
        with self.session_scope() as session:
            return (
                session.query(self.model.project_id)
                .filter(self.model.id == acceptance_id)
                .scalar()
            )


class WorkAcceptanceRelationsManager(BaseDBManager):
    @property
    def model(self):
        return WorkAcceptanceRelations

    def get_project_id(self, relation_id):
        with self.session_scope() as session:
            record = (
                session.query(WorkAcceptanceRelations)
                .join(Acceptances)
                .filter(WorkAcceptanceRelations.id == relation_id)
                .first()
            )
            return record.acceptance.project_id if record is not None else None

    @staticmethod
    def _ensure_quantity_available(session, relation, *, exclude_relation_id=None):
        project_id = (
            session.query(Acceptances.project_id)
            .filter(Acceptances.id == relation.acceptance_id)
            .scalar()
        )
        if project_id is None:
            return

        # Lock every matching specification row. A missing work has a zero
        # limit and cannot be accepted, so it does not need a lock.
        specification_rows = (
            session.query(ProjectWorks.quantity)
            .filter(
                ProjectWorks.project == project_id,
                ProjectWorks.work == relation.work_id,
            )
            .with_for_update()
            .all()
        )
        specification_quantity = sum(
            (Decimal(str(row.quantity)) for row in specification_rows),
            Decimal("0"),
        )
        accepted_query = (
            session.query(WorkAcceptanceRelations.quantity)
            .join(
                Acceptances,
                Acceptances.id == WorkAcceptanceRelations.acceptance_id,
            )
            .filter(
                Acceptances.project_id == project_id,
                WorkAcceptanceRelations.work_id == relation.work_id,
            )
        )
        if exclude_relation_id is not None:
            accepted_query = accepted_query.filter(
                WorkAcceptanceRelations.id != exclude_relation_id
            )
        accepted_quantity = sum(
            (Decimal(str(row.quantity)) for row in accepted_query.all()),
            Decimal("0"),
        )
        available_quantity = specification_quantity - accepted_quantity
        exceeded_quantity = relation.quantity - available_quantity
        if exceeded_quantity > 0:
            raise WorkAcceptanceQuantityExceededError(
                work_id=relation.work_id,
                specification_quantity=specification_quantity,
                available_quantity=available_quantity,
                requested_quantity=relation.quantity,
                exceeded_quantity=exceeded_quantity,
            )

    def add_with_quantity_check(self, **kwargs):
        with self.session_scope() as session:
            relation = self.model(**kwargs)
            self._ensure_quantity_available(session, relation)
            session.add(relation)
            session.flush()
            return relation.to_dict()

    def add_many_with_quantity_check(self, relations):
        with self.session_scope() as session:
            acceptance_id = relations[0].acceptance_id
            project_id = (
                session.query(Acceptances.project_id)
                .filter(Acceptances.id == acceptance_id)
                .scalar()
            )
            if project_id is None:
                raise ValueError("Acceptance does not exist")
            if any(item.acceptance_id != acceptance_id for item in relations):
                raise ValueError("All relations must belong to the same acceptance")

            work_ids = sorted({item.work_id for item in relations}, key=str)
            existing_work_ids = {
                row[0]
                for row in session.query(Works.work_id)
                .filter(Works.work_id.in_(work_ids))
                .all()
            }
            missing_work_ids = [
                item for item in work_ids if item not in existing_work_ids
            ]
            if missing_work_ids:
                raise ValueError(f"Work with id={missing_work_ids[0]} does not exist")

            specification_rows = (
                session.query(ProjectWorks.work, ProjectWorks.quantity)
                .filter(
                    ProjectWorks.project == project_id,
                    ProjectWorks.work.in_(work_ids),
                )
                .with_for_update()
                .all()
            )
            specification_quantities = {work_id: Decimal("0") for work_id in work_ids}
            for work_id, quantity in specification_rows:
                specification_quantities[work_id] += Decimal(str(quantity))

            accepted_rows = (
                session.query(
                    WorkAcceptanceRelations.work_id,
                    WorkAcceptanceRelations.quantity,
                )
                .join(
                    Acceptances, Acceptances.id == WorkAcceptanceRelations.acceptance_id
                )
                .filter(
                    Acceptances.project_id == project_id,
                    WorkAcceptanceRelations.work_id.in_(work_ids),
                )
                .all()
            )
            accepted_quantities = {work_id: Decimal("0") for work_id in work_ids}
            for work_id, quantity in accepted_rows:
                accepted_quantities[work_id] += Decimal(str(quantity))

            requested_quantities = {work_id: Decimal("0") for work_id in work_ids}
            for item in relations:
                requested_quantities[item.work_id] += item.quantity

            for work_id, requested_quantity in requested_quantities.items():
                available_quantity = (
                    specification_quantities[work_id] - accepted_quantities[work_id]
                )
                if requested_quantity > available_quantity:
                    raise WorkAcceptanceQuantityExceededError(
                        work_id=work_id,
                        specification_quantity=specification_quantities[work_id],
                        available_quantity=available_quantity,
                        requested_quantity=requested_quantity,
                        exceeded_quantity=requested_quantity - available_quantity,
                    )

            records = [
                self.model(
                    id=item.id,
                    acceptance_id=item.acceptance_id,
                    work_id=item.work_id,
                    quantity=item.quantity,
                )
                for item in relations
            ]
            session.add_all(records)
            session.flush()
            return [record.to_dict() for record in records]

    def delete_many(self, relation_ids):
        with self.session_scope() as session:
            project_ids = {
                row[0]
                for row in session.query(Acceptances.project_id)
                .join(
                    WorkAcceptanceRelations,
                    Acceptances.id == WorkAcceptanceRelations.acceptance_id,
                )
                .filter(WorkAcceptanceRelations.id.in_(relation_ids))
                .distinct()
                .all()
            }
            deleted = (
                session.query(self.model)
                .filter(self.model.id.in_(relation_ids))
                .delete(synchronize_session=False)
            )
            session.flush()
            return deleted, project_ids

    def update_with_quantity_check(self, record_id, **kwargs):
        filtered_kwargs = {
            key: value for key, value in kwargs.items() if value is not None
        }
        if not filtered_kwargs:
            return None
        with self.session_scope() as session:
            relation = (
                session.query(self.model).filter(self.model.id == record_id).first()
            )
            if relation is None:
                return None
            for field, value in filtered_kwargs.items():
                setattr(relation, field, value)
            self._ensure_quantity_available(
                session, relation, exclude_relation_id=record_id
            )
            session.flush()
            return relation.to_dict()
