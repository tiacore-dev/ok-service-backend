from __future__ import annotations

import json
import logging
from typing import Any, cast
from uuid import UUID

from flask import g, request
from flask_jwt_extended import get_jwt_identity as _get_jwt_identity
from flask_restx import Namespace, Resource
from marshmallow import ValidationError

from app.adapters.allowances import (
    SQLAlchemyAllowanceRepository,
    allowance_entity_to_response,
)
from app.decorators import admin_required, api_key_or_jwt_required
from app.domain.allowances import (
    AllowanceConflictError,
    AllowanceNotFoundError,
    AllowanceValidationError,
)
from app.routes.models.allowance_models import (
    allowance_all_response,
    allowance_create_model,
    allowance_edit_model,
    allowance_filter_parser,
    allowance_model,
    allowance_msg_model,
    allowance_response,
    project_allowances_model,
    project_allowances_response,
)
from app.schemas.allowance_schemas import (
    AllowanceCreateSchema,
    AllowanceEditSchema,
    AllowanceFilterSchema,
    ProjectAllowancesSchema,
)
from app.use_cases.allowances import (
    AllowanceListQuery,
    AllowanceUseCases,
    CreateAllowanceCommand,
    UpdateAllowanceCommand,
)
from app.web._typing import required_uuid, to_plain_dict

logger = logging.getLogger("ok_service")

allowance_ns = Namespace("allowances", description="Payroll allowance catalog (OK-161)")

for _model in (
    allowance_create_model,
    allowance_edit_model,
    allowance_model,
    allowance_msg_model,
    allowance_response,
    allowance_all_response,
    project_allowances_model,
    project_allowances_response,
):
    allowance_ns.models[_model.name] = _model


def _current_user() -> dict[str, Any]:
    identity = (
        getattr(g, "api_key_identity_json", None)
        if getattr(g, "auth_via_api_key", False)
        else _get_jwt_identity()
    )
    if isinstance(identity, (str, bytes, bytearray)):
        try:
            identity = json.loads(identity)
        except (TypeError, ValueError):
            return {}
    return identity if isinstance(identity, dict) else {}


def _actor_id() -> UUID:
    return required_uuid(_current_user().get("user_id"), "Current user id is required")


def _use_cases() -> AllowanceUseCases:
    return AllowanceUseCases(repository=SQLAlchemyAllowanceRepository())


def _parse_id(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise ValueError("Invalid UUID format") from exc


def _body(schema) -> dict[str, Any]:
    raw = to_plain_dict(request.get_json(silent=True), "Request body is required")
    return cast(dict[str, Any], schema.load(raw))


def _handle(action: str, error: Exception):
    logger.error(f"Error {action} allowance: {error}", extra={"login": _current_user()})
    if isinstance(error, AllowanceNotFoundError):
        return {"msg": str(error)}, 404
    if isinstance(error, AllowanceConflictError):
        return {"msg": str(error)}, 409
    if isinstance(error, ValidationError):
        return {"msg": "Validation error", "error": error.messages}, 400
    if isinstance(error, (AllowanceValidationError, ValueError)):
        return {"msg": str(error)}, 400
    return {"msg": "Internal server error"}, 500


@allowance_ns.route("/add")
class AllowanceAdd(Resource):
    @api_key_or_jwt_required
    @admin_required
    @allowance_ns.expect(allowance_create_model, validate=False)
    @allowance_ns.marshal_with(allowance_msg_model)
    def post(self):
        try:
            data = _body(AllowanceCreateSchema())
            allowance = _use_cases().create(
                CreateAllowanceCommand(
                    name=data["name"],
                    type=data["type"],
                    value=data["value"],
                    is_active=data["is_active"],
                    created_by=_actor_id(),
                )
            )
            return {
                "msg": "New allowance added successfully",
                "allowance_id": str(allowance.allowance_id),
            }, 200
        except Exception as error:
            return _handle("adding", error)


@allowance_ns.route("/<string:allowance_id>/view")
class AllowanceView(Resource):
    @api_key_or_jwt_required
    @allowance_ns.marshal_with(allowance_response)
    def get(self, allowance_id):
        try:
            allowance = _use_cases().get(_parse_id(allowance_id))
            return {
                "msg": "Allowance found successfully",
                "allowance": allowance_entity_to_response(allowance),
            }, 200
        except Exception as error:
            return _handle("viewing", error)


@allowance_ns.route("/<string:allowance_id>/edit")
class AllowanceEdit(Resource):
    @api_key_or_jwt_required
    @admin_required
    @allowance_ns.expect(allowance_edit_model, validate=False)
    @allowance_ns.marshal_with(allowance_msg_model)
    def patch(self, allowance_id):
        try:
            data = _body(AllowanceEditSchema())
            if not data:
                return {"msg": "Bad request, invalid data."}, 400
            allowance = _use_cases().update(
                UpdateAllowanceCommand(
                    allowance_id=_parse_id(allowance_id),
                    updated_by=_actor_id(),
                    name=data.get("name"),
                    type=data.get("type"),
                    value=data.get("value"),
                    is_active=data.get("is_active"),
                )
            )
            return {
                "msg": "Allowance edited successfully",
                "allowance_id": str(allowance.allowance_id),
            }, 200
        except Exception as error:
            return _handle("editing", error)


@allowance_ns.route("/all")
class AllowanceAll(Resource):
    @api_key_or_jwt_required
    @allowance_ns.expect(allowance_filter_parser)
    @allowance_ns.marshal_with(allowance_all_response)
    def get(self):
        try:
            args = cast(
                dict[str, Any],
                AllowanceFilterSchema().load(to_plain_dict(request.args, "Query is required")),
            )
            allowances = _use_cases().list(AllowanceListQuery(**args))
            return {
                "msg": "Allowances found successfully",
                "allowances": [allowance_entity_to_response(item) for item in allowances],
            }, 200
        except Exception as error:
            return _handle("listing", error)


@allowance_ns.route("/project/<string:project_id>/edit")
class ProjectAllowancesEdit(Resource):
    @api_key_or_jwt_required
    @admin_required
    @allowance_ns.expect(project_allowances_model, validate=False)
    @allowance_ns.marshal_with(project_allowances_response)
    def patch(self, project_id):
        try:
            data = _body(ProjectAllowancesSchema())
            ids = _use_cases().set_project_allowances(
                _parse_id(project_id), data["allowance_ids"], _actor_id()
            )
            return {
                "msg": "Project allowances updated successfully",
                "project_id": project_id,
                "allowance_ids": [str(item) for item in ids],
            }, 200
        except Exception as error:
            return _handle("setting project", error)
