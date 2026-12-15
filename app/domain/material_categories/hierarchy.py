from __future__ import annotations

from collections.abc import Iterable
from uuid import UUID

from .errors import MaterialCategoryHierarchyError, MaterialCategoryValidationError


def ensure_valid_parent(
    material_category_id: UUID,
    parent_id: UUID,
    parent_deleted: bool | None,
    parent_lineage_ids: Iterable[UUID],
) -> None:
    """Reject self-parenting, a missing (``parent_deleted is None``) or deleted
    parent, and a parent whose lineage (itself and its ancestors) contains the
    category.
    """
    if parent_id == material_category_id:
        raise MaterialCategoryHierarchyError("Material category cannot be its own parent.")
    if parent_deleted is None:
        raise MaterialCategoryValidationError("Parent material category not found.")
    if parent_deleted:
        raise MaterialCategoryValidationError("Parent material category is deleted.")
    if material_category_id in set(parent_lineage_ids):
        raise MaterialCategoryHierarchyError(
            "Parent assignment would create a circular reference."
        )
