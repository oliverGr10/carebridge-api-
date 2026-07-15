"""
Service Orders Module — Infrastructure: SQLAlchemy Models.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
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
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.db.base import Base, SoftDeleteMixin, TimestampMixin

_order_status = SAEnum(
    "pendiente",
    "pendiente_asignar_manualmente",
    "asignado",
    "completado",
    "cancelado",
    "rechazado",
    name="order_status",
    create_type=False,
)
_appt_status = SAEnum(
    "pendiente",
    "asignado",
    "en_progreso",
    "completado",
    "cancelado",
    name="appointment_status",
    create_type=False,
)
_origin = SAEnum("app", "web", "backoffice", name="origin", create_type=False)
_level = SAEnum("nivel_1", "nivel_2", "nivel_3", name="service_level", create_type=False)
_voucher = SAEnum("boleta", "factura", name="voucher_type", create_type=False)


class ServiceOrderModel(Base, TimestampMixin, SoftDeleteMixin):
    __tablename__ = "service_orders"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    order_number: Mapped[int] = mapped_column(
        Integer, server_default=text("nextval('service_orders_order_number_seq')")
    )
    client_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("clients.id"), nullable=False
    )
    patient_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("patients.id"), nullable=False
    )
    service_category_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    service_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    service_type_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    level: Mapped[str | None] = mapped_column(_level)
    status: Mapped[str] = mapped_column(_order_status, nullable=False, server_default="pendiente")
    total: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default="0")
    voucher_type: Mapped[str | None] = mapped_column(_voucher)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    address_reference: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[Decimal | None] = mapped_column(Numeric(10, 8))
    longitude: Mapped[Decimal | None] = mapped_column(Numeric(11, 8))
    origin: Mapped[str] = mapped_column(_origin, nullable=False, server_default="app")
    notes: Mapped[str | None] = mapped_column(Text)
    substance_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    frequency: Mapped[str | None] = mapped_column(String(255))
    cancelled_reason: Mapped[str | None] = mapped_column(Text)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    created_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("admins.id"))
    appointments: Mapped[list["AppointmentModel"]] = relationship(
        back_populates="order", lazy="selectin"
    )


class AppointmentModel(Base, TimestampMixin):
    __tablename__ = "appointments"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    order_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("service_orders.id", ondelete="CASCADE"), nullable=False
    )
    staff_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    service_type_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default="0")
    status: Mapped[str] = mapped_column(_appt_status, nullable=False, server_default="pendiente")
    check_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rating: Mapped[int | None] = mapped_column(Integer)
    rating_comment: Mapped[str | None] = mapped_column(Text)
    # No mapeado en el dominio a propósito (como `notes`/`substance_id` en
    # ServiceOrder) — solo lo usa el job de recordatorios, vía query directa
    # a este modelo, igual que `list_my_appointments` ya hace.
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    order: Mapped["ServiceOrderModel"] = relationship(back_populates="appointments")


class OrderStatusHistoryModel(Base):
    __tablename__ = "order_status_history"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    order_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("service_orders.id", ondelete="CASCADE"), nullable=False
    )
    previous_status: Mapped[str | None] = mapped_column(_order_status)
    new_status: Mapped[str] = mapped_column(_order_status, nullable=False)
    changed_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
