from sqlalchemy import UUID, BigInteger, CheckConstraint, Column, String, text
from sqlalchemy.dialects.postgresql import ARRAY

from app.database.db_setup import Base
from app.database.time_utils import utc_epoch_milliseconds


class ShiftReportCreateRequests(Base):
    """One successful keyed create operation (single or bulk) and its result."""

    __tablename__ = "shift_report_create_requests"
    __table_args__ = (
        CheckConstraint(
            "length(idempotency_key) = 64", name="ck_shift_report_create_requests_key"
        ),
    )

    # sha256 of operation, principal and client key; the primary key is the
    # database guarantee that one key produces one batch.
    idempotency_key = Column(String(64), primary_key=True)
    request_hash = Column(String(64), nullable=False)
    shift_report_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=False)
    created_at = Column(
        BigInteger,
        default=utc_epoch_milliseconds,
        server_default=text("CAST(EXTRACT(EPOCH FROM NOW()) * 1000 AS BIGINT)"),
        nullable=False,
    )
