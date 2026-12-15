from uuid import uuid4

from sqlalchemy import UUID, BigInteger, Boolean, Column, ForeignKey, String
from sqlalchemy.sql import text

from app.database.db_setup import Base
from app.database.time_utils import utc_epoch_milliseconds


class MaterialCategories(Base):
    __tablename__ = "material_categories"

    material_category_id = Column(
        UUID(as_uuid=True), primary_key=True, default=uuid4, nullable=False
    )
    name = Column(String, nullable=False)
    created_at = Column(
        BigInteger,
        default=utc_epoch_milliseconds,
        server_default=text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)"),
        nullable=False,
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False)
    deleted = Column(Boolean, nullable=False, default=False)
    # No ON DELETE: removing a category never cascades to children or materials.
    parent_id = Column(
        UUID(as_uuid=True),
        ForeignKey("material_categories.material_category_id"),
        nullable=True,
        index=True,
    )

    def to_dict(self):
        return {
            "material_category_id": str(self.material_category_id),
            "name": self.name,
            "created_by": str(self.created_by),
            "created_at": self.created_at,
            "deleted": self.deleted,
            "parent_id": str(self.parent_id) if self.parent_id is not None else None,
        }
