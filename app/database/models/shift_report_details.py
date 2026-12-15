from typing import Any
from uuid import uuid4

from sqlalchemy import UUID, BigInteger, Boolean, Column, ForeignKey, Numeric, false
from sqlalchemy.orm import relationship
from sqlalchemy.sql import text

from app.database.db_setup import Base
from app.database.time_utils import utc_epoch_milliseconds


class ShiftReportDetails(Base):
    __tablename__ = "shift_report_details"

    shift_report_detail_id = Column(
        UUID(as_uuid=True), primary_key=True, default=uuid4, nullable=False
    )
    shift_report = Column(
        UUID,
        ForeignKey("shift_reports.shift_report_id", ondelete="CASCADE"),
        nullable=False,
    )
    project_work = Column(
        UUID, ForeignKey("project_works.project_work_id"), nullable=True
    )
    work = Column(UUID, ForeignKey("works.work_id"), nullable=False)
    quantity = Column(Numeric(precision=10, scale=2), nullable=False)
    summ = Column(Numeric(precision=10, scale=2), nullable=False)
    created_at = Column(
        BigInteger,
        default=utc_epoch_milliseconds,
        server_default=text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)"),
        nullable=False,
    )
    created_by = Column(UUID, ForeignKey("users.user_id"), nullable=False)
    # OK-178: consumption was entered by hand; detail edits never regenerate it from norms.
    manual_materials = Column(
        Boolean, nullable=False, default=False, server_default=false()
    )

    shift_reports = relationship("ShiftReports", back_populates="shift_report_details")
    works = relationship("Works", back_populates="shift_report_details")

    shift_report_details_creator = relationship(
        "Users", back_populates="created_shift_report_details"
    )

    project_works = relationship("ProjectWorks", back_populates="shift_report_details")
    shift_report_materials = relationship(
        "ShiftReportMaterials", back_populates="shift_report_details"
    )

    def __repr__(self):
        return (
            f"<ShiftReportDetails(shift_report_detail_id={
                self.shift_report_detail_id
            }, "
            f"shift_report={self.shift_report},  "
            f"quantity={self.quantity}, summ={self.summ})>"
        )

    def to_dict(self):
        project_work = None
        if self.project_work:  # type: ignore
            project_work = {
                "project_work_id": str(self.project_work),
                "name": self.project_works.project_work_name
                if self.project_works
                else None,
            }
        shift_report: dict[str, Any] = {"id": str(self.shift_report)}
        if self.shift_reports:
            shift_report["user_id"] = str(self.shift_reports.user)
            shift_report["date"] = self.shift_reports.date
            shift_report["project"] = str(self.shift_reports.project)
        else:
            shift_report["user_id"] = None
            shift_report["date"] = None
            shift_report["project"] = None
        return {
            "shift_report_detail_id": str(self.shift_report_detail_id),
            "project_work": project_work,
            "shift_report": shift_report,
            "work": str(self.work),
            "quantity": self.quantity,
            "created_by": str(self.created_by),
            "created_at": self.created_at,
            "summ": self.summ,
        }
