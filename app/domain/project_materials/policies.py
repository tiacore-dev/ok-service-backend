from uuid import UUID

from .errors import ProjectMaterialInUseError, ProjectMaterialValidationError

ProjectMaterialIdentity = tuple[UUID, UUID, UUID | None]


def ensure_project_material_identity_unchanged(
    *,
    used: bool,
    current_identity: ProjectMaterialIdentity,
    target_identity: ProjectMaterialIdentity,
) -> None:
    if used and current_identity != target_identity:
        raise ProjectMaterialInUseError(
            "Cannot change project, material or project_work of a project material used by shift reports"
        )


def ensure_project_work_in_project(project_work_project: UUID | None, project: UUID) -> None:
    """A linked project work must exist and belong to the material's specification."""
    if project_work_project is None:
        raise ProjectMaterialValidationError("Project work not found")
    if str(project_work_project) != str(project):
        raise ProjectMaterialValidationError(
            "Project work belongs to another specification"
        )
