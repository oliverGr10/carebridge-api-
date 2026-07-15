"""
Holidays Module — Infrastructure: SQLAlchemy Model.
"""

from datetime import date
from uuid import UUID

from sqlalchemy import Boolean, Date, ForeignKey, Numeric, String, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base, TimestampMixin

_shift = SAEnum(
    "manana",
    "tarde",
    "noche",
    "manana_tarde",
    "manana_tarde_noche",
    "tarde_noche",
    "noche_manana",
    "no_disponible",
    name="shift_type",
    create_type=False,
)


class HolidayModel(Base, TimestampMixin):
    __tablename__ = "holidays"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    percentage_client: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False)
    percentage_staff: Mapped[float] = mapped_column(Numeric(5, 2), nullable=False)
    shift: Mapped[str] = mapped_column(_shift, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("admins.id"))
