"""
Notifications Module — Infrastructure: SQLAlchemy Models.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    String,
    Text,
    text,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.db.base import Base

_notif_origin = SAEnum("sistema", "web", name="notification_origin", create_type=False)
_audience = SAEnum("clientes", "personal", "todos", name="notification_audience", create_type=False)
_event_type = SAEnum(
    "nueva_orden",
    "cancelacion_orden",
    "servicio_aprobado",
    "servicio_finalizado",
    "asignamiento_manual",
    "inicio_jornada",
    "termino_jornada",
    "nuevo_servicio",
    "recordatorio_cliente",
    "recordatorio_personal",
    "personal_no_disponible",
    "nuevo_contacto",
    "cancelacion_cita_personal",
    "nuevo_comentario_blog",
    name="notification_event_type",
    create_type=False,
)


class NotificationModel(Base):
    __tablename__ = "notifications"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(_notif_origin, nullable=False)
    audience: Mapped[str | None] = mapped_column(_audience)
    event_type: Mapped[str | None] = mapped_column(_event_type)
    related_order_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    created_by: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("admins.id"))


class NotificationRecipientModel(Base):
    __tablename__ = "notification_recipients"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    notification_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("notifications.id", ondelete="CASCADE"), nullable=False
    )
    staff_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    client_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    admin_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    push_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    push_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
