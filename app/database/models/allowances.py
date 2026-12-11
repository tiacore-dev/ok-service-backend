from uuid import uuid4

from sqlalchemy import (
    UUID,
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.sql import text

from app.database.db_setup import Base
from app.database.time_utils import utc_epoch_milliseconds

_NOW_MS = text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)")


class Allowances(Base):
    """Allowance catalog; never deleted, archived with ``is_active = false``."""

    __tablename__ = "allowances"
    __table_args__ = (
        CheckConstraint("type IN ('percentage', 'fixed')", name="ck_allowances_type"),
    )

    allowance_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name = Column(String(255), nullable=False, unique=True)
    type = Column(String(20), nullable=False)
    value = Column(Numeric(18, 6), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    # OK-182: selectable on every specification; never applied by itself.
    is_default = Column(Boolean, nullable=False, default=False, server_default="false")
    created_at = Column(
        BigInteger, default=utc_epoch_milliseconds, server_default=_NOW_MS, nullable=False
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False)
    updated_at = Column(BigInteger, nullable=True)
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=True)

    def to_dict(self):
        return {
            "allowance_id": str(self.allowance_id),
            "name": self.name,
            "type": self.type,
            "value": self.value,
            "is_active": self.is_active,
            "is_default": self.is_default,
            "created_at": self.created_at,
            "created_by": str(self.created_by),
            "updated_at": self.updated_at,
            "updated_by": str(self.updated_by) if self.updated_by is not None else None,
        }


class ProjectAllowances(Base):
    """Allowances that may be applied to new shifts of a specification."""

    __tablename__ = "project_allowances"

    # Availability is configuration, not history: it goes with the project.
    project_id = Column(
        UUID(as_uuid=True),
        ForeignKey("projects.project_id", ondelete="CASCADE"),
        primary_key=True,
    )
    allowance_id = Column(
        UUID(as_uuid=True),
        ForeignKey("allowances.allowance_id"),
        primary_key=True,
        index=True,
    )
    created_at = Column(
        BigInteger, default=utc_epoch_milliseconds, server_default=_NOW_MS, nullable=False
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False)


class ShiftReportAllowances(Base):
    """Snapshot of an allowance as it was when applied to a shift."""

    __tablename__ = "shift_report_allowances"
    __table_args__ = (
        UniqueConstraint(
            "shift_report_id", "allowance_id", name="uq_shift_report_allowances"
        ),
        CheckConstraint(
            "type IN ('percentage', 'fixed')", name="ck_shift_report_allowances_type"
        ),
        CheckConstraint(
            "source IN ('manual', 'automatic')", name="ck_shift_report_allowances_source"
        ),
    )

    shift_report_allowance_id = Column(
        UUID(as_uuid=True), primary_key=True, default=uuid4
    )
    shift_report_id = Column(
        UUID(as_uuid=True),
        ForeignKey("shift_reports.shift_report_id", ondelete="CASCADE"),
        nullable=False,
    )
    allowance_id = Column(
        UUID(as_uuid=True),
        ForeignKey("allowances.allowance_id"),
        nullable=False,
        index=True,
    )
    name = Column(String(255), nullable=False)
    type = Column(String(20), nullable=False)
    value = Column(Numeric(18, 6), nullable=False)
    # Shift-level money of the allowance: fixed value, or percentage of the line sum.
    amount = Column(Numeric(10, 2), nullable=False)
    # OK-162: 'automatic' when taken from an employee allowance period at creation.
    source = Column(String(10), nullable=False, default="manual", server_default="manual")
    created_at = Column(
        BigInteger, default=utc_epoch_milliseconds, server_default=_NOW_MS, nullable=False
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False)

    def to_dict(self):
        return {
            "shift_report_allowance_id": str(self.shift_report_allowance_id),
            "shift_report_id": str(self.shift_report_id),
            "allowance_id": str(self.allowance_id),
            "name": self.name,
            "type": self.type,
            "value": self.value,
            "amount": self.amount,
            "source": self.source,
        }


class EmployeeAllowances(Base):
    """Catalog allowance assigned to an employee for a date period (OK-162).

    No rate here: new shifts snapshot the current catalog row. Cancelled rows
    are kept as history and never deleted.
    """

    __tablename__ = "employee_allowances"
    __table_args__ = (
        CheckConstraint("start_date <= end_date", name="ck_employee_allowances_period"),
        Index("ix_employee_allowances_user_period", "user_id", "start_date", "end_date"),
    )

    employee_allowance_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False)
    allowance_id = Column(
        UUID(as_uuid=True), ForeignKey("allowances.allowance_id"), nullable=False, index=True
    )
    # Epoch ms like leaves; matched by Asia/Novosibirsk business day, inclusive.
    start_date = Column(BigInteger, nullable=False)
    end_date = Column(BigInteger, nullable=False)
    cancelled = Column(Boolean, nullable=False, default=False, server_default="false")
    cancelled_at = Column(BigInteger, nullable=True)
    cancelled_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=True)
    created_at = Column(
        BigInteger, default=utc_epoch_milliseconds, server_default=_NOW_MS, nullable=False
    )
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=False)
    updated_at = Column(BigInteger, nullable=True)
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=True)
