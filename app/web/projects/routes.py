from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Any, TypedDict, cast
from uuid import UUID

from flask import current_app, g, request
from flask_jwt_extended import get_jwt_identity as _get_jwt_identity
from flask_restx import Namespace, Resource, fields, reqparse
from marshmallow import ValidationError
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import FileStorage

from app.adapters.attachments import list_attachment_view_data
from app.adapters.kimi import HTTPKimiClient, SQLAlchemyProjectSpecificationCatalog
from app.adapters.place_relations import SQLAlchemyPlaceRelationRepository
from app.adapters.projects import (
    SQLAlchemyProjectRepository,
    SQLAlchemyProjectSpecificationImportRepository,
    project_dict_to_response,
)
from app.adapters.statistics import (
    RedisProjectMaterialStatistics,
    RedisProjectWorkStatistics,
)
from app.adapters.system_settings import SQLAlchemySystemSettingRepository
from app.decorators import (
    admin_manager_or_project_leader_required,
    api_key_or_jwt_required,
    user_forbidden,
)
from app.domain.kimi import KimiError
from app.domain.project_materials import ProjectMaterialValidationError
from app.domain.project_works import ProjectWorkValidationError
from app.domain.projects import (
    ProjectConflictError,
    ProjectForbiddenError,
    ProjectNotFoundError,
    ProjectStatus,
    ProjectValidationError,
)
from app.schemas.project_schemas import (
    ProjectCreateSchema,
    ProjectEditSchema,
    ProjectFilterSchema,
)
from app.use_cases.kimi import ParseProjectSpecificationUseCase
from app.use_cases.place_relations import PlaceRelationConflictError
from app.use_cases.project_specification_import import (
    ImportProjectSpecificationUseCase,
    ProjectMaterialImportItem,
    ProjectSpecificationImportActor,
    ProjectSpecificationImportCommand,
    ProjectSpecificationImportError,
    ProjectWorkImportItem,
)
from app.use_cases.projects import (
    CreateProjectCommand,
    CreateProjectUseCase,
    GetProjectStatsUseCase,
    GetProjectUseCase,
    HardDeleteProjectUseCase,
    ListProjectsUseCase,
    ProjectActor,
    ProjectListQuery,
    SoftDeleteProjectUseCase,
    UpdateProjectCommand,
    UpdateProjectStatusUseCase,
    UpdateProjectUseCase,
)
from app.web._typing import (
    get_optional_bool,
    get_optional_str,
    get_optional_uuid,
    get_required_uuid,
    to_plain_dict,
)
from app.web.attachments.contract import attachment_view_model

from .models import (
    project_all_response,
    project_create_model,
    project_edit_model,
    project_filter_parser,
    project_material_stats_model,
    project_model,
    project_msg_model,
    project_payroll_model,
    project_response,
    project_stats_model,
    project_stats_response,
    project_status_item_model,
    project_status_model,
    project_statuses_response,
    project_view_model,
)

logger = logging.getLogger("ok_service")

project_ns = Namespace("projects", description="Projects management operations")

project_ns.models[project_create_model.name] = project_create_model
project_ns.models[project_edit_model.name] = project_edit_model
project_ns.models[project_msg_model.name] = project_msg_model
project_ns.models[project_response.name] = project_response
project_ns.models[project_all_response.name] = project_all_response
project_ns.models[project_model.name] = project_model
project_ns.models[project_view_model.name] = project_view_model
project_ns.models[project_stats_model.name] = project_stats_model
project_ns.models[project_material_stats_model.name] = project_material_stats_model
project_ns.models[project_payroll_model.name] = project_payroll_model
project_ns.models[project_stats_response.name] = project_stats_response
project_ns.models[project_status_model.name] = project_status_model
project_ns.models[project_status_item_model.name] = project_status_item_model
project_ns.models[project_statuses_response.name] = project_statuses_response
project_ns.models[attachment_view_model.name] = attachment_view_model

project_specification_parse_work_model = project_ns.model(
    "ProjectSpecificationParsedWork",
    {
        "project_work_id": fields.String(required=True, format="uuid"),
        "project_work_name": fields.String(required=True),
        "work": fields.String(required=True, format="uuid"),
        "quantity": fields.Float(required=True),
        "price": fields.Float(required=True, allow_null=True),
    },
)
project_ns.models[project_specification_parse_work_model.name] = (
    project_specification_parse_work_model
)
project_specification_parse_material_model = project_ns.model(
    "ProjectSpecificationParsedMaterial",
    {
        "project_material_id": fields.String(required=True, format="uuid"),
        "project_material_name": fields.String(allow_null=True),
        "material": fields.String(required=True, format="uuid"),
        "quantity": fields.Float(required=True),
        "price": fields.Float(required=True, allow_null=True),
        "project_work": fields.String(format="uuid", required=True, allow_null=True),
    },
)
project_ns.models[project_specification_parse_material_model.name] = (
    project_specification_parse_material_model
)
project_specification_parse_unresolved_item_model = project_ns.model(
    "ProjectSpecificationUnresolvedItem",
    {
        "kind": fields.String(required=True, enum=["work", "material"]),
        "name": fields.String(required=True),
        "quantity": fields.Float(required=True),
        "price": fields.Float(required=True, allow_null=True),
        "project_work": fields.String(format="uuid", required=True, allow_null=True),
        "reason": fields.String(required=True),
    },
)
project_ns.models[project_specification_parse_unresolved_item_model.name] = (
    project_specification_parse_unresolved_item_model
)
project_specification_parsed_model = project_ns.model(
    "ProjectSpecificationParsed",
    {
        "project_works": fields.List(
            fields.Nested(project_specification_parse_work_model), required=True
        ),
        "project_materials": fields.List(
            fields.Nested(project_specification_parse_material_model), required=True
        ),
        "unresolved_items": fields.List(
            fields.Nested(project_specification_parse_unresolved_item_model), required=True
        ),
    },
)
project_ns.models[project_specification_parsed_model.name] = (
    project_specification_parsed_model
)
project_specification_parse_model = project_ns.model(
    "ProjectSpecificationParseResponse",
    {"project_specification": fields.Nested(project_specification_parsed_model, required=True)},
)
project_ns.models[project_specification_parse_model.name] = (
    project_specification_parse_model
)
project_specification_import_model = project_ns.model(
    "ProjectSpecificationImportResponse",
    {
        "project_works_created": fields.Integer(required=True),
        "project_materials_created": fields.Integer(required=True),
    },
)
project_ns.models[project_specification_import_model.name] = (
    project_specification_import_model
)
project_specification_import_work_model = project_ns.model(
    "ProjectSpecificationImportWork",
    {
        "project_work_id": fields.String(required=True, format="uuid"),
        "project_work_name": fields.String(required=True),
        "work": fields.String(required=True, format="uuid"),
        "quantity": fields.Float(required=True),
        "price": fields.Float(allow_null=True),
    },
)
project_ns.models[project_specification_import_work_model.name] = (
    project_specification_import_work_model
)
project_specification_import_material_model = project_ns.model(
    "ProjectSpecificationImportMaterial",
    {
        "project_material_id": fields.String(required=True, format="uuid"),
        "project_material_name": fields.String(allow_null=True),
        "material": fields.String(required=True, format="uuid"),
        "quantity": fields.Float(required=True),
        "price": fields.Float(allow_null=True),
        "project_work": fields.String(format="uuid", allow_null=True),
    },
)
project_ns.models[project_specification_import_material_model.name] = (
    project_specification_import_material_model
)
project_specification_import_request_model = project_ns.model(
    "ProjectSpecificationImportRequest",
    {
        "project_works": fields.List(
            fields.Nested(project_specification_import_work_model), required=True
        ),
        "project_materials": fields.List(
            fields.Nested(project_specification_import_material_model), required=True
        ),
    },
)
project_ns.models[project_specification_import_request_model.name] = (
    project_specification_import_request_model
)
project_specification_file_parser = reqparse.RequestParser()
project_specification_file_parser.add_argument(
    "file", type=FileStorage, location="files", required=True
)


class ProjectCreatePayload(TypedDict):
    name: str
    object: str
    project_leader: str | None
    night_shift_available: bool | None
    extreme_conditions_available: bool | None
    payroll_plan: float | None


class ProjectEditPayload(TypedDict, total=False):
    name: str | None
    object: str | None
    project_leader: str | None
    night_shift_available: bool | None
    extreme_conditions_available: bool | None
    deleted: bool | None
    payroll_plan: float | None


class ProjectFilterPayload(TypedDict, total=False):
    offset: int
    limit: int
    sort_by: str
    sort_order: str
    object: str
    project_leader: str
    created_by: str
    name: str
    created_at: int
    night_shift_available: bool
    extreme_conditions_available: bool
    deleted: bool
    status: str


def get_jwt_identity():
    if getattr(g, "auth_via_api_key", False):
        return getattr(g, "api_key_identity_json", None)
    return _get_jwt_identity()


def _get_current_user() -> dict[str, Any]:
    identity = get_jwt_identity()
    if isinstance(identity, dict):
        return identity
    if isinstance(identity, (str, bytes, bytearray)):
        try:
            parsed = json.loads(identity)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _repository() -> SQLAlchemyProjectRepository:
    return SQLAlchemyProjectRepository(
        statistics=RedisProjectWorkStatistics(current_app.extensions["redis"]),
        material_statistics=RedisProjectMaterialStatistics(
            current_app.extensions["redis"]
        ),
    )


def _parse_project_id(project_id: str) -> UUID:
    return get_required_uuid(
        {"project_id": project_id}, "project_id", "Invalid UUID format"
    )


def _actor(current_user: dict[str, Any]) -> ProjectActor:
    return ProjectActor(
        role=str(current_user.get("role", "")),
        user_id=get_required_uuid(
            current_user, "user_id", "Current user id is required"
        ),
    )


def _map_error(error: Exception):
    if isinstance(
        error,
        (
            ProjectSpecificationImportError,
            ProjectMaterialValidationError,
            ProjectWorkValidationError,
        ),
    ):
        return {"msg": str(error)}, 400
    if isinstance(error, KimiError):
        return {"msg": str(error)}, 502
    if isinstance(error, PlaceRelationConflictError):
        return {"msg": str(error)}, 409
    if isinstance(error, ProjectNotFoundError):
        return {"msg": str(error)}, 404
    if isinstance(error, ProjectConflictError):
        return {"msg": str(error)}, 409
    if isinstance(error, ProjectForbiddenError):
        return {"msg": str(error)}, 403
    if isinstance(error, ProjectValidationError):
        return {"msg": str(error)}, 400
    if isinstance(error, IntegrityError):
        return {"msg": "Cannot delete project: dependent data exists."}, 409
    if isinstance(error, ValidationError):
        return {"error": error.messages}, 400
    if isinstance(error, ValueError):
        return {"msg": str(error)}, 400
    return {"msg": f"Internal error: {error}"}, 500


def _project_specification_parser() -> ParseProjectSpecificationUseCase:
    return ParseProjectSpecificationUseCase(
        client=HTTPKimiClient(
            api_key=current_app.config.get("MOONSHOT_API_KEY"),
            model=current_app.config.get("MOONSHOT_MODEL"),
            base_url=current_app.config.get("MOONSHOT_URL"),
            completion_timeout=current_app.config[
                "MOONSHOT_COMPLETION_TIMEOUT_SECONDS"
            ],
        ),
        system_settings=SQLAlchemySystemSettingRepository(),
        catalog=SQLAlchemyProjectSpecificationCatalog(),
    )


@project_ns.route("/parse-project-specification")
class ProjectSpecificationParse(Resource):
    @api_key_or_jwt_required
    @admin_manager_or_project_leader_required
    @project_ns.expect(project_specification_file_parser)
    @project_ns.response(
        200, "Project specification parsed", project_specification_parse_model
    )
    def post(self):
        try:
            file = request.files.get("file")
            if file is None or not file.filename:
                raise ValueError("File is required")
            parsed = _project_specification_parser().execute(
                filename=file.filename,
                content=file.read(),
                content_type=file.mimetype,
            )
            return {"project_specification": parsed}, 200
        except Exception as error:
            logger.exception(
                "Error parsing project specification",
                extra={"login": getattr(g, "user_info", "anonymous")},
            )
            return _map_error(error)


def _import_uuid(value: object, name: str) -> UUID:
    if not isinstance(value, str):
        raise ProjectSpecificationImportError(f"{name} is required")
    try:
        return UUID(value)
    except ValueError as error:
        raise ProjectSpecificationImportError(f"{name} must be a UUID") from error


def _import_decimal(
    value: object, name: str, *, nullable: bool = False
) -> Decimal | None:
    if value is None and nullable:
        return None
    if isinstance(value, bool) or value is None:
        raise ProjectSpecificationImportError(f"{name} must be a number")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ProjectSpecificationImportError(f"{name} must be a number") from error


def _required_import_decimal(value: object, name: str) -> Decimal:
    parsed = _import_decimal(value, name)
    if parsed is None:
        raise ProjectSpecificationImportError(f"{name} must be a number")
    return parsed


def _import_work_name(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProjectSpecificationImportError(
            "project_work_name must be a non-empty string"
        )
    return value.strip()


def _import_material_name(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ProjectSpecificationImportError(
            "project_material_name must be a non-empty string or null"
        )
    return value.strip()


@project_ns.route("/<string:project_id>/import-works-and-materials")
class ProjectSpecificationImport(Resource):
    @api_key_or_jwt_required
    @admin_manager_or_project_leader_required
    @project_ns.expect(project_specification_import_request_model, validate=False)
    @project_ns.response(
        200, "Project specification imported", project_specification_import_model
    )
    def post(self, project_id: str):
        current_user = _get_current_user()
        try:
            payload = to_plain_dict(
                request.get_json(silent=True), "Request body is required"
            )
            raw_works = payload.get("project_works")
            raw_materials = payload.get("project_materials")
            if not isinstance(raw_works, list) or not isinstance(raw_materials, list):
                raise ProjectSpecificationImportError(
                    "project_works and project_materials must be lists"
                )
            works = [
                ProjectWorkImportItem(
                    project_work_id=_import_uuid(
                        item.get("project_work_id"), "project_work_id"
                    ),
                    project_work_name=_import_work_name(item.get("project_work_name")),
                    work=_import_uuid(item.get("work"), "work"),
                    quantity=_required_import_decimal(item.get("quantity"), "quantity"),
                    price=_import_decimal(item.get("price"), "price", nullable=True),
                )
                for item in raw_works
                if isinstance(item, dict)
            ]
            if len(works) != len(raw_works):
                raise ProjectSpecificationImportError(
                    "Each project work must be an object"
                )
            materials = [
                ProjectMaterialImportItem(
                    project_material_id=_import_uuid(
                        item.get("project_material_id"), "project_material_id"
                    ),
                    project_material_name=_import_material_name(
                        item.get("project_material_name")
                    ),
                    material=_import_uuid(item.get("material"), "material"),
                    quantity=_required_import_decimal(item.get("quantity"), "quantity"),
                    price=_import_decimal(item.get("price"), "price", nullable=True),
                    project_work=_import_uuid(item["project_work"], "project_work")
                    if item.get("project_work") is not None
                    else None,
                )
                for item in raw_materials
                if isinstance(item, dict)
            ]
            if len(materials) != len(raw_materials):
                raise ProjectSpecificationImportError(
                    "Each project material must be an object"
                )
            actor = ProjectSpecificationImportActor(
                user_id=get_required_uuid(
                    current_user, "user_id", "Current user id is required"
                ),
                role=str(current_user.get("role") or ""),
            )
            ImportProjectSpecificationUseCase(
                SQLAlchemyProjectSpecificationImportRepository(
                    statistics=RedisProjectWorkStatistics(current_app.extensions["redis"]),
                    material_statistics=RedisProjectMaterialStatistics(
                        current_app.extensions["redis"]
                    ),
                )
            ).execute(
                _parse_project_id(project_id),
                ProjectSpecificationImportCommand(works, materials),
                actor,
            )
            return {
                "project_works_created": len(works),
                "project_materials_created": len(materials),
            }, 200
        except Exception as error:
            logger.error("Error importing project specification: %s", error)
            return _map_error(error)


@project_ns.route("/add")
class ProjectAdd(Resource):
    @api_key_or_jwt_required
    @user_forbidden
    @project_ns.expect(project_create_model)
    @project_ns.marshal_with(project_msg_model)
    def post(self):
        current_user = _get_current_user()
        logger.info("Request to add new project", extra={"login": current_user})
        schema = ProjectCreateSchema()
        try:
            raw_payload = to_plain_dict(
                request.get_json(silent=True), "Request body is required"
            )
            data = cast(ProjectCreatePayload, schema.load(raw_payload))
            project = CreateProjectUseCase(repository=_repository()).execute(
                CreateProjectCommand(
                    name=data["name"],
                    object=get_required_uuid(data, "object", "Object is required"),
                    project_leader=get_optional_uuid(data, "project_leader"),
                    night_shift_available=bool(
                        get_optional_bool(data, "night_shift_available")
                    ),
                    extreme_conditions_available=bool(
                        get_optional_bool(data, "extreme_conditions_available")
                    ),
                    payroll_plan=data.get("payroll_plan"),
                    created_by=get_required_uuid(
                        current_user, "user_id", "Current user id is required"
                    ),
                ),
                _actor(current_user),
            )
            return {
                "msg": "New project added successfully",
                "project_id": str(project.project_id),
            }, 200
        except Exception as error:
            logger.error(
                f"Error adding project: {error}", extra={"login": current_user}
            )
            return _map_error(error)


@project_ns.route("/<string:project_id>/view")
class ProjectView(Resource):
    @api_key_or_jwt_required
    @project_ns.marshal_with(project_response)
    def get(self, project_id):
        current_user = _get_current_user()
        logger.info(
            f"Request to view project: {project_id}", extra={"login": current_user}
        )
        try:
            project = GetProjectUseCase(repository=_repository()).execute(
                _parse_project_id(project_id), _actor(current_user)
            )
            places = [
                SQLAlchemyPlaceRelationRepository().place_response(item.place_id)
                for item in SQLAlchemyPlaceRelationRepository().list_project_place_relations()
                if item.project_id == _parse_project_id(project_id)
            ]
            project_response_data = project_dict_to_response(project)
            project_response_data["places"] = [
                item for item in places if item is not None
            ]
            project_response_data["attachments"] = list_attachment_view_data(
                "project", _parse_project_id(project_id)
            )
            return {
                "msg": "Project found successfully",
                "project": project_response_data,
            }, 200
        except Exception as error:
            logger.error(
                f"Error viewing project: {error}", extra={"login": current_user}
            )
            return _map_error(error)


@project_ns.route("/<string:project_id>/delete/soft")
class ProjectSoftDelete(Resource):
    @api_key_or_jwt_required
    @user_forbidden
    @project_ns.marshal_with(project_msg_model)
    def patch(self, project_id):
        current_user = _get_current_user()
        logger.info(
            f"Request to soft delete project: {project_id}",
            extra={"login": current_user},
        )
        try:
            SoftDeleteProjectUseCase(repository=_repository()).execute(
                _parse_project_id(project_id),
                _actor(current_user),
            )
            return {
                "msg": f"Project {project_id} soft deleted successfully",
                "project_id": project_id,
            }, 200
        except Exception as error:
            logger.error(
                f"Error soft deleting project: {error}", extra={"login": current_user}
            )
            return _map_error(error)


@project_ns.route("/<string:project_id>/delete/hard")
class ProjectHardDelete(Resource):
    @api_key_or_jwt_required
    @user_forbidden
    @project_ns.marshal_with(project_msg_model)
    def delete(self, project_id):
        current_user = _get_current_user()
        logger.info(
            f"Request to hard delete project: {project_id}",
            extra={"login": current_user},
        )
        try:
            HardDeleteProjectUseCase(repository=_repository()).execute(
                _parse_project_id(project_id),
                _actor(current_user),
            )
            return {
                "msg": f"Project {project_id} hard deleted successfully",
                "project_id": project_id,
            }, 200
        except Exception as error:
            logger.error(
                f"Error hard deleting project: {error}", extra={"login": current_user}
            )
            return _map_error(error)


@project_ns.route("/<string:project_id>/edit")
class ProjectEdit(Resource):
    @api_key_or_jwt_required
    @user_forbidden
    @project_ns.expect(project_edit_model)
    @project_ns.marshal_with(project_msg_model)
    def patch(self, project_id):
        current_user = _get_current_user()
        logger.info(
            f"Request to edit project: {project_id}", extra={"login": current_user}
        )
        schema = ProjectEditSchema()
        try:
            raw_payload = to_plain_dict(
                request.get_json(silent=True), "Request body is required"
            )
            data = cast(ProjectEditPayload, schema.load(raw_payload))
            if "payroll_plan" not in data and not any(
                value is not None for value in data.values()
            ):
                raise ValueError("No data provided for update")
            new_object = get_optional_uuid(data, "object")
            if new_object is not None:
                SQLAlchemyPlaceRelationRepository().ensure_project_object(
                    _parse_project_id(project_id), new_object
                )
            project = UpdateProjectUseCase(repository=_repository()).execute(
                UpdateProjectCommand(
                    project_id=_parse_project_id(project_id),
                    name=data.get("name"),
                    object=get_optional_uuid(data, "object"),
                    project_leader=get_optional_uuid(data, "project_leader"),
                    night_shift_available=get_optional_bool(
                        data, "night_shift_available"
                    ),
                    extreme_conditions_available=get_optional_bool(
                        data, "extreme_conditions_available"
                    ),
                    payroll_plan=data.get("payroll_plan"),
                    payroll_plan_provided="payroll_plan" in data,
                    deleted=get_optional_bool(data, "deleted"),
                ),
                _actor(current_user),
            )
            return {
                "msg": "Project edited successfully",
                "project_id": str(project.project_id),
            }, 200
        except Exception as error:
            logger.error(
                f"Error editing project: {error}", extra={"login": current_user}
            )
            return _map_error(error)


@project_ns.route("/all")
class ProjectAll(Resource):
    @api_key_or_jwt_required
    @project_ns.expect(project_filter_parser)
    @project_ns.marshal_with(project_all_response)
    def get(self):
        current_user = _get_current_user()
        logger.info("Request to fetch all projects", extra={"login": current_user})
        schema = ProjectFilterSchema()
        try:
            raw_args = to_plain_dict(request.args, "Request query is required")
            data = cast(ProjectFilterPayload, schema.load(raw_args))
            status_value = data.get("status")
            projects = ListProjectsUseCase(repository=_repository()).execute(
                ProjectListQuery(
                    offset=data.get("offset", 0),
                    limit=data.get("limit", 10),
                    sort_by=data.get("sort_by"),
                    sort_order=data.get("sort_order", "desc"),
                    name=data.get("name"),
                    deleted=data.get("deleted"),
                    object=get_optional_uuid(data, "object"),
                    project_leader=get_optional_uuid(data, "project_leader"),
                    created_by=get_optional_uuid(data, "created_by"),
                    created_at=data.get("created_at"),
                    status=ProjectStatus(status_value)
                    if status_value is not None
                    else None,
                ),
                _actor(current_user),
            )
            return {
                "msg": "Projects found successfully",
                "projects": [project_dict_to_response(project) for project in projects],
            }, 200
        except Exception as error:
            logger.error(
                f"Error fetching projects: {error}", extra={"login": current_user}
            )
            return _map_error(error)


@project_ns.route("/statuses")
class ProjectStatuses(Resource):
    @api_key_or_jwt_required
    @project_ns.marshal_with(project_statuses_response)
    def get(self):
        return {
            "msg": "Project statuses found successfully",
            "statuses": [
                {"value": status.value, "label": status.label}
                for status in ProjectStatus
            ],
        }, 200


@project_ns.route("/<string:project_id>/status")
class ProjectStatusUpdate(Resource):
    @api_key_or_jwt_required
    @project_ns.expect(project_status_model)
    @project_ns.marshal_with(project_msg_model)
    def patch(self, project_id):
        current_user = _get_current_user()
        try:
            raw_payload = to_plain_dict(
                request.get_json(silent=True), "Request body is required"
            )
            raw_status = get_optional_str(raw_payload, "status")
            if raw_status is None:
                raise ValueError("Field 'status' is required")
            status = ProjectStatus(raw_status)
            project = UpdateProjectStatusUseCase(repository=_repository()).execute(
                _parse_project_id(project_id), status, _actor(current_user)
            )
            return {
                "msg": "Project status updated successfully",
                "project_id": str(project.project_id),
            }, 200
        except (TypeError, ValueError) as error:
            return _map_error(error)
        except Exception as error:
            return _map_error(error)


@project_ns.route("/<string:project_id>/get-stat")
class ProjectStats(Resource):
    @api_key_or_jwt_required
    @project_ns.marshal_with(project_stats_response)
    def get(self, project_id):
        current_user = _get_current_user()
        logger.info(
            f"Request to view stats of project: {project_id}",
            extra={"login": current_user},
        )
        try:
            stats = GetProjectStatsUseCase(repository=_repository()).execute(
                _parse_project_id(project_id), _actor(current_user)
            )
            return {"msg": "Project stats fetched successfully", **stats}, 200
        except Exception as error:
            logger.error(
                f"Error getting stats for project: {error}",
                extra={"login": current_user},
            )
            return _map_error(error)
