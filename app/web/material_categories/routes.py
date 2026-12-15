from __future__ import annotations

import json
import logging
from typing import Any, NotRequired, TypedDict, cast
from uuid import UUID

from flask import g, request
from flask_jwt_extended import get_jwt_identity as _get_jwt_identity
from flask_restx import Namespace, Resource
from marshmallow import ValidationError
from sqlalchemy.exc import IntegrityError

from app.adapters.material_categories import (
    SQLAlchemyMaterialCategoryRepository,
    material_category_entity_to_response,
)
from app.decorators import admin_required, api_key_or_jwt_required
from app.domain.material_categories import (
    MaterialCategoryNotEmptyError,
    MaterialCategoryNotFoundError,
    MaterialCategoryValidationError,
)
from app.routes.models.material_category_models import (
    material_category_all_response,
    material_category_create_model,
    material_category_edit_model,
    material_category_filter_parser,
    material_category_model,
    material_category_msg_model,
    material_category_response,
)
from app.schemas.material_category_schemas import (
    MaterialCategoryCreateSchema,
    MaterialCategoryEditSchema,
    MaterialCategoryFilterSchema,
)
from app.use_cases.material_categories import (
    CreateMaterialCategoryCommand,
    CreateMaterialCategoryUseCase,
    DeleteMaterialCategoryUseCase,
    GetMaterialCategoryUseCase,
    ListMaterialCategoriesUseCase,
    MaterialCategoryListQuery,
    UpdateMaterialCategoryCommand,
    UpdateMaterialCategoryUseCase,
)
from app.web._typing import (
    get_optional_bool,
    get_optional_int,
    get_optional_str,
    get_optional_uuid,
    has_field,
    required_uuid,
    to_plain_dict,
)

logger = logging.getLogger("ok_service")

material_category_ns = Namespace(
    "material_categories", description="Material category management operations"
)

for _model in (
    material_category_create_model,
    material_category_edit_model,
    material_category_msg_model,
    material_category_response,
    material_category_all_response,
    material_category_model,
):
    material_category_ns.models[_model.name] = _model


class MaterialCategoryCreatePayload(TypedDict):
    name: str
    parent_id: NotRequired[UUID | None]


class MaterialCategoryEditPayload(TypedDict, total=False):
    name: str | None
    parent_id: UUID | None


class MaterialCategoryFilterPayload(TypedDict, total=False):
    offset: int
    limit: int
    sort_by: str
    sort_order: str
    name: str
    deleted: bool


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


def _repository() -> SQLAlchemyMaterialCategoryRepository:
    return SQLAlchemyMaterialCategoryRepository()


def _parse_id(material_category_id: str) -> UUID:
    try:
        return UUID(material_category_id)
    except ValueError as exc:
        raise ValueError("Invalid UUID format") from exc


def _map_error(error: Exception):
    if isinstance(error, MaterialCategoryNotFoundError):
        return {"msg": str(error)}, 404
    if isinstance(error, MaterialCategoryNotEmptyError):
        return {"msg": str(error)}, 409
    if isinstance(error, MaterialCategoryValidationError):
        return {"msg": str(error)}, 400
    if isinstance(error, IntegrityError):
        return {"msg": "Material category conflicts with dependent data."}, 409
    if isinstance(error, ValidationError):
        return {"error": error.messages}, 400
    if isinstance(error, ValueError):
        return {"msg": str(error)}, 400
    return {"msg": "Internal server error"}, 500


def _handle(action: str, error: Exception):
    logger.error(
        f"Error {action} material category: {error}",
        extra={"login": _get_current_user()},
    )
    return _map_error(error)


@material_category_ns.route("/add")
class MaterialCategoryAdd(Resource):
    @api_key_or_jwt_required
    @admin_required
    @material_category_ns.expect(material_category_create_model, validate=False)
    @material_category_ns.marshal_with(material_category_msg_model)
    def post(self):
        current_user = _get_current_user()
        try:
            raw = to_plain_dict(request.get_json(silent=True), "Request body is required")
            data = cast(MaterialCategoryCreatePayload, MaterialCategoryCreateSchema().load(raw))
            category = CreateMaterialCategoryUseCase(repository=_repository()).execute(
                CreateMaterialCategoryCommand(
                    name=data["name"],
                    created_by=required_uuid(
                        current_user.get("user_id"), "Current user id is required"
                    ),
                    parent_id=get_optional_uuid(data, "parent_id"),
                )
            )
            return {
                "msg": "New material category added successfully",
                "material_category_id": str(category.material_category_id),
            }, 200
        except Exception as error:
            return _handle("adding", error)


@material_category_ns.route("/<string:material_category_id>/view")
class MaterialCategoryView(Resource):
    @api_key_or_jwt_required
    @material_category_ns.marshal_with(material_category_response)
    def get(self, material_category_id):
        try:
            category = GetMaterialCategoryUseCase(repository=_repository()).execute(
                _parse_id(material_category_id)
            )
            return {
                "msg": "Material category found successfully",
                "material_category": material_category_entity_to_response(category),
            }, 200
        except Exception as error:
            return _handle("viewing", error)


@material_category_ns.route("/<string:material_category_id>/edit")
class MaterialCategoryEdit(Resource):
    @api_key_or_jwt_required
    @admin_required
    @material_category_ns.expect(material_category_edit_model, validate=False)
    @material_category_ns.marshal_with(material_category_msg_model)
    def patch(self, material_category_id):
        try:
            raw = to_plain_dict(request.get_json(silent=True), "Request body is required")
            data = cast(MaterialCategoryEditPayload, MaterialCategoryEditSchema().load(raw))
            has_name = has_field(data, "name")
            has_parent = has_field(data, "parent_id")
            if (not has_name and not has_parent) or (has_name and not data.get("name")):
                return {"msg": "Bad request, invalid data."}, 400
            category = UpdateMaterialCategoryUseCase(repository=_repository()).execute(
                UpdateMaterialCategoryCommand(
                    material_category_id=_parse_id(material_category_id),
                    name=get_optional_str(data, "name"),
                    parent_id=get_optional_uuid(data, "parent_id"),
                    parent_id_is_set=has_parent,
                )
            )
            return {
                "msg": "Material category edited successfully",
                "material_category_id": str(category.material_category_id),
            }, 200
        except Exception as error:
            return _handle("editing", error)


@material_category_ns.route("/<string:material_category_id>/delete/soft")
class MaterialCategoryDeleteSoft(Resource):
    @api_key_or_jwt_required
    @admin_required
    @material_category_ns.marshal_with(material_category_msg_model)
    def patch(self, material_category_id):
        try:
            category = DeleteMaterialCategoryUseCase(repository=_repository()).execute(
                _parse_id(material_category_id), hard=False
            )
            return {
                "msg": f"Material category {category.material_category_id} soft deleted successfully",
                "material_category_id": str(category.material_category_id),
            }, 200
        except Exception as error:
            return _handle("soft deleting", error)


@material_category_ns.route("/<string:material_category_id>/delete/hard")
class MaterialCategoryDeleteHard(Resource):
    @api_key_or_jwt_required
    @admin_required
    @material_category_ns.marshal_with(material_category_msg_model)
    def delete(self, material_category_id):
        try:
            category = DeleteMaterialCategoryUseCase(repository=_repository()).execute(
                _parse_id(material_category_id), hard=True
            )
            return {
                "msg": f"Material category {category.material_category_id} hard deleted successfully",
                "material_category_id": str(category.material_category_id),
            }, 200
        except Exception as error:
            return _handle("hard deleting", error)


@material_category_ns.route("/all")
class MaterialCategoryAll(Resource):
    @api_key_or_jwt_required
    @material_category_ns.expect(material_category_filter_parser)
    @material_category_ns.marshal_with(material_category_all_response)
    def get(self):
        try:
            raw = to_plain_dict(request.args, "Request query is required")
            args = cast(MaterialCategoryFilterPayload, MaterialCategoryFilterSchema().load(raw))
            categories = ListMaterialCategoriesUseCase(repository=_repository()).execute(
                MaterialCategoryListQuery(
                    offset=get_optional_int(args, "offset") or 0,
                    limit=get_optional_int(args, "limit"),
                    sort_by=get_optional_str(args, "sort_by") or "created_at",
                    sort_order=get_optional_str(args, "sort_order") or "desc",
                    name=get_optional_str(args, "name"),
                    deleted=get_optional_bool(args, "deleted"),
                )
            )
            return {
                "msg": "Material categories found successfully",
                "material_categories": [
                    material_category_entity_to_response(item) for item in categories
                ],
            }, 200
        except Exception as error:
            return _handle("listing", error)
