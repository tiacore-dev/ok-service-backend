class MaterialCategoryError(Exception):
    """Base error for material category domain failures."""


class MaterialCategoryValidationError(MaterialCategoryError):
    """Raised when material category data violates a domain invariant."""


class MaterialCategoryNotFoundError(MaterialCategoryError):
    """Raised when a material category cannot be found."""


class MaterialCategoryHierarchyError(MaterialCategoryValidationError):
    """Raised when a parent assignment would break the category tree."""


class MaterialCategoryNotEmptyError(MaterialCategoryError):
    """Raised when deleting a category that still has children or materials."""
