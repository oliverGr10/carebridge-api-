"""
Staff Module — Infrastructure: SQLAlchemy Models.
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.db.base import Base, SoftDeleteMixin, TimestampMixin

_profession = SAEnum("enfermera", "tecnico", name="profession", create_type=False)
_doc_type = SAEnum("dni", "pasaporte", "ruc", name="document_type", create_type=False)
_gender = SAEnum("masculino", "femenino", name="gender", create_type=False)
_origin = SAEnum("app", "web", "backoffice", name="origin", create_type=False)
_level = SAEnum("nivel_1", "nivel_2", "nivel_3", name="service_level", create_type=False)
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


class StaffModel(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "staff"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    profession: Mapped[str] = mapped_column(_profession, nullable=False)
    document_type: Mapped[str] = mapped_column(_doc_type, nullable=False)
    document_number: Mapped[str] = mapped_column(String(20), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    address_reference: Mapped[str | None] = mapped_column(Text)
    gender: Mapped[str] = mapped_column(_gender, nullable=False)
    birth_date: Mapped[date] = mapped_column(Date, nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    failed_login_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    work_experience: Mapped[str | None] = mapped_column(Text)
    education: Mapped[str | None] = mapped_column(Text)
    cv_file_url: Mapped[str | None] = mapped_column(Text)
    photo_url: Mapped[str | None] = mapped_column(Text)
    levels: Mapped[list] = mapped_column(ARRAY(_level), nullable=False, server_default="{}")
    origin: Mapped[str] = mapped_column(_origin, nullable=False, server_default="backoffice")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    consent_given: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    consent_given_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("admins.id"))
    bank_account: Mapped["StaffBankAccountModel | None"] = relationship(
        back_populates="staff", uselist=False, lazy="selectin"
    )
    rates: Mapped[list["StaffRateModel"]] = relationship(back_populates="staff", lazy="selectin")


class StaffBankAccountModel(Base, TimestampMixin):
    __tablename__ = "staff_bank_accounts"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    staff_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("staff.id", ondelete="CASCADE"), unique=True
    )
    bank_name: Mapped[str] = mapped_column(String(100), nullable=False)
    account_number_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    account_number_last4: Mapped[str] = mapped_column(String(4), nullable=False)
    cci_encrypted: Mapped[str | None] = mapped_column(Text)
    cci_last4: Mapped[str | None] = mapped_column(String(4))
    staff: Mapped["StaffModel"] = relationship(back_populates="bank_account")


class StaffRateModel(Base):
    __tablename__ = "staff_rates"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    staff_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("staff.id", ondelete="CASCADE")
    )
    hourly_rate: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    shift_rate: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    sunday_surcharge_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    created_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("admins.id"))
    staff: Mapped["StaffModel"] = relationship(back_populates="rates")


class StaffProcedureRateModel(Base):
    __tablename__ = "staff_procedure_rates"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    staff_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("staff.id", ondelete="CASCADE")
    )
    service_type_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default="0")
    effective_from: Mapped[date] = mapped_column(
        Date, nullable=False, server_default=text("CURRENT_DATE")
    )
    effective_until: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class StaffShiftModel(Base, TimestampMixin):
    __tablename__ = "staff_shifts"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    staff_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("staff.id", ondelete="CASCADE")
    )
    client_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    date: Mapped[date] = mapped_column(Date, nullable=False)
    shift: Mapped[str] = mapped_column(_shift, nullable=False)
    # Si esta jornada fue generada automáticamente al asignar personal a una
    # cita (Órdenes de Servicio), en vez de creada manualmente desde Jornadas.
    appointment_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("appointments.id", ondelete="SET NULL")
    )


class StaffAvailabilityModel(Base, TimestampMixin):
    """
    Disponibilidad que declara el propio colaborador (sin cliente asignado).

    Distinto de StaffShiftModel: Disponibilidad = "en qué turnos puedo trabajar
    este mes" (lo declara el colaborador). Jornada = "en qué cliente/fecha quedó
    asignado" (lo gestiona el backoffice).
    """

    __tablename__ = "staff_availability"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    staff_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("staff.id", ondelete="CASCADE")
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    shift: Mapped[str] = mapped_column(_shift, nullable=False)
