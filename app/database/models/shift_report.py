from uuid import uuid4

from sqlalchemy import (
    UUID,
    BigInteger,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Integer,
    Sequence,
    Text,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import text

from app.database.db_setup import Base
from app.database.time_utils import utc_epoch_milliseconds

# Создаем SEQUENCE (он должен быть заранее в БД)
shift_reports_number_seq = Sequence("shift_reports_number_seq", start=1, increment=1)


class ShiftReports(Base):
    __tablename__ = "shift_reports"

    shift_report_id = Column(
        UUID(as_uuid=True), primary_key=True, default=uuid4, nullable=False
    )
    user = Column(UUID, ForeignKey("users.user_id"), nullable=False)
    date = Column(BigInteger, nullable=False)
    date_start = Column(BigInteger, nullable=True)
    date_end = Column(BigInteger, nullable=True)
    project = Column(UUID, ForeignKey("projects.project_id"), nullable=False)
    lng_start = Column(Float, nullable=True)
    ltd_start = Column(Float, nullable=True)
    lng_end = Column(Float, nullable=True)
    ltd_end = Column(Float, nullable=True)
    distance_start = Column(Float, nullable=True)
    distance_end = Column(Float, nullable=True)
    start_browser_id = Column(UUID(as_uuid=True), nullable=True)
    finish_browser_id = Column(UUID(as_uuid=True), nullable=True)
    modified_browser_id = Column(UUID(as_uuid=True), nullable=True)
    signed = Column(Boolean, nullable=False, default=False)
    created_at = Column(
        BigInteger,
        default=utc_epoch_milliseconds,
        server_default=text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)"),
        nullable=False,
    )
    created_by = Column(UUID, ForeignKey("users.user_id"), nullable=False)
    signed_at = Column(BigInteger, nullable=True)
    signed_by = Column(UUID, ForeignKey("users.user_id"), nullable=True)
    updated_at = Column(BigInteger, nullable=True)
    updated_by = Column(UUID, ForeignKey("users.user_id"), nullable=True)
    night_shift = Column(Boolean, nullable=False, default=False)
    extreme_conditions = Column(Boolean, nullable=False, default=False)
    short_shift = Column(Boolean, nullable=False, default=False)
    deleted = Column(Boolean, nullable=False, default=False)
    leave_id = Column(UUID, ForeignKey("leaves.leave_id"), nullable=True)
    number = Column(
        Integer,
        shift_reports_number_seq,
        server_default=shift_reports_number_seq.next_value(),
        unique=True,
        nullable=False,
    )

    projects = relationship("Projects", back_populates="shift_report")
    shift_report_details = relationship(
        "ShiftReportDetails", back_populates="shift_reports", cascade="all, delete"
    )
    shift_report_materials = relationship(
        "ShiftReportMaterials", back_populates="shift_reports", cascade="all, delete"
    )
    # Read only: snapshots are written by AllowancesManager; the DB cascades deletes.
    shift_report_allowances = relationship(
        "ShiftReportAllowances",
        viewonly=True,
        order_by="ShiftReportAllowances.name",
    )
    shift_place_relations = relationship(
        "ShiftPlaceRelations", back_populates="shift_report", passive_deletes=True
    )
    shift_report_attachments = relationship(
        "ShiftReportAttachments", back_populates="shift_report", passive_deletes=True
    )
    comments = relationship("ShiftReportComments", back_populates="shift_report", cascade="all, delete-orphan")

    shift_report_creator = relationship(
        "Users", back_populates="created_shift_reports", foreign_keys=[created_by]
    )
    users = relationship("Users", back_populates="shift_report", foreign_keys=[user])
    signed_by_user = relationship(
        "Users", back_populates="signed_shift_reports", foreign_keys=[signed_by]
    )
    updated_by_user = relationship(
        "Users", back_populates="updated_shift_reports", foreign_keys=[updated_by]
    )

    comment = Column(Text, nullable=True)

    def __repr__(self):
        return (
            f"<ShiftReports(shift_report_id={self.shift_report_id}, user={self.user}, "
            f"date={self.date}, project={self.project}, signed={self.signed}, "
            f"deleted={self.deleted}, number={self.number}, "
            f"lng_start={self.lng_start}, ltd_start={self.ltd_start}, "
            f"lng_end={self.lng_end}, ltd_end={self.ltd_end}, "
            f"distance_start={self.distance_start}, distance_end={self.distance_end}, "
            f"date_start={self.date_start}, date_end={self.date_end})>"
        )

    def to_dict(self):
        project_name = self.projects.name if self.projects else None
        object_name = None
        if self.projects and self.projects.objects:
            object_name = self.projects.objects.name
        return {
            "shift_report_id": str(self.shift_report_id),
            "user": str(self.user),
            "date": self.date,
            "date_start": self.date_start,
            "date_end": self.date_end,
            "project": str(self.project),
            "project_name": project_name,
            "object_name": object_name,
            "lng_start": self.lng_start,
            "ltd_start": self.ltd_start,
            "lng_end": self.lng_end,
            "ltd_end": self.ltd_end,
            "distance_start": self.distance_start,
            "distance_end": self.distance_end,
            "start_browser_id": str(self.start_browser_id)
            if self.start_browser_id is not None
            else None,
            "finish_browser_id": str(self.finish_browser_id)
            if self.finish_browser_id is not None
            else None,
            "modified_browser_id": str(self.modified_browser_id)
            if self.modified_browser_id is not None
            else None,
            "signed": self.signed,
            "deleted": self.deleted,
            "leave_id": str(self.leave_id) if self.leave_id is not None else None,
            "created_by": str(self.created_by),
            "created_at": self.created_at,
            "night_shift": self.night_shift,
            "extreme_conditions": self.extreme_conditions,
            "short_shift": self.short_shift,
            "number": self.number,
            "comment": self.comment,
            "signed_at": self.signed_at,
            "signed_by": self._user_info(self.signed_by_user, self.signed_by),
            "updated_at": self.updated_at,
            "updated_by": self._user_info(self.updated_by_user, self.updated_by),
        }

    @staticmethod
    def _user_info(user, user_id):
        if user_id is None:
            return None
        if user is None:
            return {"id": str(user_id)}
        return {"id": str(user_id), "login": user.login, "name": user.name}
